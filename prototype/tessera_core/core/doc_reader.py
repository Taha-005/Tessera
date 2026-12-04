"""Any document -> plain text for the assistant (no LLM here, nothing leaves the machine).

Supported: PDF (text layer), Word .docx, PowerPoint .pptx, Excel .xlsx/.xlsm (every sheet), CSV/TSV,
plain text / Markdown, e-mails (.eml) and HTML. Old binary formats (.doc, .xls, .ppt) and images are refused
with a readable reason. Only pypdf and openpyxl are used (pure Python); .docx/.pptx are read with the
standard library, so nothing new has to be compiled or loaded as a DLL.

Privacy guard: e-mail addresses and long digit runs (student IDs, phone numbers) are replaced before the
text is stored or sent. Professor names are hidden later by PrivateLLM, like every other message.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from xml.etree import ElementTree

MAX_BYTES = 10 * 1024 * 1024   # same limit as the documents library
MAX_CHARS = 40_000             # text kept per document (about 10k tokens)

TEXT_EXT = (".txt", ".md", ".text")
TABLE_EXT = (".csv", ".tsv")
SUPPORTED = (".pdf", ".docx", ".pptx", ".xlsx", ".xlsm", ".eml", ".html", ".htm") + TEXT_EXT + TABLE_EXT
OLD = {".doc": "Word 97-2003 (.doc)", ".xls": "Excel 97-2003 (.xls)", ".ppt": "PowerPoint 97-2003 (.ppt)"}
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# 8+ digits in a row (student IDs) or "+961 3 123 456" phones. Dates, times and 5-digit CRNs stay.
_LONG_NUMBER = re.compile(r"(?<!\d)\d{8,}(?!\d)|\+\d[\d \-]{6,}\d")


class DocumentError(ValueError):
    """A file the reader can't turn into text; the message is shown to the person as is."""


@dataclass
class Document:
    name: str
    kind: str                    # pdf | word | powerpoint | excel | table | text | email | html
    text: str
    pages: int | None = None     # PDF pages, slides or sheets
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)


def _ext(name: str) -> str:
    m = re.search(r"\.[A-Za-z0-9]+$", name or "")
    return m.group(0).lower() if m else ""


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1256", "latin-1"):  # cp1256: Arabic Windows files
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# ------------------------------------------------------------------ formats


def _pdf(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError("the PDF is password-protected")
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
    except PdfReadError as e:
        raise DocumentError(f"the PDF could not be read ({e})") from None
    text = "\n\n".join(f"[page {i}]\n{t}" for i, t in enumerate(pages, 1) if t)
    if not text:
        raise DocumentError("the PDF has no text layer (probably a scan); export it with text, or paste the text")
    return text, len(pages)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _zip(data: bytes, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise DocumentError(f"this is not a valid {what} file") from None


def _w_par(p) -> str:
    out = []
    for el in p.iter():
        if el.tag == _W + "t" and el.text:
            out.append(el.text)
        elif el.tag == _W + "tab":
            out.append("\t")
        elif el.tag in (_W + "br", _W + "cr"):
            out.append("\n")
    return "".join(out)


def _docx(data: bytes) -> str:
    z = _zip(data, "Word (.docx)")
    try:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    except KeyError:
        raise DocumentError("this .docx has no document body") from None
    body = root.find(_W + "body")
    lines = []
    for block in (body if body is not None else []):
        if block.tag == _W + "p":
            lines.append(_w_par(block))
        elif block.tag == _W + "tbl":  # tables: one line per row, cells separated by " | "
            for row in block.iter(_W + "tr"):
                cells = [" ".join(_w_par(p) for p in tc.iter(_W + "p")).strip() for tc in row.iter(_W + "tc")]
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def _pptx(data: bytes) -> tuple[str, int]:
    z = _zip(data, "PowerPoint (.pptx)")
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    out = []
    for i, n in enumerate(slides, 1):
        root = ElementTree.fromstring(z.read(n))
        paras = ["".join(t.text or "" for t in p.iter(_A + "t")) for p in root.iter(_A + "p")]
        body = "\n".join(p for p in paras if p.strip())
        if body:
            out.append(f"[slide {i}]\n{body}")
    return "\n\n".join(out), len(slides)


def _xlsx(data: bytes) -> tuple[str, int]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - any parse failure is the person's file
        raise DocumentError(f"the Excel file could not be read ({e})") from None
    out = []
    for sheet in wb.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            out.append(f"[sheet {sheet.title}]\n" + "\n".join(rows))
    return "\n\n".join(out), len(wb.worksheets)


def _table(data: bytes, ext: str) -> str:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t") if ext == ".csv" else csv.excel_tab
    except csv.Error:
        dialect = csv.excel
    rows = [" | ".join(c.strip() for c in r) for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    return "\n".join(rows)


class _Html(HTMLParser):
    BLOCK = frozenset({"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "section"})

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def _html(text: str) -> str:
    p = _Html()
    p.feed(text)
    return "".join(p.out)


def _eml(data: bytes) -> str:
    msg = BytesParser(policy=policy.default).parsebytes(data)
    head = [f"{k}: {msg[k]}" for k in ("Subject", "Date") if msg[k]]
    part = msg.get_body(preferencelist=("plain", "html"))
    body = "" if part is None else part.get_content()
    if part is not None and part.get_content_type() == "text/html":
        body = _html(body)
    names = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    if names:
        head.append("Attachments (not read; attach them separately): " + ", ".join(names))
    return "\n".join(head) + "\n\n" + body


# ------------------------------------------------------------------ entry point


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def scrub(text: str) -> tuple[str, list[str]]:
    """Hide e-mail addresses and long numbers (IDs, phones). Returns (text, warnings)."""
    warnings = []
    text, n = _EMAIL.subn("[email]", text)
    if n:
        warnings.append(f"{n} e-mail address{'es' if n > 1 else ''} hidden")
    text, n = _LONG_NUMBER.subn("[number]", text)
    if n:
        warnings.append(f"{n} long number{'s' if n > 1 else ''} (IDs, phones) hidden")
    return text, warnings


def read_document(name: str, data: bytes) -> Document:
    ext = _ext(name)
    if not data:
        raise DocumentError("the file is empty")
    if len(data) > MAX_BYTES:
        raise DocumentError(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    if ext in OLD:
        raise DocumentError(f"{OLD[ext]} files can't be read; save it as {ext}x and attach it again")
    if ext in IMAGES:
        raise DocumentError("images can't be read yet; attach the document as PDF, Word or Excel, or paste the text")
    if ext not in SUPPORTED:
        raise DocumentError(f"{ext or 'files without an extension'} can't be read. Supported: PDF, Word (.docx), "
                            "PowerPoint (.pptx), Excel (.xlsx), CSV, text, e-mail (.eml) and HTML")
    pages = None
    if ext == ".pdf":
        kind, (text, pages) = "pdf", _pdf(data)
    elif ext == ".docx":
        kind, text = "word", _docx(data)
    elif ext == ".pptx":
        kind, (text, pages) = "powerpoint", _pptx(data)
    elif ext in (".xlsx", ".xlsm"):
        kind, (text, pages) = "excel", _xlsx(data)
    elif ext in TABLE_EXT:
        kind, text = "table", _table(data, ext)
    elif ext == ".eml":
        kind, text = "email", _eml(data)
    elif ext in (".html", ".htm"):
        kind, text = "html", _html(_decode(data))
    else:
        kind, text = "text", _decode(data)
    text = _tidy(text)
    if not text:
        raise DocumentError("no text was found in the file")
    text, warnings = scrub(text)
    doc = Document(name=name, kind=kind, text=text, pages=pages, warnings=warnings)
    if len(text) > MAX_CHARS:
        doc.text, doc.truncated = text[:MAX_CHARS], True
        doc.warnings.append(f"long document: only the first {MAX_CHARS:,} characters are read "
                            f"(of {len(text):,}); attach the relevant part for the rest")
    return doc

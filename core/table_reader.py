"""Any CSV / Excel file -> a clean table, plus code-made column shapes (no cell values leave the machine).

Used by the any-format upload: the LLM only sees headers + shapes and proposes a column mapping;
code applies it, normalizes values and checks every row.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter

COURSE_FIELDS = ("course", "title", "section", "sections", "instructor", "first_name", "last_name", "type", "ignore")
PROF_FIELDS = ("name", "first_name", "last_name", "rank", "can_teach", "ignore")
_CODE = re.compile(r"^\s*([A-Za-z]{2,5})?[\s\-_]*(\d{3}[A-Za-z]?)\s*$")


def read_table(name: str, data: bytes) -> tuple[list[str], list[list[str]], list[str]]:
    """-> (headers, data rows, rows skipped above the header). Title rows and blank rows are skipped."""
    if name.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = max(wb.worksheets, key=lambda s: s.max_row or 0)
        grid = [["" if v is None else str(v).strip() for v in row] for row in sheet.iter_rows(values_only=True)]
    else:
        text = data.decode("utf-8-sig", errors="replace")
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t") if text.strip() else csv.excel
        grid = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect)]
    grid = [r for r in grid if any(c for c in r)]  # blank rows out
    if not grid:
        raise ValueError("the file is empty")
    width = max(len(r) for r in grid)
    grid = [r + [""] * (width - len(r)) for r in grid]
    # Header = first row (in the top 15) with at least 2 filled cells, as many as the busiest row nearby,
    # mostly text (titles like "EECE offering, Fall" have one filled cell).
    best = max(sum(1 for c in r if c) for r in grid[:15])
    h = next(i for i, r in enumerate(grid[:15]) if sum(1 for c in r if c) >= max(2, best - 1)
             and sum(1 for c in r if c and not re.fullmatch(r"[\d.:/\-\s]+", c)) >= max(2, best - 1) * 0.6)
    headers = [c or f"column {i + 1}" for i, c in enumerate(grid[h])]
    keep = [i for i, c in enumerate(grid[h]) if c or any(r[i] for r in grid[h + 1:])]
    rows = [[r[i] for i in keep] for r in grid[h + 1:]]
    return [headers[i] for i in keep], rows, [" ".join(c for c in r if c) for r in grid[:h]]


def shape(values: list[str]) -> str:
    """What a column looks like, in words, without its values."""
    vals = [v for v in values if v][:200]
    if not vals:
        return "empty"
    n = len(vals)

    def share(pred):
        return sum(1 for v in vals if pred(v)) / n

    if share(lambda v: bool(re.fullmatch(r"[A-Za-z]{2,5}[ \-_]?\d{3}[A-Za-z]?", v))) >= 0.7:  # a stray "TBA" row is fine
        sep = Counter(re.sub(r"[A-Za-z0-9]", "", v) or "none" for v in vals).most_common(1)[0][0]
        return f"course codes like ABCD{sep if sep != 'none' else ''}123"
    if share(lambda v: bool(re.fullmatch(r"\d{3}[A-Za-z]?", v))) > 0.8:
        return "3-digit numbers (maybe course numbers without the letters)"
    if share(lambda v: bool(re.fullmatch(r"\d{1,2}", v))) > 0.8:
        nums = sorted(int(v) for v in vals if v.isdigit())
        return f"small whole numbers {nums[0]}-{nums[-1]}"
    if share(lambda v: bool(re.fullmatch(r"\d{1,2}:?\d{2}(\s*-\s*\d{1,2}:?\d{2})?", v))) > 0.8:
        return "times like HH:MM"
    if share(lambda v: bool(re.fullmatch(r"[MTWRF]{1,5}", v))) > 0.8:
        return "day letters like MWF / TR"
    if share(lambda v: bool(re.search(r"[A-Za-z]{2,5}[ \-]?\d{3}", v)) and (";" in v or "," in v)) > 0.5:
        return "lists of course codes"
    words = [len(v.split()) for v in vals]
    caps = share(lambda v: all(w[:1].isupper() for w in re.split(r"[\s,.]+", v) if w))
    if caps > 0.8 and max(words) <= 4 and "," in "".join(vals[:50]):
        return "short capitalized text with a comma (like 'Word, Word')"
    if caps > 0.8 and max(words) <= 3:
        return f"short capitalized text, {min(words)}-{max(words)} words"
    if len(set(vals)) <= 8:
        return f"text with only {len(set(vals))} different values"
    return f"text, {min(words)}-{max(words)} words"


def guess(headers: list[str]) -> dict[str, str]:
    """Code's own guess from header words (used when the LLM is down, and to spot disagreement)."""
    out = {}
    for h in headers:
        k = re.sub(r"[^a-z ]", " ", h.lower())
        if re.search(r"\b(first|given)\b", k):
            out[h] = "first_name"
        elif re.search(r"\b(last|family|surname)\b", k):
            out[h] = "last_name"
        elif re.search(r"\b(rank|position|title of)\b", k):
            out[h] = "rank"
        elif re.search(r"\b(teach|courses?\s+taught|can)\b", k) and "course" in k:
            out[h] = "can_teach"
        elif re.search(r"\b(no|number|num|count|of sections|sections|secs)\b", k) and "sec" in k:
            out[h] = "sections"
        elif re.search(r"\b(sec|section|sect)\b", k):
            out[h] = "section"
        elif re.search(r"\b(course|crs|code|subject)\b", k) or h.strip().lower() in ("course #", "course no", "crs"):
            out[h] = "course"
        elif re.search(r"\b(title|name of course|description)\b", k):
            out[h] = "title"
        elif re.search(r"\b(prof|instructor|teacher|faculty|lecturer|taught by|name)\b", k):
            out[h] = "instructor"
        elif re.search(r"\b(type|kind|component)\b", k):
            out[h] = "type"
        else:
            out[h] = "ignore"
    return out


def course_code(v: str, prefix: str = "EECE") -> str | None:
    """'EECE-310', 'eece310', '310', 'EECE 310L' -> 'EECE 310' / 'EECE 310L'; None if it is not a code."""
    m = _CODE.match(v or "")
    if not m:
        return None
    return f"{(m.group(1) or prefix).upper()} {m.group(2).upper()}"


def person(first: str, last: str, full: str) -> tuple[str, str] | None:
    """(last, first) from separate columns or one 'Last, First' / 'First Last' / 'Dr. First Last' cell."""
    if last or first:
        return (last.strip(), first.strip()) if last.strip() else None
    full = re.sub(r"^(dr|prof|professor)\.?\s+", "", (full or "").strip(), flags=re.I)
    if not full:
        return None
    if "," in full:
        a, _, b = full.partition(",")
        return a.strip(), b.strip()
    parts = full.split()
    return (parts[-1], " ".join(parts[:-1])) if len(parts) > 1 else (parts[0], "")

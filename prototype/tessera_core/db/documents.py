"""Documents library: uploaded files kept exactly as uploaded, under TESSERA_FILES/<document id>.<ext>.

- Only .csv and .xlsx, at most 10 MB, never empty. The uploaded name is kept as data only: it never
  becomes part of a path, so a name like ../../x.csv cannot leave the folder.
- The same content again (same sha256) is not stored twice: the existing document comes back.
- Files are never modified after saving. Removing a document sets its status to `removed` (the row and the
  file stay, so it remains traceable) and deletes the rows that were read from it.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from db import changes
from db.engine import files_dir, transaction
from db.errors import NotFound, Refused
from db.models import DOC_KINDS, TERM_DOC_KINDS, Document, Term
from db.reference import check_year

MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = (".csv", ".xlsx")



def row_tables() -> list:
    """Tables holding rows read from a document (deleted when it is removed), children first."""
    from db import models as m

    names = ("Teaching", "Meeting", "Section", "CataloguePlan", "Projection", "DeptCorePlan", "OtherDemand",
             "LabCategory")
    return [getattr(m, n) for n in names if hasattr(m, n)]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def extension(filename: str) -> str:
    name = PureWindowsPath(PurePosixPath(filename or "").name).name
    ext = os.path.splitext(name)[1].lower()
    if ext not in EXTENSIONS:
        raise Refused(f"only .csv and .xlsx files are accepted, not {ext or 'a file without extension'!r}")
    return ext


def check_upload(filename: str, data: bytes, kind: str, term_id: str | None, catalogue_year: str | None) -> str:
    """Everything about an upload that can be refused before touching the database. Returns the extension."""
    if kind not in DOC_KINDS:
        raise Refused(f"kind must be one of {', '.join(DOC_KINDS)}, not {kind!r}")
    ext = extension(filename)
    if not data:
        raise Refused("the file is empty")
    if len(data) > MAX_BYTES:
        raise Refused(f"the file is {len(data) / 1048576:.1f} MB; the limit is 10 MB")
    if ext == ".xlsx" and not data.startswith(b"PK\x03\x04"):
        raise Refused("this .xlsx file is not an Excel workbook")
    if ext == ".csv" and b"\x00" in data[:65536]:
        raise Refused("this .csv file is not text")
    if kind == "catalogue_plan":
        if not catalogue_year or term_id:
            raise Refused("a catalogue plan belongs to a catalogue year (like 2026-27), not to a term")
        check_year(catalogue_year)
    elif kind in TERM_DOC_KINDS:
        if not term_id or catalogue_year:
            raise Refused(f"a {kind} file belongs to a term: choose the term")
    elif catalogue_year:
        raise Refused(f"a {kind} file does not belong to a catalogue year")
    return ext


def path_of(doc: Document) -> Path:
    """Absolute path of a stored file, refusing anything outside TESSERA_FILES."""
    if not doc.stored_path:
        raise NotFound(f"document {doc.id} has no stored file")
    root = files_dir().resolve()
    p = (root / doc.stored_path).resolve()
    if p.parent != root:
        raise Refused("stored path outside the files folder")
    return p


def find_by_hash(s: Session, sha: str) -> Document | None:
    return s.scalar(select(Document).where(Document.sha256 == sha))


def _write_new(path: Path, data: bytes) -> None:
    if path.exists():
        raise Refused(f"{path.name} already exists in the files folder; refusing to overwrite it")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def upload(filename: str, data: bytes, kind: str, term_id: str | None = None, catalogue_year: str | None = None,
           uploaded_by: int | None = None, engine=None) -> tuple[Document, bool]:
    """Store an uploaded file in ONE transaction (row + file). Returns (document, already_there)."""
    ext = check_upload(filename, data, kind, term_id, catalogue_year)
    sha = hashlib.sha256(data).hexdigest()
    written: Path | None = None
    try:
        with transaction(engine) as s:
            old = find_by_hash(s, sha)
            if old:
                if old.status == "removed":  # uploading it again brings it back
                    before = changes.row(old)
                    old.status, old.error = "stored", None
                    s.flush()
                    changes.log(s, "document", str(old.id), "update", before=before, after=changes.row(old),
                                term_id=old.term_id, by="person", document_id=old.id, user_id=uploaded_by)
                return old, True
            if term_id and not s.get(Term, term_id):
                raise Refused(f"unknown term {term_id!r}: create it first")
            doc = Document(kind=kind, term_id=term_id or None, catalogue_year=catalogue_year or None,
                           filename=(filename or "")[:255], sha256=sha, size=len(data), uploaded_at=now(),
                           uploaded_by=uploaded_by, status="stored")
            s.add(doc)
            s.flush()
            doc.stored_path = f"{doc.id}{ext}"
            written = path_of(doc)
            _write_new(written, data)
            s.flush()
            changes.log(s, "document", str(doc.id), "create", after=changes.row(doc), term_id=doc.term_id,
                        by="person", document_id=doc.id, user_id=uploaded_by)
        return doc, False
    except BaseException:
        if written is not None and written.exists():
            written.unlink()  # the row was rolled back: no file without a row
        raise


def get(s: Session, document_id: int) -> Document:
    doc = s.get(Document, document_id)
    if not doc:
        raise NotFound(f"unknown document {document_id}")
    return doc


def read_bytes(doc: Document) -> bytes:
    return path_of(doc).read_bytes()


def list_documents(s: Session, kind: str | None = None, term_id: str | None = None,
                   include_removed: bool = True) -> list[Document]:
    q = select(Document).order_by(Document.id)
    if kind:
        q = q.where(Document.kind == kind)
    if term_id:
        q = q.where(Document.term_id == term_id)
    if not include_removed:
        q = q.where(Document.status != "removed")
    return list(s.scalars(q))


def set_status(s: Session, doc: Document, status: str, error: str | None = None) -> None:
    before = changes.row(doc)
    doc.status, doc.error = status, error
    s.flush()
    changes.log(s, "document", str(doc.id), "update", before=before, after=changes.row(doc), term_id=doc.term_id,
                by="import", document_id=doc.id)


def remove(s: Session, document_id: int, user_id: int | None = None) -> Document:
    """Status `removed`; the file and the row stay. Rows read from it are deleted (re-upload brings it back)."""
    doc = get(s, document_id)
    if doc.status == "removed":
        return doc
    dropped = 0
    for table in row_tables():
        dropped += s.execute(delete(table).where(table.document_id == doc.id)).rowcount or 0
    before = changes.row(doc)
    doc.status = "removed"
    s.flush()
    changes.log(s, "document", str(doc.id), "delete", before=before,
                after={**changes.row(doc), "rows_deleted": dropped}, term_id=doc.term_id, by="person",
                document_id=doc.id, user_id=user_id)
    return doc


def as_dict(doc: Document) -> dict:
    return changes.row(doc)

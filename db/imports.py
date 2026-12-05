"""Imports: preview first, then save in ONE transaction (all or nothing).

The document's kind picks the reader (db/readers/<kind>.py). A failed save rolls everything back, then
the document is marked `failed` with the reason (in its own small transaction).
"""

from __future__ import annotations

import importlib

from db import changes, documents
from db.engine import look, transaction
from db.errors import Refused

READERS = {"faculty_list": "faculty_list", "dept_schedule": "dept_schedule", "registrar_export": "registrar_export",
           "catalogue_plan": "catalogue_plan", "planning_workbook": "planning_workbook"}


def reader(kind: str):
    if kind not in READERS:
        raise Refused(f"there is no reader for {kind} files yet")
    try:
        return importlib.import_module(f"db.readers.{READERS[kind]}")
    except ModuleNotFoundError:
        raise Refused(f"there is no reader for {kind} files yet") from None


def _load(s, document_id: int):
    doc = documents.get(s, document_id)
    if doc.status == "removed":
        raise Refused(f"document {doc.id} was removed; upload it again to use it")
    return doc, documents.read_bytes(doc)


def preview(document_id: int, engine=None) -> dict:
    """What saving would do, and every problem found. Writes nothing."""
    with look(engine) as s:
        doc, data = _load(s, document_id)
        kind = doc.kind
        out = reader(kind).preview(s, doc, data)
    return {"document_id": document_id, "kind": kind, **out}


def save(document_id: int, engine=None, user_id: int | None = None) -> dict:
    """Read and save in one transaction, with one summary row in the change log."""
    try:
        with transaction(engine) as s:
            doc, data = _load(s, document_id)
            with changes.summary_only(s):  # one summary row per import, written below
                out = reader(doc.kind).save(s, doc, data)
                documents.set_status(s, doc, "read")
            changes.log(s, doc.kind, str(doc.id), "import", after={k: v for k, v in out.items() if k != "problems"},
                        term_id=doc.term_id, by="import", document_id=doc.id, user_id=user_id)
        return {"document_id": document_id, "kind": doc.kind, **out}
    except Refused as e:
        _mark_failed(document_id, str(e), engine)
        raise
    except Exception as e:
        _mark_failed(document_id, f"{type(e).__name__}: {e}", engine)
        raise


def _mark_failed(document_id: int, error: str, engine=None) -> None:
    try:
        with transaction(engine) as s:
            doc = documents.get(s, document_id)
            if doc.status != "removed":
                documents.set_status(s, doc, "failed", error[:2000])
    except Refused:
        pass

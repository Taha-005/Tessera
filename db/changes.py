"""Change log. Every db/ function calls `log()` in the SAME transaction as its change, so a change that fails
leaves no log row, and a log row always means the change happened. The table is add-only (triggers).

An import writes ONE summary row (db/imports.py): while an import runs, the per-record rows are skipped.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from db.errors import Refused

ACTIONS = ("create", "update", "delete", "approve", "import")
BY = ("person", "agent", "import")
_SUMMARY_ONLY = "tessera_summary_only"


def row(obj) -> dict | None:
    """A record as a plain dict (JSON-safe), for before/after."""
    if obj is None:
        return None
    out = {}
    for col in inspect(obj).mapper.column_attrs:
        v = getattr(obj, col.key)
        out[col.key] = v.isoformat() if isinstance(v, (date, datetime)) else v
    return out


@contextmanager
def summary_only(s: Session):
    """Inside this block only `import` summary rows are written (used by db/imports.py)."""
    s.info[_SUMMARY_ONLY] = True
    try:
        yield
    finally:
        s.info.pop(_SUMMARY_ONLY, None)


def log(s: Session, what: str, record_id: str | None, action: str, before=None, after=None,
        term_id: str | None = None, by: str = "person", document_id: int | None = None,
        user_id: int | None = None) -> None:
    from db.models import ChangeLog
    from db.reference import now_iso

    if s.info.get(_SUMMARY_ONLY):
        return
    if action not in ACTIONS or by not in BY:
        raise Refused(f"change log: bad action {action!r} or by {by!r}")
    s.add(ChangeLog(at=now_iso(), user_id=user_id, term_id=term_id, what=what,
                    record_id=None if record_id is None else str(record_id), action=action, before=before,
                    after=after, by=by, document_id=document_id))
    s.flush()


def recent(s: Session, term_id: str | None = None, document_id: int | None = None, limit: int = 100) -> list[dict]:
    from db.models import ChangeLog

    q = select(ChangeLog).order_by(ChangeLog.id.desc()).limit(max(1, min(limit, 1000)))
    if term_id:
        q = q.where(ChangeLog.term_id == term_id)
    if document_id:
        q = q.where(ChangeLog.document_id == document_id)
    return [row(r) for r in s.scalars(q)]

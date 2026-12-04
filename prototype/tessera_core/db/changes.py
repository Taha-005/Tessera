"""Change log hook. Every db/ function calls `log()` in the same transaction as its change.

Until the change_log table exists (stage 9) this only shapes rows; see db/changes.py history.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import inspect
from sqlalchemy.orm import Session


def row(obj) -> dict | None:
    """A record as a plain dict (JSON-safe), for before/after."""
    if obj is None:
        return None
    out = {}
    for col in inspect(obj).mapper.column_attrs:
        v = getattr(obj, col.key)
        out[col.key] = v.isoformat() if isinstance(v, (date, datetime)) else v
    return out


def log(s: Session, what: str, record_id: str | None, action: str, before=None, after=None,
        term_id: str | None = None, by: str = "person", document_id: int | None = None,
        user_id: int | None = None) -> None:
    """Placeholder until the change_log table (stage 9)."""
    return None

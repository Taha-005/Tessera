"""The workspace in the database: one entry per term (the app's workspace dict as JSON), the current term,
and export / import of an entry as a JSON file.

Every write is in the caller's transaction with its change_log row. A save names the version it read:
if the stored version moved on meanwhile, the save is refused (`Stale`) and nothing is written.
"""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from db import changes
from db import reference as ref
from db.errors import NotFound, Refused
from db.models import AppSetting, Term, Workspace


class Stale(Refused):
    """The entry was changed by someone else since the version the caller read."""

    def __init__(self, msg: str = "someone else changed this term; reload"):
        super().__init__(msg)


# ------------------------------------------------------------------ current term


def term_for_day(day: date) -> str:
    """The term a date falls in: Aug-Dec fall, Jan-May spring, Jun-Jul summer (Banner code)."""
    if day.month >= 8:
        return ref.term_id_for("fall", f"{day.year}-{(day.year + 1) % 100:02d}")
    year = f"{day.year - 1}-{day.year % 100:02d}"
    return ref.term_id_for("spring" if day.month <= 5 else "summer", year)


def _setting(s: Session) -> AppSetting:
    row = s.get(AppSetting, 1)
    if row is None:  # created by migration 0009; recreated if someone deleted it
        row = AppSetting(id=1)
        s.add(row)
        s.flush()
    return row


def current_term(s: Session) -> str | None:
    return _setting(s).current_term_id


def set_current_term(s: Session, term_id: str, by: str = "person") -> Term:
    t = ref.get_term(s, term_id)
    row = _setting(s)
    before = row.current_term_id
    if before != t.id:
        row.current_term_id = t.id
        s.flush()
        changes.log(s, "app_setting", "current_term", "update", before={"current_term_id": before},
                    after={"current_term_id": t.id}, term_id=t.id, by=by)
    return t


def ensure_current_term(s: Session, today: date | None = None) -> str:
    """The current term; on a database with none set: the term of today's date (created if missing)."""
    cur = current_term(s)
    if cur:
        return cur
    tid = term_for_day(today or date.today())
    ref.ensure_term(s, tid)
    set_current_term(s, tid, by="person")
    return tid


# ------------------------------------------------------------------ entries


def get_entry(s: Session, term_id: str) -> Workspace | None:
    return s.get(Workspace, term_id)


def has_entry(s: Session, term_id: str) -> bool:
    return s.scalar(select(Workspace.term_id).where(Workspace.term_id == term_id)) is not None


def save_entry(s: Session, term_id: str, data: dict, read_version: int, changed: list[str] | None = None,
               by: str = "person", user_id: int | None = None) -> int:
    """Store `data` as the term's entry if it is still at `read_version` (0 = no entry yet). Returns the new
    version. One change_log row: the versions and the top-level keys that changed (not the whole entry)."""
    ref.get_term(s, term_id)
    at = ref.now_iso()
    if read_version == 0:
        if has_entry(s, term_id):
            raise Stale()
        s.add(Workspace(term_id=term_id, data=data, version=1, updated_at=at, updated_by=user_id))
        s.flush()
        new = 1
        changes.log(s, "workspace", term_id, "create", after={"version": 1, "changed": changed},
                    term_id=term_id, by=by, user_id=user_id)
        return new
    res = s.execute(update(Workspace).where(Workspace.term_id == term_id, Workspace.version == read_version)
                    .values(data=data, version=read_version + 1, updated_at=at, updated_by=user_id))
    if res.rowcount != 1:
        raise Stale()
    changes.log(s, "workspace", term_id, "update", before={"version": read_version},
                after={"version": read_version + 1, "changed": changed}, term_id=term_id, by=by, user_id=user_id)
    return read_version + 1


def entry_info(s: Session, term_id: str) -> dict:
    w = get_entry(s, term_id)
    return {"term_id": term_id, "version": w.version if w else 0, "updated_at": w.updated_at if w else None,
            "updated_by": w.updated_by if w else None}


# ------------------------------------------------------------------ export / import (a JSON file)


def check_file(data) -> dict:
    """An entry read from a file must be a workspace dict (an object with the workspace's main lists)."""
    if not isinstance(data, dict):
        raise Refused("this file is not a workspace (expected a JSON object)")
    missing = [k for k in ("courses", "rules") if k not in data]
    if missing:
        raise Refused(f"this file is not a workspace: no {', '.join(missing)}")
    try:
        json.dumps(data)
    except (TypeError, ValueError) as e:
        raise Refused(f"this file is not plain JSON: {e}") from None
    return data


def term_status_for_import(s: Session, term_id: str, replace: bool) -> int:
    """The version an import must replace: 0 when the term has no entry; refused when it has one and
    `replace` is not set."""
    ref.get_term(s, term_id)
    w = get_entry(s, term_id)
    if w and not replace:
        raise Refused(f"term {term_id} already has a workspace; send replace=true to replace it")
    return w.version if w else 0


def require_entry(s: Session, term_id: str) -> Workspace:
    w = get_entry(s, term_id)
    if not w:
        raise NotFound(f"term {term_id} has no workspace yet")
    return w


# ------------------------------------------------------------------ instructors -> people


def instructor_names(ws: dict) -> list[str]:
    """Every instructor name the entry uses: the professor list, then card names not in it."""
    names = list(dict.fromkeys(ws.get("instructors") or []))
    return names + [n for n in (ws.get("cards") or {}) if n not in names]


def match_instructors(s: Session, ws: dict) -> dict[str, int | None]:
    """Name as shown -> person id, or None when no single person matches. The entry's own `people` map
    (last, first from the imports) is tried first, then the name as written (db.reference.match_person)."""
    out: dict[str, int | None] = {}
    people = ws.get("people") or {}
    for name in instructor_names(ws):
        p = people.get(name) or {}
        hit = ref.find_person(s, p["last"], p.get("first", "")) if p.get("last") else None
        hit = hit or ref.match_person(s, name)
        out[name] = hit.id if hit else None
    return out

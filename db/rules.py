"""Rules across terms (data foundation B2): each rule's scope, and the required teaching load per rank.

Scope: `permanent` (copied to the next term) or `this_term` (not copied). A rule without one gets the default
for its origin and type when the entry is loaded or saved; the old value "term" (written by the assistant
before B2) means `this_term`.

Required load: `rank.courses_required` is the number of courses a person of that rank must teach per term.
It is the default TARGET of "full-timers first" (never a cap: the card's `max_load` stays the cap). The solver
counts taught meetings (a shared lecture once, TA-run parts 0), so the number is converted by `required_meetings`.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from db import changes
from db.errors import NotFound, Refused
from db.models import Rank

SCOPES = ("permanent", "this_term")
STRUCTURE_TYPES = ("course_days", "clash_exception")  # how a course is built: kept from term to term
COHORT_TYPES = ("no_clash_group", "cohort_overlap")   # rebuilt each term from the core plan
NOTES_ORIGINS = ("agent", "answer", "card_other")     # read from this term's notes and answers


def default_scope(rule: dict) -> str:
    """The scope a new rule gets (see db/DECISIONS.md, B2)."""
    origin, kind = rule.get("origin"), rule.get("type")
    if origin in ("defaults", "card"):
        return "permanent"            # department defaults; professor card fields (re-approved each term)
    if origin == "plan" or kind in COHORT_TYPES:
        return "this_term"            # cohort no-clash rules
    if origin in NOTES_ORIGINS:
        return "this_term"            # rules read from this term's notes
    if kind in STRUCTURE_TYPES:
        return "permanent"            # course structure (course format, sections that may share times)
    return "this_term"                # one-off rules (by hand, assistant, imported groups)


def ensure_scopes(ws: dict) -> None:
    """Every rule gets a scope: kept if set ("term" -> "this_term"), else the default."""
    for r in ws.get("rules") or []:
        sc = r.get("scope")
        if sc == "term":
            r["scope"] = "this_term"
        elif sc not in SCOPES:
            r["scope"] = default_scope(r)


def set_scope(ws: dict, rule_id: str, scope: str) -> dict:
    if scope == "term":
        scope = "this_term"
    if scope not in SCOPES:
        raise Refused(f"scope must be one of {', '.join(SCOPES)}, not {scope!r}")
    r = next((r for r in ws.get("rules") or [] if r["id"] == rule_id), None)
    if not r:
        raise NotFound(f"no rule {rule_id}")
    r["scope"] = scope
    return r


# ------------------------------------------------------------------ required load per rank


def required_meetings(courses_required: int | None) -> int | None:
    """Courses required per term -> the solver's taught-meeting count used as the full-timer target.

    One course = one taught meeting: a lecture section the person teaches is 1 (shared lecture: once), a lab
    COURSE section (e.g. EECE 901L) the person teaches is 1, and a lab, recitation or tutorial PART of a
    lecture course is 0 (TA-run, not a course). So the count is the number itself; None stays None (not given).
    """
    if courses_required is None:
        return None
    n = int(courses_required)
    if n < 0:
        raise Refused("courses required cannot be negative")
    return n


def rank_table(s: Session) -> list[dict]:
    return [{"name": r.name, "courses_required": r.courses_required}
            for r in s.scalars(select(Rank).order_by(Rank.name))]


def set_courses_required(s: Session, rank: str, courses: int | None, by: str = "person") -> Rank:
    r = s.get(Rank, rank)
    if not r:
        raise NotFound(f"unknown rank {rank!r}")
    if courses is not None and (not isinstance(courses, int) or isinstance(courses, bool) or not 0 <= courses <= 20):
        raise Refused("courses required must be a whole number from 0 to 20, or empty")
    before = {"name": r.name, "courses_required": r.courses_required}
    r.courses_required = courses
    s.flush()
    changes.log(s, "rank", r.name, "update", before=before, after={"name": r.name, "courses_required": courses}, by=by)
    return r


def required_targets(s: Session, ws: dict) -> dict[str, int]:
    """Instructor (as shown) -> target meetings from their rank's courses_required, for those whose rank has
    one. The rank comes from the person table (the faculty file wins), else the entry's faculty list."""
    from db import workspace as dbw
    from db.models import Person
    from core.registrar import person_key
    req = {r.name.lower(): r.courses_required for r in s.scalars(select(Rank)) if r.courses_required is not None}
    if not req:
        return {}
    listed = {person_key(f["last"], f["first"]): f.get("rank") for f in ws.get("faculty") or []}
    out = {}
    for name, pid in dbw.match_instructors(s, ws).items():
        rank = s.get(Person, pid).rank if pid else None
        if rank is None:
            p = (ws.get("people") or {}).get(name) or {}
            rank = listed.get(person_key(p.get("last", ""), p.get("first", ""))) if p else None
        n = required_meetings(req.get((rank or "").lower()))
        if n is not None:
            out[name] = n
    return out


_cache: dict = {}
CACHE_SECONDS = 5.0


def targets_from_ranks(ws: dict) -> dict[str, int]:
    """`required_targets` on the app's database, cached a few seconds (the view asks for it on every answer).
    Any database problem means "no rank numbers" (the estimate is used, as before B2)."""
    import json
    import time

    from db.engine import ensure_ready, look
    try:
        eng = ensure_ready()
        key = (str(eng.url), json.dumps([ws.get("instructors"), ws.get("people"), ws.get("faculty"),
                                         sorted(ws.get("cards") or {})], sort_keys=True, default=str))
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return dict(hit[1])
        with look(eng) as s:
            got = required_targets(s, ws)
        _cache.clear()
        _cache[key] = (time.monotonic(), got)
        return dict(got)
    except Exception:  # noqa: BLE001 - the solver must still run without the database numbers
        return {}


def forget_targets() -> None:
    _cache.clear()

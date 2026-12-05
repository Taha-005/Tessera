"""Starting a new term from a previous one (data foundation B3), and the course format record.

`build_entry` makes the new term's workspace entry from the source term's (normally last year's same term):
- Offering: the source's courses, parts and sections (who teaches cleared); a course with a `course_format`
  record takes its parts from the record. A course whose parts or number of sections differ between the
  source term and the record is listed under "changed structure" (and flagged on the Courses tab).
- Rules: `permanent` rules are copied (department defaults and course structure stay approved; card-field
  rules come back `pending`); `this_term` rules are not copied.
- Cards: fields come back as proposals to approve again; notes, the dated note history and Q&A answers are kept.
- Who can teach: everyone who lectured the course in the last 3 years (history tables) plus the source term's
  can-teach list, all `pending` in `start_report.proposed` until a person approves (then they join the pool).
- Planning: the term's own department core plan (uploaded planning workbook) wins; else the source's core plan
  is copied. Projections are never copied (last year's numbers). The core-plan-vs-catalogue check is kept in
  the report for the Planning tab.
- Seats: inputs (seats, room maximum, e-classrooms, take rate) are copied; this term's own decisions
  (section overrides, borderline answers) are not.
"""

from __future__ import annotations

import copy

from sqlalchemy import select
from sqlalchemy.orm import Session

from db import changes
from db import reference as ref
from db.errors import NotFound
from db.models import CourseFormat

YEARS_BACK = 3
SEAT_INPUTS = ("seats", "max_seats", "e_classrooms", "take_rate")       # copied to the next term
COURSE_KEEP = ("id", "title", "also", "components", "last_enrolled", "last_counts", "caps", "seats_note") + SEAT_INPUTS
SEAT_FIELDS = SEAT_INPUTS + ("plan_override", "borderline")            # edit history kept for these


# ------------------------------------------------------------------ course format records


def format_of(course: dict) -> dict:
    """A course's structure as stored in course_format: its parts and its number of sections."""
    comps = [{k: v for k, v in p.items() if k in ("kind", "name", "slot_kinds", "teacher", "groups")}
             for p in course.get("components") or []]
    return {"components": comps, "sections": len(course.get("sections") or [])}


def get_format(s: Session, code: str) -> dict | None:
    row = s.get(CourseFormat, code)
    return copy.deepcopy(row.format) if row else None


def list_formats(s: Session) -> list[dict]:
    return [{"course_code": r.course_code, "format": r.format, "updated_at": r.updated_at}
            for r in s.scalars(select(CourseFormat).order_by(CourseFormat.course_code))]


def set_format(s: Session, code: str, fmt: dict, by: str = "person") -> CourseFormat:
    code = ref.normal_code(code)
    if not isinstance(fmt, dict) or not isinstance(fmt.get("components"), list) or not fmt["components"]:
        from db.errors import Refused
        raise Refused("a course format needs its parts (components)")
    fmt = {"components": fmt["components"], "sections": int(fmt.get("sections") or 0)}
    row = s.get(CourseFormat, code)
    before = {"format": row.format} if row else None
    if row:
        row.format, row.updated_at = fmt, ref.now_iso()
    else:
        row = CourseFormat(course_code=code, format=fmt, updated_at=ref.now_iso())
        s.add(row)
    s.flush()
    changes.log(s, "course_format", code, "update" if before else "create", before=before, after={"format": fmt}, by=by)
    return row


# ------------------------------------------------------------------ who can teach


def lectured_recently(s: Session, code: str, term_id: str) -> dict[str, list[str]]:
    """Name (display name, or as written) -> the terms in the last YEARS_BACK years before `term_id` in which
    they lectured the course (or taught the lab course)."""
    from db.history import who_taught
    year = int(term_id[:4])
    out: dict[str, list[str]] = {}
    try:
        rows = who_taught(s, ref.normal_code(code))
    except Exception:  # noqa: BLE001 - a code the history does not know: nobody
        return out
    for r in rows:
        if r["term_id"] < term_id and int(r["term_id"][:4]) >= year - YEARS_BACK:
            out.setdefault(r["name"], []).append(r["term_id"])
    return {n: sorted(set(t), reverse=True) for n, t in out.items()}


# ------------------------------------------------------------------ the new entry


def _planning(s: Session, source_ws: dict, term_id: str, notes: list[str]) -> dict | None:
    from core.planning import empty_plan
    from db import planning as dbp
    term = ref.get_term(s, term_id)
    src = copy.deepcopy(source_ws.get("planning")) if source_ws.get("planning") else None
    mine = dbp.core_plan(s, term_id, term.season)
    if not mine and not src:
        return None
    plan = src or empty_plan()
    plan["projections"] = dbp.projections(s, term_id)
    if not plan["projections"]:
        notes.append("projections: none uploaded for this term yet (last year's are not copied)")
    if mine:
        plan["core_plan"] = {f"{prog} {cohort}": list(courses) for (cohort, prog), courses in mine.items()}
        notes.append("core plan: the department's core plan for this term (uploaded planning workbook)")
    else:
        notes.append("core plan: copied from the source term (no planning workbook uploaded for this term yet)")
    return plan


def build_entry(s: Session, source_ws: dict, source_term: str, term_id: str) -> dict:
    """The new term's entry (not stored). `source_ws` is the source entry as the app loads it."""
    from api.cards import empty_card, sync_rules
    from api.workspace import empty
    from db import planning as dbp
    from db.rules import ensure_scopes
    target = ref.get_term(s, term_id)
    src = copy.deepcopy(source_ws)
    ensure_scopes(src)
    ws = empty()
    ws.update(term_name=target.name, settings=src.get("settings") or ws["settings"],
              slot_kinds=src.get("slot_kinds") or ws["slot_kinds"], instructors=list(src.get("instructors") or []),
              people=src.get("people") or {}, faculty=src.get("faculty") or [], mappings=src.get("mappings") or {},
              counters=src.get("counters") or {}, defaults_seeded=src.get("defaults_seeded") or [])
    notes: list[str] = []

    # offering + course format
    changed, proposed = [], {}
    for c in src.get("courses") or []:
        new = {k: copy.deepcopy(v) for k, v in c.items() if k in COURSE_KEEP}
        new["sections"] = [{"id": x["id"], **({"parts": x["parts"]} if x.get("parts") else {})}
                           for x in c.get("sections") or []]
        taught: dict[str, int] = {}
        for x in c.get("sections") or []:
            for who in {x.get("instructor"), *(x.get("teachers") or {}).values()} - {None, ""}:
                taught[who] = taught.get(who, 0) + 1
        new["last_year"] = taught
        new["pool"] = []
        mine, rec = format_of(c), get_format(s, c["id"])
        if rec is None:
            set_format(s, c["id"], mine, by="import")
        else:
            why = []
            if rec["components"] != mine["components"]:
                why.append("parts or format differ from the course format record (the record is used)")
                new["components"] = copy.deepcopy(rec["components"])
            if rec.get("sections") and rec["sections"] != mine["sections"]:
                why.append(f"sections: {mine['sections']} in {source_term}, {rec['sections']} in the course format record")
            if why:
                changed.append({"course": c["id"], "reasons": why})
        ws["courses"].append(new)
        # who can teach: lectured in the last 3 years + the source term's can-teach list, all pending
        cand: dict[str, str] = {}
        for name, terms in lectured_recently(s, c["id"], term_id).items():
            cand[name] = f"lectured it in {', '.join(terms)}"
        for name in c.get("pool") or []:
            cand[name] = (cand[name] + "; " if name in cand else "") + f"could teach it in {source_term}"
        if cand:
            proposed[c["id"]] = [{"name": n, "why": w, "status": "pending"} for n, w in sorted(cand.items())]

    # rules: permanent ones (card rules are rebuilt from the cards below, as pending)
    ws["rules"] = [copy.deepcopy(r) for r in src.get("rules") or []
                   if r.get("scope") == "permanent" and r.get("origin") != "card"]

    # cards: fields come back as proposals (re-approve each term); notes, history and answers stay
    for name, card in (src.get("cards") or {}).items():
        new = {**empty_card(), **{k: copy.deepcopy(v) for k, v in card.items()
                                  if k in ("notes", "history", "answers", "fields", "rank", "employment",
                                           "target_load", "person_id")}}
        new["from"] = {k: "notes" for k in new.get("fields") or {}}
        new["status"] = "idle"
        ws["cards"][name] = new
        sync_rules(ws, name)

    ws["planning"] = _planning(s, src, term_id, notes)
    check = dbp.core_plan_check(s, term_id) if dbp.core_plan(s, term_id, target.season) else []
    ws["history"] = [{"at": ref.now_iso(), "change": f"term started from {source_term}", "who": "person"}]
    ws["start_report"] = {"from_term": source_term, "at": ref.now_iso(), "changed_structure": changed,
                          "proposed": proposed, "notes": notes, "core_plan_check": check,
                          "rules_copied": [r["id"] for r in ws["rules"]],
                          "rules_not_copied": [r["id"] for r in src.get("rules") or [] if r.get("scope") != "permanent"]}
    return ws


def decide_teacher(ws: dict, course_id: str, name: str, approve: bool) -> dict:
    """A person approves (the name joins the course's can-teach list) or rejects one proposed teacher."""
    rep = ws.get("start_report") or {}
    item = next((p for p in (rep.get("proposed") or {}).get(course_id, []) if p["name"] == name), None)
    course = next((c for c in ws.get("courses") or [] if c["id"] == course_id), None)
    if not item or not course:
        raise NotFound(f"no proposed teacher {name!r} for {course_id}")
    item["status"] = "approved" if approve else "rejected"
    item["at"] = ref.now_iso()
    if approve:
        if name not in (course.get("pool") or []):
            course["pool"] = [*(course.get("pool") or []), name]
        if name not in ws["instructors"]:
            ws["instructors"].append(name)
    elif name in (course.get("pool") or []):
        course["pool"] = [x for x in course["pool"] if x != name]
    return item


# ------------------------------------------------------------------ seats: edit history


def seat_values(ws: dict) -> dict[tuple[str, str, str], object]:
    """(course, field, key) -> value for every seat input and override of the offering."""
    out = {}
    for c in ws.get("courses") or []:
        for f in SEAT_FIELDS:
            v = c.get(f)
            if isinstance(v, dict):
                for k, x in v.items():
                    out[(c["id"], f, k)] = x
            elif v is not None:
                out[(c["id"], f, "")] = v
    return out


def seat_edits(before: dict, after: dict, who: str, at: str) -> list[dict]:
    """History lines for every seat input or override that changed (who, when, before, after)."""
    out = []
    for key in sorted(set(before) | set(after), key=str):
        b, a = before.get(key), after.get(key)
        if b == a:
            continue
        course, field, part = key
        label = f"{field.replace('_', ' ')}{' ' + part if part else ''}"
        out.append({"at": at, "change": f"{course} {label}: {'—' if b is None else b} → {'—' if a is None else a}",
                    "who": who, "course": course, "field": field, "part": part or None, "before": b, "after": a})
    return out

"""History of what was taught: sections, meetings, teaching, and the questions asked of them.

Who taught = the instructor on a lecture course's lecture row, or on a lab course's row. Recitation and
lab-session teachers are not stored as teaching.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from db import changes
from db.errors import NotFound, Refused
from db.models import DAY_SETS, MEETING_KINDS, Meeting, Person, Section, Teaching, Term
from db.reference import get_term, match_person

DAYS = "MTWRF"


def norm_days(written: str) -> str:
    """'M,W,F' / 'w f' / 'MWF' -> 'MWF' (MTWRF order). Refuses anything else."""
    letters = re.sub(r"[\s,;/]+", "", (written or "").upper())
    if not letters or any(ch not in DAYS for ch in letters) or len(set(letters)) != len(letters):
        raise Refused(f"days must be letters from MTWRF, not {written!r}")
    return "".join(d for d in DAYS if d in letters)


def add_section(s: Session, term_id: str, crn: str, course_code: str, document_id: int | None = None,
                by: str = "person", **fields) -> Section:
    get_term(s, term_id)
    crn = str(crn or "").strip()
    if not re.fullmatch(r"\d{5}", crn):
        raise Refused(f"a CRN has 5 digits, not {crn!r}")
    if s.scalar(select(Section.id).where(Section.term_id == term_id, Section.crn == crn)):
        raise Refused(f"CRN {crn} is already stored for term {term_id}")
    sec = Section(term_id=term_id, crn=crn, course_code=course_code, document_id=document_id, **fields)
    s.add(sec)
    s.flush()
    changes.log(s, "section", str(sec.id), "create", after=changes.row(sec), term_id=term_id, by=by,
                document_id=document_id)
    return sec


def add_meeting(s: Session, section: Section, kind: str, days: str | None = None, start: str | None = None,
                end: str | None = None, document_id: int | None = None, **fields) -> Meeting:
    if kind not in MEETING_KINDS:
        raise Refused(f"meeting kind must be one of {', '.join(MEETING_KINDS)}, not {kind!r}")
    if days is not None and days not in DAY_SETS:
        days = norm_days(days)
    m = Meeting(section_id=section.id, kind=kind, days=days, start=start, end=end, document_id=document_id,
                **fields)
    s.add(m)
    s.flush()
    changes.log(s, "meeting", str(m.id), "create", after=changes.row(m), term_id=section.term_id,
                document_id=document_id)
    return m


def add_teaching(s: Session, section: Section, name_as_written: str, document_id: int | None = None) -> Teaching:
    name = " ".join((name_as_written or "").split())
    if not name:
        raise Refused("a teacher needs a name")
    p = match_person(s, name)
    t = Teaching(section_id=section.id, person_id=p.id if p else None, name_as_written=name,
                 document_id=document_id)
    s.add(t)
    s.flush()
    changes.log(s, "teaching", str(t.id), "create", after=changes.row(t), term_id=section.term_id,
                document_id=document_id)
    return t


def link_teaching(s: Session, document_id: int | None = None) -> int:
    """Link teaching rows that have no person yet to the person their written name now matches."""
    linked = 0
    for t in s.scalars(select(Teaching).where(Teaching.person_id.is_(None))):
        p = match_person(s, t.name_as_written)
        if p:
            t.person_id = p.id
            linked += 1
    s.flush()
    if linked:
        changes.log(s, "teaching", None, "update", after={"linked": linked}, by="import", document_id=document_id)
    return linked


def _person(s: Session, person: int | str) -> Person:
    p = s.get(Person, person) if isinstance(person, int) else match_person(s, str(person))
    if not p:
        raise NotFound(f"unknown person {person!r}")
    return p


def _rows(s: Session, *where):
    q = (select(Section, Teaching, Term).join(Teaching, Teaching.section_id == Section.id)
         .join(Term, Term.id == Section.term_id).where(*where).order_by(Section.term_id, Section.course_code,
                                                                          Section.number, Section.crn))
    return s.execute(q).all()


def courses_taught(s: Session, person: int | str, term_id: str) -> list[dict]:
    """Sections a person taught in one term: [{course, section, crn}]."""
    p = _person(s, person)
    return [{"course": sec.course_code, "section": sec.number, "crn": sec.crn}
            for sec, _t, _term in _rows(s, Teaching.person_id == p.id, Section.term_id == term_id)]


def teaching_history(s: Session, person: int | str) -> list[dict]:
    """Every term a person taught in: [{term_id, term, courses: {code: number of sections}}], oldest first."""
    p = _person(s, person)
    out: dict[str, dict] = {}
    for sec, _t, term in _rows(s, Teaching.person_id == p.id):
        e = out.setdefault(term.id, {"term_id": term.id, "term": term.name, "courses": {}})
        e["courses"][sec.course_code] = e["courses"].get(sec.course_code, 0) + 1
    return list(out.values())


def who_taught(s: Session, course_code: str) -> list[dict]:
    """Who taught a course (lecture instructor, or the lab course's instructor), term by term:
    [{term_id, term, person_id, name, sections}]. Unlinked names are shown as written."""
    out: dict[tuple, dict] = {}
    for sec, t, term in _rows(s, Section.course_code == course_code):
        name = s.get(Person, t.person_id).display_name if t.person_id else t.name_as_written
        e = out.setdefault((term.id, t.person_id, name), {"term_id": term.id, "term": term.name,
                                                          "person_id": t.person_id, "name": name, "sections": 0})
        e["sections"] += 1
    return list(out.values())

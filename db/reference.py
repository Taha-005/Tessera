"""Reference data: terms, ranks, people, courses (lecture and lab), cross-lists, users.

Every function takes an open session (`with db.engine.transaction() as s:`) and never commits: the caller's
transaction is all or nothing. Values are checked here for clear messages; the tables check them again.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.planning import norm_code
from core.registrar import display_names, person_key
from db import changes
from db.errors import NotFound, Refused
from db.models import (COURSE_KINDS, PERSON_KINDS, ROLES, SEASONS, TERM_STATUS, Course, CrossList, LabCourse,
                       LectureCourse, Person, Rank, Term, User)

SEASON_DIGIT = {"fall": "10", "spring": "20", "summer": "30"}
CODE_RE = re.compile(r"^([A-Z]{2,5}) (\d{3})([A-Z]?)$")
YEAR_RE = re.compile(r"^(\d{4})-(\d{2})$")

# ------------------------------------------------------------------ terms


def check_year(academic_year: str) -> str:
    """'2026-27' (the second part is the next calendar year)."""
    m = YEAR_RE.match((academic_year or "").strip())
    if not m or (int(m.group(1)) + 1) % 100 != int(m.group(2)):
        raise Refused(f"academic year must look like 2026-27, not {academic_year!r}")
    return m.group(0)


def term_id_for(season: str, academic_year: str) -> str:
    """Banner code: the second calendar year + 10 fall / 20 spring / 30 summer (Fall 2026-27 -> 202710)."""
    season = (season or "").strip().lower()
    if season not in SEASONS:
        raise Refused(f"season must be one of {', '.join(SEASONS)}, not {season!r}")
    y = check_year(academic_year)
    return f"{int(y[:4]) + 1}{SEASON_DIGIT[season]}"


def term_from_id(term_id: str) -> tuple[str, str]:
    """202710 -> ('fall', '2026-27')."""
    m = re.fullmatch(r"(\d{4})([123]0)", (term_id or "").strip())
    if not m:
        raise Refused(f"a term code looks like 202710 (Fall 2026-27), not {term_id!r}")
    second = int(m.group(1))
    season = {v: k for k, v in SEASON_DIGIT.items()}[m.group(2)]
    return season, f"{second - 1}-{second % 100:02d}"


def term_name(season: str, academic_year: str) -> str:
    return f"{season.capitalize()} {academic_year}"


def add_term(s: Session, season: str, academic_year: str, status: str = "planning", by: str = "person") -> Term:
    tid = term_id_for(season, academic_year)
    if status not in TERM_STATUS:
        raise Refused(f"term status must be one of {', '.join(TERM_STATUS)}, not {status!r}")
    if s.get(Term, tid):
        raise Refused(f"term {tid} already exists")
    t = Term(id=tid, name=term_name(season.strip().lower(), academic_year.strip()), season=season.strip().lower(),
             academic_year=academic_year.strip(), status=status)
    s.add(t)
    s.flush()
    changes.log(s, "term", tid, "create", after=changes.row(t), term_id=tid, by=by)
    return t


def ensure_term(s: Session, term_id: str, status: str = "planning") -> Term:
    t = s.get(Term, term_id)
    if t:
        return t
    season, year = term_from_id(term_id)
    return add_term(s, season, year, status)


def get_term(s: Session, term_id: str) -> Term:
    t = s.get(Term, (term_id or "").strip())
    if not t:
        raise NotFound(f"unknown term {term_id!r}: create it first")
    return t


def list_terms(s: Session) -> list[Term]:
    return list(s.scalars(select(Term).order_by(Term.id)))


def set_term_status(s: Session, term_id: str, status: str, by: str = "person") -> Term:
    t = get_term(s, term_id)
    if status not in TERM_STATUS:
        raise Refused(f"term status must be one of {', '.join(TERM_STATUS)}, not {status!r}")
    before = changes.row(t)
    t.status = status
    s.flush()
    changes.log(s, "term", t.id, "update", before=before, after=changes.row(t), term_id=t.id, by=by)
    return t


# ------------------------------------------------------------------ ranks and users


def list_ranks(s: Session) -> list[str]:
    return list(s.scalars(select(Rank.name).order_by(Rank.name)))


def add_rank(s: Session, name: str, by: str = "person") -> Rank:
    name = " ".join((name or "").split())
    if not name:
        raise Refused("a rank needs a name")
    if s.get(Rank, name):
        raise Refused(f"rank {name!r} already exists")
    r = Rank(name=name)
    s.add(r)
    s.flush()
    changes.log(s, "rank", name, "create", after={"name": name}, by=by)
    return r


def find_rank(s: Session, written: str) -> str | None:
    """The rank as stored, matched ignoring case and extra spaces."""
    want = " ".join((written or "").split()).lower()
    return next((r for r in list_ranks(s) if r.lower() == want), None) if want else None


def add_user(s: Session, name: str, role: str, by: str = "person") -> User:
    if role not in ROLES:
        raise Refused(f"role must be one of {', '.join(ROLES)}, not {role!r}")
    if not (name or "").strip():
        raise Refused("a user needs a name")
    u = User(name=name.strip(), role=role)
    s.add(u)
    s.flush()
    changes.log(s, "user", str(u.id), "create", after=changes.row(u), by=by)
    return u


# ------------------------------------------------------------------ people


def key_of(last: str, first: str) -> str:
    """Same person across files (ignores case, accents, hyphens, spaces; only the first word of the first name)."""
    a, b = person_key(last, first)
    return f"{a}|{b}"


def refresh_display_names(s: Session) -> dict[int, tuple[str, str]]:
    """Recompute every display name (last name, or 'Last F.' when two people share a last name).
    Returns {person id: (old, new)} for the ones that changed."""
    people = list(s.scalars(select(Person).order_by(Person.id)))
    shown = display_names([(p.last, p.first) for p in people])
    changed = {p.id: (p.display_name, shown[(p.last.strip(), p.first.strip())]) for p in people
               if p.display_name != shown[(p.last.strip(), p.first.strip())]}
    for p in people:  # two steps, so a swap never trips the UNIQUE index
        if p.id in changed:
            p.display_name = f"~{p.id}"
    s.flush()
    for p in people:
        if p.id in changed:
            p.display_name = changed[p.id][1]
    s.flush()
    return changed


def _check_person(s: Session, rank: str, kind: str) -> str:
    stored = find_rank(s, rank)
    if not stored:
        raise Refused(f"unknown rank {rank!r} (known: {', '.join(list_ranks(s))})")
    if kind not in PERSON_KINDS:
        raise Refused(f"kind must be full_time or part_time, not {kind!r}")
    return stored


def add_person(s: Session, last: str, first: str, rank: str, kind: str, active: bool = True,
               by: str = "person", document_id: int | None = None) -> Person:
    last, first = " ".join((last or "").split()), " ".join((first or "").split())
    if not last:
        raise Refused("a person needs a last name")
    rank = _check_person(s, rank, kind)
    key = key_of(last, first)
    if s.scalar(select(Person).where(Person.key == key)):
        raise Refused(f"{last}, {first} is already in the list")
    p = Person(last=last, first=first, key=key, display_name=f"~new{key}", rank=rank, kind=kind, active=active)
    s.add(p)
    s.flush()
    refresh_display_names(s)
    changes.log(s, "person", str(p.id), "create", after=changes.row(p), by=by, document_id=document_id)
    return p


def update_person(s: Session, person_id: int, by: str = "person", document_id: int | None = None,
                  **fields) -> Person:
    p = s.get(Person, person_id)
    if not p:
        raise NotFound(f"unknown person {person_id}")
    before = changes.row(p)
    if "rank" in fields or "kind" in fields:
        fields["rank"] = _check_person(s, fields.get("rank", p.rank), fields.get("kind", p.kind))
    for k, v in fields.items():
        if k not in ("rank", "kind", "active"):
            raise Refused(f"{k} cannot be changed here")
        setattr(p, k, v)
    s.flush()
    if changes.row(p) != before:
        changes.log(s, "person", str(p.id), "update", before=before, after=changes.row(p), by=by,
                    document_id=document_id)
    return p


def find_person(s: Session, last: str, first: str) -> Person | None:
    return s.scalar(select(Person).where(Person.key == key_of(last, first)))


def list_people(s: Session, active_only: bool = False) -> list[Person]:
    q = select(Person).order_by(Person.last, Person.first)
    if active_only:
        q = q.where(Person.active.is_(True))
    return list(s.scalars(q))


def match_person(s: Session, written: str) -> Person | None:
    """The one person a name as written in a file means, or None when unclear.
    Accepts 'Last, First', 'First Last', 'Dr. First Last', a display name ('Testperson A.') or a lone last name
    (only when exactly one person has it)."""
    text = re.sub(r"^(dr|prof|professor)\.?\s+", "", " ".join((written or "").split()), flags=re.I)
    if not text:
        return None
    people = list_people(s)
    for p in people:
        if p.display_name.lower() == text.lower():
            return p
    tries: list[tuple[str, str]] = []
    if "," in text:
        last, first = (x.strip() for x in text.split(",", 1))
        tries.append((last, first))
    else:
        words = text.split()
        for i in range(1, len(words)):
            tries += [(" ".join(words[i:]), " ".join(words[:i])), (" ".join(words[:i]), " ".join(words[i:]))]
    for last, first in tries:
        hit = [p for p in people if p.key == key_of(last, first)]
        if len(hit) == 1:
            return hit[0]
    lone = [p for p in people if person_key(p.last, "")[0] == person_key(text, "")[0]]
    return lone[0] if len(lone) == 1 else None


# ------------------------------------------------------------------ courses


def split_code(code: str) -> tuple[str, int, str]:
    """'EECE 435L' -> ('EECE', 435, 'L'). Refuses anything that is not a course code."""
    m = CODE_RE.match(code or "")
    if not m:
        raise Refused(f"{code!r} is not a course code (like EECE 435 or EECE 435L)")
    return m.group(1), int(m.group(2)), m.group(3)


def normal_code(written: str) -> str:
    """Course code as stored: 'eece-435l' -> 'EECE 435L', '310' -> 'EECE 310'."""
    code = norm_code(written or "")
    split_code(code)
    return code


def ensure_course(s: Session, written: str, title: str | None = None, credits: int | None = None,
                  department: str | None = None, by: str = "person",
                  document_id: int | None = None) -> tuple[Course, bool]:
    """The course, created if new (lab when the code ends in L). Fills an empty title/credits, never
    overwrites. Returns (course, created)."""
    code = normal_code(written)
    prefix, number, suffix = split_code(code)
    kind = "lab" if suffix == "L" else "lecture"
    if credits is not None and (not isinstance(credits, int) or credits < 0):
        raise Refused(f"credits must be a whole number >= 0, not {credits!r}")
    c = s.get(Course, code)
    detail_cls = LabCourse if kind == "lab" else LectureCourse
    if c:
        d = s.get(detail_cls, code)
        before = changes.row(d)
        if title and not d.title:
            d.title = title.strip()
        if credits is not None and d.credits is None:
            d.credits = credits
        if changes.row(d) != before:
            s.flush()
            changes.log(s, f"{kind}_course", code, "update", before=before, after=changes.row(d), by=by,
                        document_id=document_id)
        return c, False
    c = Course(code=code, kind=kind)
    s.add(c)
    s.flush()
    d = detail_cls(code=code, kind=kind, prefix=prefix, number=number, title=(title or "").strip() or None,
                   credits=credits, department=(department or prefix))
    s.add(d)
    s.flush()
    changes.log(s, "course", code, "create", after={**changes.row(d)}, by=by, document_id=document_id)
    return c, True


def add_course(s: Session, written: str, title: str | None = None, credits: int | None = None,
               department: str | None = None, by: str = "person") -> Course:
    code = normal_code(written)
    if s.get(Course, code):
        raise Refused(f"course {code} already exists")
    return ensure_course(s, code, title, credits, department, by=by)[0]


def course_info(s: Session, code: str) -> dict | None:
    c = s.get(Course, code)
    if not c:
        return None
    d = s.get(LabCourse if c.kind == "lab" else LectureCourse, code)
    return {"code": c.code, "kind": c.kind, "prefix": d.prefix, "number": d.number, "title": d.title,
            "credits": d.credits, "department": d.department}


def find_lab(s: Session, number: int, prefix: str = "EECE") -> list[str]:
    """Lab course codes with this number ('321' -> ['EECE 321L']). Never returns lectures."""
    return list(s.scalars(select(LabCourse.code).where(LabCourse.number == int(number),
                                                        LabCourse.prefix == prefix.upper()).order_by(LabCourse.code)))


def find_lecture(s: Session, number: int, prefix: str = "EECE") -> list[str]:
    """Lecture course codes with this number ('503' -> ['EECE 503', 'EECE 503P']). Never returns labs."""
    return list(s.scalars(select(LectureCourse.code).where(LectureCourse.number == int(number),
                                                           LectureCourse.prefix == prefix.upper())
                          .order_by(LectureCourse.code)))


def list_courses(s: Session) -> list[dict]:
    return [course_info(s, c) for c in s.scalars(select(Course.code).order_by(Course.code))]


# ------------------------------------------------------------------ cross-lists


def _pair(a: str, b: str) -> tuple[str, str]:
    a, b = normal_code(a), normal_code(b)
    if a == b:
        raise Refused(f"{a} cannot be cross-listed with itself")
    return (a, b) if a < b else (b, a)


def find_cross_list(s: Session, term_id: str, a: str, b: str) -> CrossList | None:
    x, y = _pair(a, b)
    return s.scalar(select(CrossList).where(CrossList.term_id == term_id, CrossList.course_code == x,
                                            CrossList.also_code == y))


def add_cross_list(s: Session, term_id: str, a: str, b: str, by: str = "person",
                   document_id: int | None = None) -> CrossList:
    """Both orders are one pair; a pair already stored for the term is refused."""
    get_term(s, term_id)
    x, y = _pair(a, b)
    for code in (x, y):
        if not s.get(Course, code):
            raise Refused(f"unknown course {code}: add it first")
    if find_cross_list(s, term_id, x, y):
        raise Refused(f"{x} and {y} are already cross-listed in {term_id}")
    cl = CrossList(term_id=term_id, course_code=x, also_code=y)
    s.add(cl)
    s.flush()
    changes.log(s, "cross_list", str(cl.id), "create", after=changes.row(cl), term_id=term_id, by=by,
                document_id=document_id)
    return cl


def ensure_cross_list(s: Session, term_id: str, a: str, b: str, by: str = "import",
                      document_id: int | None = None) -> tuple[CrossList, bool]:
    found = find_cross_list(s, term_id, a, b)
    return (found, False) if found else (add_cross_list(s, term_id, a, b, by=by, document_id=document_id), True)


def cross_lists(s: Session, term_id: str) -> list[tuple[str, str]]:
    return [(c.course_code, c.also_code) for c in
            s.scalars(select(CrossList).where(CrossList.term_id == term_id).order_by(CrossList.course_code))]


_ = COURSE_KINDS  # re-exported for callers that validate kinds


def now_iso() -> str:
    """Current time, ISO-8601 UTC (how every timestamp in the database is written)."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")

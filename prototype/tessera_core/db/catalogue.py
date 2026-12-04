"""Catalogue plans: which courses each program's study plan puts in each term (I-XI) of a catalogue year.

A cohort follows the catalogue of the year it entered. In 2026-27: E1 -> 2026-27, E2 -> 2025-26,
E3 -> 2024-25, E4 -> 2023-24. Terms I-III = E1, IV-VI = E2, VII-IX = E3, X-XI = E4; I, IV, VII, X are fall;
II, V, VIII, XI spring; III, VI, IX summer.
"""

from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from db import changes
from db.errors import Refused
from db.models import COHORTS, PROGRAMS, CataloguePlan
from db.reference import check_year, get_term

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11}
SEASON_OF = {1: "fall", 2: "spring", 0: "summer"}


def season_of(term_no: int) -> str:
    return SEASON_OF[term_no % 3]


def term_no(written) -> int:
    t = str(written or "").strip().upper()
    n = ROMAN.get(t) or (int(t) if t.isdigit() else 0)
    if not 1 <= n <= 11:
        raise Refused(f"term must be I-XI or 1-11, not {written!r}")
    return n


def check_cohort(cohort: str) -> int:
    c = (cohort or "").strip().upper()
    if c not in COHORTS:
        raise Refused(f"cohort must be one of {', '.join(COHORTS)}, not {cohort!r}")
    return int(c[1])


def check_program(program: str) -> str:
    p = (program or "").strip().upper()
    if p not in PROGRAMS:
        raise Refused(f"program must be one of {', '.join(PROGRAMS)}, not {program!r}")
    return p


def shift_year(academic_year: str, back: int) -> str:
    y = int(check_year(academic_year)[:4]) - back
    return f"{y}-{(y + 1) % 100:02d}"


def catalogue_year_for(cohort: str, academic_year: str) -> str:
    """The catalogue a cohort follows in an academic year (the year it entered)."""
    return shift_year(academic_year, check_cohort(cohort) - 1)


def term_no_for(cohort: str, season: str) -> int | None:
    """E2 + spring -> 5 (V). None when the plan has no such term (E4 summer)."""
    n = 3 * (check_cohort(cohort) - 1) + {"fall": 1, "spring": 2, "summer": 3}[season]
    return n if n <= 11 else None


def loaded(s: Session, catalogue_year: str, program: str) -> bool:
    return s.scalar(select(CataloguePlan.id).where(CataloguePlan.catalogue_year == catalogue_year,
                                                   CataloguePlan.program == program).limit(1)) is not None


def expected_for(s: Session, program: str, cohort: str, academic_year: str, season: str) -> dict:
    """The catalogue's courses for a program cohort in an academic year and season."""
    program = check_program(program)
    year = catalogue_year_for(cohort, academic_year)
    info = {"program": program, "cohort": cohort.strip().upper(), "academic_year": academic_year, "season": season,
            "catalogue_year": year, "term_no": term_no_for(cohort, season), "loaded": loaded(s, year, program)}
    if not info["loaded"]:
        return {**info, "courses": [], "placeholders": [], "error": f"catalogue {year} not loaded for {program}"}
    if info["term_no"] is None:
        return {**info, "courses": [], "placeholders": [], "error": None}
    rows = list(s.scalars(select(CataloguePlan).where(CataloguePlan.catalogue_year == year,
                                                      CataloguePlan.program == program,
                                                      CataloguePlan.term_no == info["term_no"])
                          .order_by(CataloguePlan.id)))
    return {**info, "courses": [r.course_code for r in rows if r.course_code],
            "placeholders": [r.placeholder for r in rows if r.placeholder], "error": None}


def catalogue_for(s: Session, program: str, cohort: str, term_id: str) -> dict:
    """Which catalogue a program cohort follows in a term, and whether it is loaded."""
    term = get_term(s, term_id)
    e = expected_for(s, program, cohort, term.academic_year, term.season)
    return {"program": e["program"], "cohort": e["cohort"], "term_id": term.id, "catalogue_year": e["catalogue_year"],
            "term_no": e["term_no"], "loaded": e["loaded"]}


def expected_courses(s: Session, program: str, cohort: str, term_id: str) -> dict:
    """The catalogue's courses for this cohort in this term's season, or a clear 'not loaded' result."""
    term = get_term(s, term_id)
    return {"term_id": term.id, **expected_for(s, program, cohort, term.academic_year, term.season)}


def replace_plan(s: Session, catalogue_year: str, program: str, rows: list[dict], document_id: int) -> int:
    """Replace a catalogue year + program with these rows (in the caller's transaction)."""
    before = s.execute(delete(CataloguePlan).where(CataloguePlan.catalogue_year == catalogue_year,
                                                   CataloguePlan.program == program)).rowcount
    for r in rows:
        s.add(CataloguePlan(catalogue_year=catalogue_year, program=program, term_no=r["term_no"],
                            season=season_of(r["term_no"]), course_code=r.get("course_code"),
                            placeholder=r.get("placeholder"), credits=r.get("credits"), document_id=document_id))
    s.flush()
    changes.log(s, "catalogue_plan", f"{catalogue_year} {program}", "import",
                after={"rows": len(rows), "replaced": before}, by="import", document_id=document_id)
    return len(rows)


_ = re

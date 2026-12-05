"""Planning inputs of a term: projections, the department's core plan, other-department demand, lab lists,
and the check of the department's core plan against the catalogue."""

from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from db import catalogue as cat
from db import changes
from db.errors import Refused
from db.models import COHORTS, PROGRAMS, DeptCorePlan, LabCategory, OtherDemand, Projection
from db.reference import get_term, normal_code

PLAN_TABLES = (Projection, DeptCorePlan, OtherDemand, LabCategory)


def split_courses(cell: str) -> tuple[list[str], list[str]]:
    """'310 , 310L , 320' -> EECE 310, EECE 310L, EECE 320; 'feaa 200' -> FEAA 200. Returns (codes, unreadable)."""
    codes, bad = [], []
    for item in re.split(r"[,;\n]+", cell or ""):
        item = item.strip()
        if not item:
            continue
        try:
            code = normal_code(item)
        except Refused:
            bad.append(item)
            continue
        if code not in codes:
            codes.append(code)
    return codes, bad


def replace_term_plan(s: Session, term_id: str, plan: dict, document_id: int) -> dict:
    """Replace a term's planning inputs (all four tables) with this plan, in the caller's transaction."""
    get_term(s, term_id)
    dropped = sum(s.execute(delete(t).where(t.term_id == term_id)).rowcount or 0 for t in PLAN_TABLES)
    for p in plan["projection"]:
        s.add(Projection(term_id=term_id, document_id=document_id, **p))
    for p in plan["core_plan"]:
        s.add(DeptCorePlan(term_id=term_id, document_id=document_id, **p))
    for p in plan["other_demand"]:
        s.add(OtherDemand(term_id=term_id, document_id=document_id, **p))
    for p in plan["lab_category"]:
        s.add(LabCategory(term_id=term_id, document_id=document_id, **p))
    s.flush()
    counts = {k: len(plan[k]) for k in ("projection", "core_plan", "other_demand", "lab_category")}
    changes.log(s, "planning", term_id, "import", after={**counts, "replaced": dropped}, term_id=term_id,
                by="import", document_id=document_id)
    return counts


def projections(s: Session, term_id: str) -> dict[str, dict[str, int]]:
    """{cohort: {program: students}}."""
    out: dict[str, dict[str, int]] = {}
    for p in s.scalars(select(Projection).where(Projection.term_id == term_id)):
        out.setdefault(p.cohort, {})[p.program] = p.students
    return out


def core_plan(s: Session, term_id: str, season: str) -> dict[tuple[str, str], list[str]]:
    """{(cohort, program): [courses]} for one season block."""
    out: dict[tuple[str, str], list[str]] = {}
    q = select(DeptCorePlan).where(DeptCorePlan.term_id == term_id, DeptCorePlan.season == season) \
        .order_by(DeptCorePlan.id)
    for r in s.scalars(q):
        out.setdefault((r.cohort, r.program), []).append(r.course_code)
    return out


def core_plan_check(s: Session, term_id: str) -> list[dict]:
    """Department core plan vs the catalogue (expected_courses), per season, cohort and program: the courses
    on only one side, or why the catalogue side is missing."""
    term = get_term(s, term_id)
    out = []
    for season in ("fall", "spring"):
        plan = core_plan(s, term_id, season)
        if not plan:
            continue
        for cohort in COHORTS:
            for program in PROGRAMS:
                dept = plan.get((cohort, program), [])
                exp = cat.expected_for(s, program, cohort, term.academic_year, season)
                row = {"season": season, "cohort": cohort, "program": program,
                       "catalogue_year": exp["catalogue_year"], "term_no": exp["term_no"]}
                if exp["error"]:
                    out.append({**row, "error": exp["error"], "department": dept})
                    continue
                out.append({**row, "error": None,
                            "only_department": [c for c in dept if c not in exp["courses"]],
                            "only_catalogue": [c for c in exp["courses"] if c not in dept],
                            "catalogue_placeholders": exp["placeholders"]})
    return out

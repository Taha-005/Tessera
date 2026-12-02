"""Planning routes: projections, core plan, other-department demand, sections needed, cohort rules."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from api import models as m
from api.routes import _out, _store
from api.workspace import next_id, normalize_offering
from core import planning as P

router = APIRouter(prefix="/api/planning")


class PlanIn(BaseModel):
    programs: list[str] = Field(default_factory=list)
    cohorts: list[str] = Field(default_factory=list)
    projections: dict[str, dict[str, int]] = Field(default_factory=dict)
    core_plan: dict[str, list[str]] = Field(default_factory=dict)
    other_demand: dict[str, dict[str, int]] = Field(default_factory=dict)
    outside: list[str] = Field(default_factory=list)


class ApplyIn(BaseModel):
    course_ids: list[str] | None = None  # None = every course with enough data


class AddCourseIn(BaseModel):
    id: str = Field(min_length=1)
    title: str | None = None


def plan_view(ws: dict) -> dict[str, Any]:
    """Per course: students (and from whom), counts needed, counts now."""
    plan = ws.get("planning") or P.empty_plan()
    out = {}
    for c in ws["courses"]:
        n, why = P.students(plan, c["id"], c.get("also", []))
        eff = P.effective_students(plan, c)
        out[c["id"]] = {"students": n, "from": why, "effective": eff, "need": P.counts(c, eff),
                        "need_without_rate": P.counts(c, n), "computed": P.needed(c, eff), "now": P.current(c),
                        "last_enrolled": c.get("last_enrolled"), "suggested_rate": P.suggested_rate(plan, c),
                        "rate_used": P.rate_used(plan, c), "max_seats": P.max_seats(c),
                        "borderline": P.borderline(c, eff), "overflow": P.overflow(c, eff, P.current(c)),
                        "last_counts": c.get("last_counts")}
    return out


def apply_counts(ws: dict, ids: list[str] | None = None) -> list[str]:
    """Rebuild courses to the needed counts. Courses no cohort or department takes are left alone."""
    changed = []
    plan = ws.get("planning") or P.empty_plan()
    for i, c in enumerate(ws["courses"]):
        if ids is not None and c["id"] not in ids:
            continue
        n = P.effective_students(plan, c)
        want = P.counts(c, n)
        if not n or "missing" in want or want == P.current(c):
            continue
        ws["courses"][i] = P.rebuild(c, want)
        changed.append(c["id"])
    return changed


@router.put("", response_model=m.Workspace)
def put_plan(body: PlanIn, req: Request):
    s = _store(req)
    with s.lock:
        p = body.model_dump()
        p["core_plan"] = {k.strip(): [P.norm_code(c) for c in v if c.strip()] for k, v in p["core_plan"].items()}
        p["other_demand"] = {P.norm_code(k): v for k, v in p["other_demand"].items()}
        p["outside"] = [P.norm_code(c) for c in p["outside"]]
        s.ws["planning"] = p
        s.save()
        return _out(s)


@router.post("/apply", response_model=m.Workspace)
def apply(body: ApplyIn, req: Request):
    s = _store(req)
    with s.lock:
        apply_counts(s.ws, body.course_ids)
        normalize_offering(s.ws)
        s.save()
        return _out(s)


@router.post("/add-course", response_model=m.Workspace)
def add_course(body: AddCourseIn, req: Request):
    """A course from the plan that is not in the export (e.g. INDE 301): a standard lecture, seats empty."""
    s = _store(req)
    cid = P.norm_code(body.id)
    with s.lock:
        if any(c["id"] == cid for c in s.ws["courses"]):
            raise HTTPException(409, f"{cid} is already in the offering")
        kinds = [k for k in ("lecture_MWF", "lecture_TR") if k in s.ws["slot_kinds"]]
        s.ws["courses"].append({"id": cid, "title": body.title or "", "pool": [], "seats": {},
                                "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": kinds,
                                                "teacher": "section"}],
                                "sections": [{"id": f"{cid}-1"}]})
        normalize_offering(s.ws)
        s.save()
        return _out(s)


@router.post("/cohort-rules", response_model=m.Workspace)
def cohort_rules(req: Request):
    """Each cohort's scheduled courses -> one hard take-together rule (replaces earlier plan rules)."""
    s = _store(req)
    with s.lock:
        make_cohort_rules(s.ws)
        s.save()
        return _out(s)


def make_cohort_rules(ws: dict) -> list[str]:
    offered = {c["id"] for c in ws["courses"]} | {a for c in ws["courses"] for a in c.get("also", [])}
    rules, notes = P.cohort_rules(ws.get("planning") or P.empty_plan(), offered)
    ws["rules"] = [r for r in ws["rules"] if r.get("origin") != "plan"]
    for r in rules:
        r.update(id=next_id(ws, "K"), status="approved", origin="plan")
        ws["rules"].append(r)
    ws["groups_report"] = notes
    return notes


@router.get("/cohort-schedule")
def cohort_schedule(cohort: str, req: Request, contains: str | None = None) -> dict[str, Any]:
    """The most compact clash-free weeks for one cohort, from the last solved timetable."""
    s = _store(req)
    with s.lock:
        res, plan = s.ws.get("result") or {}, s.ws.get("planning") or P.empty_plan()
        if not res.get("timetable"):
            raise HTTPException(400, "Solve first: the cohort view is built from the timetable.")
        offered = {c["id"] for c in s.ws["courses"]}
        return P.cohort_schedules(res["timetable"], plan, offered, cohort, contains=contains)

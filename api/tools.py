"""The assistant's ONE list of tools.

Every action the assistant can take is a tool here, and every tool calls the existing API logic (the same
route functions and helpers the screens use), so the list can move to the database API later unchanged.

  kind "read":  answers a question; runs at once, changes nothing.
  kind "edit":  a PROPOSAL; the person sees before/after and presses Apply (all ticked edits or none).
  kind "run":   solve; runs at once but only makes a DRAFT timetable that a person may use or discard.

Edits run on a scratch copy of the workspace first (dry run); Apply runs them again on a fresh copy and
replaces the workspace only if every ticked edit passed.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable

from fastapi import HTTPException

from agent.describe import describe
from api import cards as C
from api import models as m
from api import planning as PL
from api import routes as R
from api.workspace import core_rule
from core import planning as P
from core.input_check import check_term


@dataclass
class Tool:
    name: str
    kind: str                 # read | edit | run
    doc: str
    params: dict[str, str]    # name -> short type/meaning ("?" prefix = optional)
    fn: Callable


TOOLS: dict[str, Tool] = {}


def tool(kind: str, doc: str, /, **params: str):
    def deco(fn):
        TOOLS[fn.__name__] = Tool(fn.__name__, kind, doc, params, fn)
        return fn
    return deco


class ToolError(Exception):
    pass


class _Scratch:
    """A store over a workspace copy: the route functions work on it; save() does nothing."""

    def __init__(self, ws: dict):
        self.ws, self.lock = ws, threading.RLock()

    def save(self) -> None:
        pass

    def replace(self, ws: dict) -> None:
        self.ws = ws


def _req(ws: dict):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(store=_Scratch(ws), llm_factory=None)))


def _course(ws: dict, cid: str) -> dict:
    code = P.norm_code(cid)
    for c in ws["courses"]:
        if c["id"] == code or code in (c.get("also") or []):
            return c
    raise ToolError(f"no course {cid} in the offering")


_TITLE = re.compile(r"^\s*(?:dr|prof|professor|mr|mrs|ms)\.?\s+", re.IGNORECASE)


def _prof(ws: dict, name: str) -> str:
    """The professor as listed. Titles are dropped ("Dr Nassar", "dr. k") and letter case is ignored, because
    documents and the LLM write names that way."""
    if not isinstance(name, str):
        raise ToolError(f"no professor {name!r}")
    if name in ws["instructors"]:
        return name
    bare = _TITLE.sub("", name).strip()
    for who in ws["instructors"]:
        if who == bare or who.casefold() == bare.casefold():
            return who
    raise ToolError(f"no professor {name}")


def _rule_params(ws: dict, params: dict) -> dict:
    """A rule's professor written the document's way ("Dr k") becomes the listed one ("k")."""
    if isinstance(params, dict) and isinstance(params.get("instructor_id"), str):
        return {**params, "instructor_id": _prof(ws, params["instructor_id"])}
    return params


def _rule(ws: dict, rid: str) -> dict:
    r = next((r for r in ws["rules"] if r["id"] == rid), None)
    if not r:
        raise ToolError(f"no rule {rid}")
    return r


def _put_courses(ws: dict) -> None:
    R.put_offering(m.OfferingIn.model_validate({"term_name": ws["term_name"], "slot_kinds": ws["slot_kinds"],
                                                "courses": ws["courses"], "instructors": ws["instructors"]}), _req(ws))


def _put_plan(ws: dict, plan: dict) -> None:
    PL.put_plan(PL.PlanIn.model_validate(plan), _req(ws))


def _rows(ws: dict, res_key: str = "result") -> list[dict]:
    return ((ws.get(res_key) or {}).get("timetable")) or []


def _row(r: dict) -> dict:
    return {"meeting": r.get("meeting") or r["section"], "part": r.get("part") or r["component"], "time": r["time"],
            "sections": r.get("sections") or [r["section"]],
            "teacher": r.get("instructor") or ("no teacher" if r.get("no_teacher") else "TA")}


# ================================================================== read


@tool("read", "Term at a glance: courses, rules, last solve (status, checker, over-cap, cohort overlaps), draft.")
def overview(ws: dict) -> dict:
    res = ws.get("result") or {}
    rules = ws["rules"]
    return {"term": ws["term_name"], "courses": len(ws["courses"]),
            "course_ids": [c["id"] for c in ws["courses"]],
            "professor_ids": list(ws["instructors"]),
            "sections": sum(len(c["sections"]) for c in ws["courses"]), "professors": len(ws["instructors"]),
            "rules": {s: sum(1 for r in rules if r["status"] == s) for s in ("approved", "pending", "rejected", "dropped")},
            "last_solve": {k: res.get(k) for k in ("status", "solved_at", "over_cap", "day_gap", "cohort_overlap",
                                                   "mixed_days", "no_teacher")} | {
                "seconds": (res.get("stats") or {}).get("total_seconds"),
                "checker": (res.get("check") or {}).get("passed")} if res else None,
            "draft_from_assistant": bool(ws.get("draft_result"))}


@tool("read", "Planning inputs: projections per year and program, core plan per cohort, other departments, outside courses.")
def planning(ws: dict) -> dict:
    return ws.get("planning") or P.empty_plan()


@tool("read", "One course: parts and allowed times, sections, pool, caps vs last year, seats, students and sections needed, who teaches it now.",
      course_id="course code, e.g. EECE 321L")
def course(ws: dict, course_id: str) -> dict:
    c = _course(ws, course_id)
    pv = PL.plan_view({**ws, "courses": [c]})[c["id"]]
    now: dict[str, int] = {}
    for r in _rows(ws):
        if r["course"] == c["id"] and r.get("instructor") and r["component"] == "lecture":
            now[r["instructor"]] = now.get(r["instructor"], 0) + len(r.get("sections") or [r["section"]])
    return {"id": c["id"], "title": c.get("title"), "sections": len(c["sections"]),
            "parts": [{"name": p.get("name") or p["kind"], "kind": p["kind"], "slot_kinds": p["slot_kinds"],
                       "starts": p.get("starts") or "full grid", "last_year_starts": p.get("last_starts"),
                       "shared_groups": len(p["groups"]) if p.get("groups") else None} for p in c.get("components", [])],
            "pool": c.get("pool"), "last_year_sections": c.get("last_year"), "caps": P.teach_caps(c),
            "cap_note": P.cap_note(c), "seats": c.get("seats"), "max_seats": P.max_seats(c),
            "take_rate": c.get("take_rate"),
            "students": {k: pv[k] for k in ("students", "from", "effective", "need", "now", "last_enrolled",
                                            "suggested_rate", "borderline", "overflow", "last_counts")},
            "teaching_now": now}


def _faculty_rank(ws: dict, name: str) -> str | None:
    """The rank from the faculty list (what the card shows when no rank was set on the card)."""
    from core.registrar import person_key
    p = (ws.get("people") or {}).get(name) or {}
    key = person_key(p.get("last", ""), p.get("first", ""))
    return next((f.get("rank") for f in ws.get("faculty", []) if person_key(f["last"], f["first"]) == key), None)


@tool("read", "One professor: card fields, courses they can teach, their rules, what they teach in the timetable and last year.",
      name="professor (as listed, e.g. Nassar)")
def professor(ws: dict, name: str) -> dict:
    name = _prof(ws, name)
    cd = (ws.get("cards") or {}).get(name) or C.empty_card()
    return {"name": name, "rank": cd.get("rank") or _faculty_rank(ws, name) or None,
            "rank_set_on_card": bool(cd.get("rank")),
            "employment": cd.get("employment"), "target_load": cd.get("target_load"),
            "card_fields": cd.get("fields"), "card_notes": cd.get("notes"),
            "can_teach": [c["id"] for c in ws["courses"] if name in (c.get("pool") or [])],
            "last_year": {c["id"]: (c.get("last_year") or {}).get(name) for c in ws["courses"]
                          if (c.get("last_year") or {}).get(name)},
            "rules": [{"id": r["id"], "text": describe(core_rule(r)), "status": r["status"]}
                      for r in ws["rules"] if name in json.dumps(r["params"])],
            "teaching": [_row(r) for r in _rows(ws) if r.get("instructor") == name]}


@tool("read", "Timetable rows (last solve), filtered by course, professor or section. draft=true reads the assistant's draft.",
      course_id="?course code", professor="?name", section="?section id, e.g. EECE 311-3", draft="?true/false")
def timetable(ws: dict, course_id: str | None = None, professor: str | None = None, section: str | None = None,
              draft: bool = False) -> list[dict]:
    rows = _rows(ws, "draft_result" if draft else "result")
    if course_id:
        rows = [r for r in rows if r["course"] == _course(ws, course_id)["id"]]
    if professor:
        rows = [r for r in rows if r.get("instructor") == professor]
    if section:
        rows = [r for r in rows if section in (r.get("sections") or [r["section"]])]
    return [_row(r) for r in rows[:120]]


@tool("read", "Why a section sits where it is: its meetings, allowed times, teacher's other meetings, the rules on it, and how the solver ranks goals.",
      section="section id, e.g. EECE 311-3")
def why_at(ws: dict, section: str) -> dict:
    cid = section.rsplit("-", 1)[0]
    c = _course(ws, cid)
    mine = [r for r in _rows(ws) if section in (r.get("sections") or [r["section"]])]
    if not mine:
        raise ToolError(f"{section} is not in the last timetable")
    who = {r.get("instructor") for r in mine} - {None}
    about = [r for r in ws["rules"] if r["status"] == "approved" and (
        c["id"] in json.dumps(r["params"]) or section in json.dumps(r["params"]) or any(w in json.dumps(r["params"]) for w in who))]
    return {"meetings": [_row(r) for r in mine],
            "allowed": {p.get("name") or p["kind"]: {"patterns": p["slot_kinds"], "starts": p.get("starts") or "full grid"}
                        for p in c.get("components", [])},
            "teacher_other_meetings": [_row(r) for r in _rows(ws) if r.get("instructor") in who and r not in mine],
            "rules": [{"id": r["id"], "text": describe(core_rule(r)), "hard": r.get("hard", True)} for r in about][:25],
            "solver_order": "hard rules always; then preferences > teaching balance (caps) > cohort overlaps > "
                            "professor day pattern (MWF or TR) > labs/recitations spread over days > same-time spread"}


@tool("read", "Per cohort: clash-free combinations, overlapping section pairs and expected students hit.")
def cohort_overlaps(ws: dict) -> list[dict]:
    if not _rows(ws):
        raise ToolError("solve first: the cohort check is built from the timetable")
    offered = {c["id"] for c in ws["courses"]}
    rep = P.cohort_report(_rows(ws), ws.get("planning") or P.empty_plan(), offered)
    return [{"cohort": r["cohort"], "ok": r["ok"], "combinations": r["combinations"], "overlaps": r["overlaps"],
             "students_hit": r["overlap_cost"], "pairs": r["overlap_pairs"][:5],
             "sections_without_combination": r["sections_without_combination"]} for r in rep]


@tool("read", "Rules, optionally filtered by status (approved/pending/rejected/dropped) or by a word in them.",
      status="?status", about="?word, course or professor")
def rules(ws: dict, status: str | None = None, about: str | None = None) -> list[dict]:
    out = []
    for r in ws["rules"]:
        text = describe(core_rule(r))
        if status and r["status"] != status:
            continue
        if about and about.lower() not in (text + json.dumps(r["params"])).lower():
            continue
        out.append({"id": r["id"], "text": text, "hard": r.get("hard", True), "weight": r.get("weight"),
                    "status": r["status"], "origin": r["origin"], "scope": r.get("scope") or "term"})
    return out[:80]


@tool("read", "The last changes applied through the assistant (newest last).")
def change_log(ws: dict) -> list[dict]:
    return (ws.get("assistant") or {}).get("log", [])[-20:]


# ================================================================== edit: planning


def _cohort(plan: dict, cohort: str) -> tuple[str, str]:
    """'CCE E2' (also 'E2 CCE', 'cce-e2') -> ('CCE', 'E2'), checked against the plan's programs and years."""
    words = [w.upper() for w in re.split(r"[\s\-_/]+", str(cohort).strip()) if w]
    prog = next((w for w in words if w in plan["programs"]), None)
    year = next((w for w in words if w in plan["cohorts"]), None)
    if len(words) != 2 or not prog or not year:
        raise ToolError(f"unknown cohort {cohort} (programs: {', '.join(plan['programs'])}; years: "
                        f"{', '.join(plan['cohorts'])}; add one with set_planning_lists)")
    return prog, year


@tool("edit", "Set the projected students of one cohort.", cohort="e.g. CCE E2", students="number")
def set_projection(ws: dict, cohort: str, students: int) -> None:
    plan = copy.deepcopy(ws.get("planning") or P.empty_plan())
    prog, year = _cohort(plan, cohort)
    plan["projections"].setdefault(year, {})[prog] = int(students)
    _put_plan(ws, plan)


@tool("edit", "Set the core courses of one cohort (the full list).", cohort="e.g. CCE E2", courses="list of course codes")
def set_core_plan(ws: dict, cohort: str, courses: list[str]) -> None:
    plan = copy.deepcopy(ws.get("planning") or P.empty_plan())
    prog, year = _cohort(plan, cohort)  # any cohort of the plan, also one with no core plan yet
    codes = [P.norm_code(x) for x in courses if str(x).strip()]  # "310L" -> "EECE 310L"
    plan["core_plan"][f"{prog} {year}"] = list(dict.fromkeys(codes))
    _put_plan(ws, plan)


@tool("edit", "Set students another department sends to a course (0 removes).", course_id="course code",
      department="e.g. MECH", students="number")
def set_other_demand(ws: dict, course_id: str, department: str, students: int) -> None:
    plan = copy.deepcopy(ws.get("planning") or P.empty_plan())
    code = P.norm_code(course_id)
    if int(students):
        plan["other_demand"].setdefault(code, {})[department] = int(students)
    else:  # removing demand that is not there changes nothing (and leaves no empty entry behind)
        d = plan["other_demand"].get(code)
        if not d or department not in d:
            return
        d.pop(department)
        if not d:
            plan["other_demand"].pop(code)
    _put_plan(ws, plan)


@tool("edit", "Rebuild courses to the section counts computed from the plan (all courses, or the ones named).",
      course_ids="?list of course codes")
def apply_section_counts(ws: dict, course_ids: list[str] | None = None) -> None:
    PL.apply(PL.ApplyIn(course_ids=[_course(ws, c)["id"] for c in course_ids] if course_ids else None), _req(ws))


@tool("edit", "Remake the take-together (cohort) rules from the core plan.")
def make_cohort_rules(ws: dict) -> None:
    PL.cohort_rules(_req(ws))


# ================================================================== edit: courses


COURSE_FIELDS = {"title", "pool", "caps", "seats", "max_seats", "take_rate", "plan_override", "borderline", "also",
                 "e_classrooms"}


@tool("edit", "Change course fields: pool (who can teach), caps {person: n}, seats, max_seats, take_rate, plan_override, borderline, title, "
      "also (the same course under other codes, e.g. [\"EECE 640\"]: cross-listed, meets together), e_classrooms (how many labs are "
      "40-seat e-classrooms).",
      course_id="course code", changes="object of field -> new value")
def edit_course(ws: dict, course_id: str, changes: dict) -> None:
    c = _course(ws, course_id)
    bad = set(changes) - COURSE_FIELDS
    if bad:
        raise ToolError(f"cannot change {', '.join(sorted(bad))} here")
    for k, v in changes.items():
        if v is None:
            c.pop(k, None)
        elif k == "caps":
            c["caps"] = {**(c.get("caps") or {}), **{_prof(ws, p): int(n) for p, n in v.items()}}
        elif k == "pool":
            c["pool"] = [_prof(ws, p) for p in v]
        elif k == "also":
            c["also"] = [P.norm_code(x) for x in v if str(x).strip()] or None
            if c["also"] is None:
                c.pop("also")
        elif k == "e_classrooms":
            if int(v) < 0:
                raise ToolError("e_classrooms cannot be negative")
            c["e_classrooms"] = int(v)
        else:
            c[k] = v
    for p in c.get("pool") or []:
        _prof(ws, p)
    _put_courses(ws)


@tool("edit", "Set how many sections a course has (parts that had one meeting per section follow).",
      course_id="course code", sections="number (the new total)",
      parts="?LEAVE OUT normally. Only to share a part: part -> number of meetings, fewer than sections, e.g. {\"lecture\": 4}")
def set_sections(ws: dict, course_id: str, sections: int, parts: dict | None = None) -> None:
    c = _course(ws, course_id)
    cur, n = P.current(c), int(sections)
    if n < 1:
        raise ToolError("a course needs at least 1 section")
    want = {"section": n, **{p: (n if cur.get(p) == cur["section"] else min(cur.get(p, n), n)) for p in P.part_names(c)},
            **{k: int(v) for k, v in (parts or {}).items()}}
    i = ws["courses"].index(c)
    new = {**P.rebuild(c, want), "plan_override": want}
    # Like the Courses tab: sections that stay keep their fixed teacher, parts and TA teachers; new ones copy the
    # last section's teacher. (rebuild alone starts every section empty.)
    old = {x["id"]: x for x in c["sections"]}
    last = c["sections"][-1] if c["sections"] else {}
    for x in new["sections"]:
        was = old.get(x["id"])
        keep = {k: copy.deepcopy(v) for k, v in (was or {}).items() if k in ("instructor", "parts", "teachers")}
        if was is None and last.get("instructor"):
            keep["instructor"] = last["instructor"]
        x.update(keep)
    ws["courses"][i] = new
    _put_courses(ws)


@tool("edit", "Allowed start times of one part: a list of HH:MM, \"full grid\", or \"last year\".",
      course_id="course code", part="part name, e.g. lab", starts="list | \"full grid\" | \"last year\"")
def set_part_times(ws: dict, course_id: str, part: str, starts) -> None:
    c = _course(ws, course_id)
    p = next((x for x in c.get("components", []) if (x.get("name") or x["kind"]) == part), None)
    if not p:
        raise ToolError(f"{c['id']} has no part {part}")
    if starts == "full grid":
        p.pop("starts", None)
    elif starts == "last year":
        if not p.get("last_starts"):
            raise ToolError(f"no last-year times for {c['id']} {part}")
        p["starts"] = list(p["last_starts"])
    else:
        p["starts"] = sorted(starts)
    _put_courses(ws)


@tool("edit", "Add a course from the plan that is not in the offering (a standard lecture).", course_id="course code",
      title="?title")
def add_course(ws: dict, course_id: str, title: str | None = None) -> None:
    PL.add_course(PL.AddCourseIn(id=course_id, title=title), _req(ws))


@tool("edit", "Remove a course from the offering.", course_id="course code")
def remove_course(ws: dict, course_id: str) -> None:
    c = _course(ws, course_id)
    ws["courses"] = [x for x in ws["courses"] if x is not c]
    _put_courses(ws)


# ================================================================== edit: professors


@tool("edit", "Edit a professor card. fields (null clears one): days = allowed day patterns, e.g. [\"TR\"] or "
      "[\"MWF\", \"MW\"]; 'not on Fridays' = [\"MTWR\"] (never a list that includes MWF); slots = available slots, any number, "
      "[{\"days\": \"TR\", \"start\": \"09:30\", \"end\": \"10:45\"}] (each class fits inside one; empty = any time); "
      "blocked = [{\"days\": \"F\", \"start\": \"08:00\", \"end\": \"19:00\"}]; "
      "preference = {\"kind\": \"mornings\" | \"afternoons\" | \"days\", \"days\": [..], \"weight\": 1-5}; "
      "max_load = sections in total; counts = {course: {\"max\": n} or {\"exact\": n}}. "
      "can_teach = the FULL list of course codes they can teach. rank, employment (full/part-time) and "
      "target_load are their own arguments (not fields), and can be changed here.",
      name="professor", fields="?object field -> value (null clears)", can_teach="?list of course codes",
      notes="?the card's notes text (replaces it)",
      rank="?e.g. Lecturer, Professor: set it whenever the person states a rank (\"\" = use the faculty list's rank again)",
      employment="?Full-time | Part-time | \"\"", target_load="?number of sections (\"\" clears)")
def edit_card(ws: dict, name: str, fields: dict | None = None, can_teach: list[str] | None = None,
              notes: str | None = None, rank: str | None = None, employment: str | None = None,
              target_load: int | str | None = None) -> None:
    name = _prof(ws, name)
    if fields:  # rank / employment / target load sent inside fields: they are the card header, not fields
        fields = dict(fields)
        rank = fields.pop("rank", rank)
        employment = fields.pop("employment", employment)
        target_load = fields.pop("target_load", target_load)
        fields = fields or None
    days = (fields or {}).get("days")
    if days and set("".join(days)) >= set("MTWRF"):
        raise ToolError(f"days {days} allow every weekday, so they restrict nothing; for 'not on Fridays' use [\"MTWR\"]")
    if isinstance(employment, str) and employment.strip().lower().replace("-", " ") in ("full time", "fulltime", "part time", "parttime"):
        employment = "Full-time" if employment.strip().lower().startswith("full") else "Part-time"
    if all(v is None for v in (fields, can_teach, notes, rank, employment, target_load)):
        raise ToolError("nothing to change on the card")
    C.put_card(name, C.CardIn(fields=fields, can_teach=[_course(ws, x)["id"] for x in can_teach] if can_teach is not None else None,
                              notes=notes, rank=rank, employment=employment, target_load=target_load), _req(ws))


@tool("edit", "Give named sections a FIXED teacher (null = back to the pool). Sections must exist (add them first).",
      course_id="course code", sections="list of section ids, e.g. [\"EECE 321L-17\"]", teacher="professor or null")
def assign_sections(ws: dict, course_id: str, sections: list[str], teacher: str | None) -> None:
    c = _course(ws, course_id)
    if teacher:
        teacher = _prof(ws, teacher)
    have = {x["id"]: x for x in c["sections"]}
    missing = [x for x in sections if x not in have]
    if missing:
        raise ToolError(f"no section {', '.join(missing)} in {c['id']}")
    for x in sections:
        if teacher:
            have[x]["instructor"] = teacher
        else:
            have[x].pop("instructor", None)
    _put_courses(ws)


@tool("edit", "Add a professor to the department list.", name="professor")
def add_professor(ws: dict, name: str) -> None:
    if name in ws["instructors"]:
        raise ToolError(f"{name} is already there")
    ws["instructors"].append(name.strip())
    _put_courses(ws)


@tool("edit", "Rename a professor everywhere.", old="current name", new="new name")
def rename_professor(ws: dict, old: str, new: str) -> None:
    R.rename_professor(m.RenameIn(old=_prof(ws, old), new=new), _req(ws))


# ================================================================== edit: rules


@tool("edit", "Add a rule (any rule type of the rule list). scope: \"term\" (this semester) or \"permanent\".",
      type="rule type", params="object", hard="?true = must, false = preference", weight="?1-5 for preferences",
      source="?why (the person's words)", scope="?term | permanent")
def add_rule(ws: dict, type: str, params: dict, hard: bool = True, weight: int | None = None,  # noqa: A002
             source: str | None = None, scope: str | None = None) -> None:
    params = _rule_params(ws, params)
    who = params.get("instructor_id")
    if who in ws["instructors"]:  # a card field can say it: fill the card, so the card shows it
        patch = C.card_patch({"type": type, "params": params, "hard": hard, "weight": weight, "scope": scope},
                             C.card(ws, who)["fields"], C.teaching(ws, who))
        if patch:
            C.put_card(who, C.CardIn(fields=patch), _req(ws))
            return
    R.add_rule(m.RuleIn(type=type, params=params, hard=hard, weight=weight if not hard else None,
                        source=source or "assistant", scope=scope or "term"), _req(ws))


@tool("edit", "Change a rule's params, must/preference, weight or scope (card rules: edit the card instead).",
      rule_id="e.g. H3", params="?object (replaces)", hard="?bool", weight="?1-5", scope="?term | permanent")
def change_rule(ws: dict, rule_id: str, params: dict | None = None, hard: bool | None = None,
                weight: int | None = None, scope: str | None = None) -> None:
    r = _rule(ws, rule_id)
    if r.get("card"):
        raise ToolError(f"{rule_id} comes from {r['card']}'s card: edit the card")
    h = r.get("hard", True) if hard is None else hard
    R.edit_rule(rule_id, m.RuleIn(type=r["type"], params=_rule_params(ws, params) if params is not None else r["params"], hard=h,
                                  weight=None if h else (weight or r.get("weight") or 3), source=r.get("source"),
                                  scope=scope or r.get("scope")), _req(ws))


@tool("edit", "Relax a rule: a must becomes a preference with this weight.", rule_id="e.g. H3", weight="?1-5 (default 3)")
def relax_rule(ws: dict, rule_id: str, weight: int = 3) -> None:
    if not _rule(ws, rule_id).get("hard", True):
        raise ToolError(f"{rule_id} is already a preference")
    change_rule(ws, rule_id, hard=False, weight=weight)


@tool("edit", "Approve or reject a pending rule.", rule_id="e.g. A4", status="approved | rejected")
def set_rule_status(ws: dict, rule_id: str, status: str) -> None:
    R.set_rule_status(_rule(ws, rule_id)["id"], m.StatusIn(status=status), _req(ws))


@tool("edit", "Delete a rule.", rule_id="e.g. H3")
def delete_rule(ws: dict, rule_id: str) -> None:
    R.delete_rule(_rule(ws, rule_id)["id"], _req(ws))


@tool("edit", "Apply fix options offered after a failed solve (ids from the explanation).", options="list of option ids")
def apply_fix(ws: dict, options: list[str]) -> None:
    R.fix_options(ws, options)


@tool("edit", "Set the solver time limit.", seconds="10 | 30 | 60 | 120 | 300")
def set_time_limit(ws: dict, seconds: int) -> None:
    R.put_settings(m.Settings.model_validate({**ws["settings"], "time_limit": int(seconds)}), _req(ws))


# ================================================================== edit: course format


def _part(c: dict, name: str) -> dict:
    p = next((x for x in c.get("components", []) if (x.get("name") or x["kind"]) == name), None)
    if not p:
        have = ", ".join(x.get("name") or x["kind"] for x in c.get("components", []))
        raise ToolError(f"{c['id']} has no part {name} (its parts: {have})")
    return p


def _kinds(ws: dict, names) -> list[str]:
    names = [names] if isinstance(names, str) else list(names or [])
    bad = [n for n in names if n not in ws["slot_kinds"]]
    if bad:
        raise ToolError(f"no slot kind {', '.join(bad)} (read slot_grid; add one with set_slot_kind)")
    if not names:
        raise ToolError("a part needs at least one slot kind")
    return names


def _share(c: dict, p: dict, n: int) -> None:
    """n sections per meeting (1 = each section has its own), consecutive sections together."""
    name = p.get("name") or p["kind"]
    if n <= 1:
        p.pop("groups", None)
        return
    ids = [x["id"] for x in c["sections"] if name in (x.get("parts") or [name])]
    if n > len(ids):
        raise ToolError(f"{c['id']} has only {len(ids)} sections with {name}; cannot share it by {n}")
    p["groups"] = [ids[i:i + n] for i in range(0, len(ids), n)]


@tool("edit", "Change a course's FORMAT: add, remove or change one part (lecture / lab / recitation). "
      "when = slot kinds from slot_grid the part may use (they set its days and length, e.g. a 165-minute lab kind for "
      "2h45); runs = \"professor\" or \"ta\" (a TA part has no professor rules); shared = sections per meeting "
      "(1 = each section has its own; 2 = one lecture for every 2 sections). To add a part give add=true and kind.",
      course_id="course code", part="part name (for a new part: leave out or give a name)", add="?true = new part",
      remove="?true = remove this part", kind="?lecture | lab | recitation", when="?list of slot kind names",
      runs="?professor | ta", shared="?number", rename="?new part name")
def edit_part(ws: dict, course_id: str, part: str | None = None, add: bool = False, remove: bool = False,
              kind: str | None = None, when: list[str] | str | None = None, runs: str | None = None,
              shared: int | None = None, rename: str | None = None) -> None:
    c = _course(ws, course_id)
    comps = c.setdefault("components", [])
    names = [x.get("name") or x["kind"] for x in comps]
    if kind is not None and kind not in ("lecture", "lab", "recitation"):
        raise ToolError("kind must be lecture, lab or recitation")
    if runs is not None and runs not in ("professor", "ta"):
        raise ToolError("runs must be professor or ta")
    if add:
        if not kind:
            raise ToolError("a new part needs a kind (lecture, lab or recitation)")
        name = part or kind
        k = 2
        while name in names:
            name, k = f"{kind} {k}", k + 1
        slots = _kinds(ws, when) if when is not None else P.default_slot_kinds(kind, ws["slot_kinds"])
        if not slots:
            raise ToolError("no slot kind fits this part: give when (read slot_grid)")
        p = {"kind": kind, "name": name, "slot_kinds": slots,
             "teacher": "section" if (runs or ("professor" if kind == "lecture" else "ta")) == "professor" else "ta"}
        comps.append(p)
        if shared:
            _share(c, p, int(shared))
        _put_courses(ws)
        return
    if not part:
        raise ToolError("say which part (its name), or add=true for a new one")
    p = _part(c, part)
    if remove:
        if len(comps) == 1:
            raise ToolError(f"{c['id']} needs at least one part; remove the course instead")
        comps.remove(p)
        for x in c["sections"]:
            if x.get("parts"):
                x["parts"] = [n for n in x["parts"] if n != part] or None
                if x["parts"] is None:
                    x.pop("parts")
            if x.get("teachers"):
                x["teachers"].pop(part, None)
        _put_courses(ws)
        return
    if kind:
        p["kind"] = kind
    if when is not None:
        p["slot_kinds"] = _kinds(ws, when)
    if runs:
        p["teacher"] = "section" if runs == "professor" else "ta"
    if shared is not None:
        _share(c, p, int(shared))
    if rename and rename != part:
        if rename in names:
            raise ToolError(f"{c['id']} already has a part {rename}")
        p["name"] = rename
        for x in c["sections"]:
            if x.get("parts"):
                x["parts"] = [rename if n == part else n for n in x["parts"]]
            if x.get("teachers") and part in x["teachers"]:
                x["teachers"][rename] = x["teachers"].pop(part)
    _put_courses(ws)


@tool("edit", "Rename a course code (its sections follow). Rules that name the old code are flagged in Rules.",
      course_id="current code", new_id="new code, e.g. EECE 331")
def rename_course(ws: dict, course_id: str, new_id: str) -> None:
    c = _course(ws, course_id)
    new = P.norm_code(new_id)
    if not new:
        raise ToolError("give the new code")
    if any(x is not c and (x["id"] == new or new in (x.get("also") or [])) for x in ws["courses"]):
        raise ToolError(f"{new} is already in the offering")
    old = c["id"]

    def move(sid: str) -> str:
        return new + sid[len(old):] if sid.startswith(old + "-") else sid
    for x in c["sections"]:
        x["id"] = move(x["id"])
    for p in c.get("components", []):
        if p.get("groups"):
            p["groups"] = [[move(i) for i in g] for g in p["groups"]]
    c["id"] = new
    _put_courses(ws)


@tool("edit", "Section by section: which parts the named sections attend (null = all parts) and who runs a TA part "
      "for them (a professor, or null = a TA).",
      course_id="course code", sections="list of section ids", parts="?list of part names | null",
      ta="?object part -> professor or null")
def edit_sections(ws: dict, course_id: str, sections: list[str], parts: list[str] | None | str = "keep",
                  ta: dict | None = None) -> None:
    c = _course(ws, course_id)
    have = {x["id"]: x for x in c["sections"]}
    missing = [x for x in sections if x not in have]
    if missing:
        raise ToolError(f"no section {', '.join(missing)} in {c['id']}")
    names = [x.get("name") or x["kind"] for x in c.get("components", [])]
    if parts != "keep" and parts is not None:
        bad = [n for n in parts if n not in names]
        if bad or not parts:
            raise ToolError(f"{c['id']} has no part {', '.join(bad)}" if bad else "a section needs at least one part")
    for part, who in (ta or {}).items():
        p = _part(c, part)
        if p.get("teacher", "section") != "ta":
            raise ToolError(f"{c['id']} {part} is run by the section's professor, not a TA (edit_part runs=ta first)")
        if who:
            _prof(ws, who)
    for sid in sections:
        x = have[sid]
        if parts != "keep":
            if parts is None or set(parts) == set(names):
                x.pop("parts", None)
            else:
                x["parts"] = list(parts)
        for part, who in (ta or {}).items():
            t = x.setdefault("teachers", {})
            if who:
                t[part] = _prof(ws, who)
            else:
                t.pop(part, None)
            if not t:
                x.pop("teachers")
    _put_courses(ws)


# ================================================================== time slots and term


@tool("read", "The slot grid: every slot kind with its day patterns, length in minutes and start times.")
def slot_grid(ws: dict) -> dict:
    return ws["slot_kinds"]


@tool("edit", "Add or change one slot kind of the grid (the \"Edit time slots\" screen).",
      name="slot kind name, e.g. lab_165", days="list of day patterns, e.g. [\"MWF\"] or [\"M\",\"T\",\"W\",\"R\",\"F\"]",
      minutes="length in minutes", starts="list of start times HH:MM")
def set_slot_kind(ws: dict, name: str, days: list[str], minutes: int, starts: list[str]) -> None:
    if not str(name).strip():
        raise ToolError("give the slot kind a name")
    kinds = {**ws["slot_kinds"], name.strip(): {"day_patterns": list(days), "minutes": int(minutes), "starts": sorted(starts)}}
    errs = check_term({"slot_kinds": kinds, "courses": [], "instructors": []})
    if errs:
        raise ToolError("; ".join(errs))
    ws["slot_kinds"] = kinds
    _put_courses(ws)


@tool("edit", "Remove a slot kind no part uses.", name="slot kind name")
def remove_slot_kind(ws: dict, name: str) -> None:
    if name not in ws["slot_kinds"]:
        raise ToolError(f"no slot kind {name}")
    users = [f"{c['id']} {p.get('name') or p['kind']}" for c in ws["courses"] for p in c.get("components", [])
             if name in p.get("slot_kinds", [])]
    if users:
        raise ToolError(f"{name} is used by {', '.join(users[:5])}{' ...' if len(users) > 5 else ''}")
    ws["slot_kinds"] = {k: v for k, v in ws["slot_kinds"].items() if k != name}
    _put_courses(ws)


@tool("edit", "Rename the term (the title at the top).", name="e.g. Spring 2026-27")
def set_term_name(ws: dict, name: str) -> None:
    if not str(name).strip():
        raise ToolError("the term needs a name")
    ws["term_name"] = name.strip()
    _put_courses(ws)


# ================================================================== edit: planning lists


@tool("edit", "Planning lists, each the FULL new list: programs (e.g. [\"CCE\",\"CSE\",\"ECE\"]), years (e.g. "
      "[\"E1\",\"E2\",\"E3\",\"E4\"]; a cohort is program + year), outside (courses taught by other departments). "
      "Removing a program or year drops its projections and core plan.",
      programs="?list", years="?list", outside="?list of course codes")
def set_planning_lists(ws: dict, programs: list[str] | None = None, years: list[str] | None = None,
                       outside: list[str] | None = None) -> None:
    if programs is None and years is None and outside is None:
        raise ToolError("give programs, years or outside")
    plan = copy.deepcopy(ws.get("planning") or P.empty_plan())
    if programs is not None:
        plan["programs"] = [x.strip() for x in programs if str(x).strip()]
    if years is not None:
        plan["cohorts"] = [x.strip() for x in years if str(x).strip()]
    if outside is not None:
        plan["outside"] = list(outside)
    plan["projections"] = {y: {p: n for p, n in v.items() if p in plan["programs"]}
                           for y, v in plan["projections"].items() if y in plan["cohorts"]}
    plan["core_plan"] = {k: v for k, v in plan["core_plan"].items()
                         if len(k.split()) == 2 and k.split()[0] in plan["programs"] and k.split()[1] in plan["cohorts"]}
    _put_plan(ws, plan)


# ================================================================== edit: professors, notes, settings


@tool("edit", "Remove a professor from the department list (only when no section is fixed to them).", name="professor")
def remove_professor(ws: dict, name: str) -> None:
    name = _prof(ws, name)
    R.delete_professor(name, _req(ws))
    for c in ws["courses"]:
        if name in (c.get("pool") or []):
            c["pool"] = [x for x in c["pool"] if x != name]
        (c.get("caps") or {}).pop(name, None)


@tool("edit", "The general notes text on the Rules tab (what Read notes reads). mode \"append\" adds a line, "
      "\"replace\" sets the whole text.", text="text", mode="?append | replace (default append)")
def set_notes(ws: dict, text: str, mode: str = "append") -> None:
    if mode not in ("append", "replace"):
        raise ToolError("mode must be append or replace")
    now = ws.get("notes") or ""
    R.put_notes(m.NotesIn(notes=text if mode == "replace" or not now.strip() else now.rstrip() + "\n" + text), _req(ws))


@tool("edit", "Which preferences are relaxed (tried, but may be broken) after a preferences clash: the FULL list of "
      "rule ids ([] = none).", rule_ids="list of rule ids")
def set_relaxed(ws: dict, rule_ids: list[str]) -> None:
    for rid in rule_ids:
        _rule(ws, rid)
    R.put_relaxed(m.RelaxedIn(relaxed=list(rule_ids)), _req(ws))


@tool("edit", "How the solver ranks goals: \"students\" (students first) or \"students_profs\" (students, then "
      "professors' wishes).", mode="students | students_profs")
def set_solve_mode(ws: dict, mode: str) -> None:
    if mode not in ("students", "students_profs"):
        raise ToolError("mode must be students or students_profs")
    R.put_settings(m.Settings.model_validate({**ws["settings"], "solve_mode": mode}), _req(ws))


# ================================================================== run


@tool("run", "Solve with the approved rules. The result is a DRAFT; a person decides on the Timetable tab whether to use it.")
def solve(ws: dict) -> None:
    """Runs in api/assistant.py (it needs the real store and takes up to the time limit)."""


# ================================================================== running edits


def call(ws: dict, name: str, args: dict) -> Any:
    t = TOOLS.get(name)
    if not t:
        raise ToolError(f"unknown tool {name}")
    try:
        return t.fn(ws, **(args or {}))
    except HTTPException as e:
        d = e.detail
        raise ToolError("; ".join(d["errors"]) if isinstance(d, dict) and "errors" in d else str(d)) from None
    except TypeError as e:
        raise ToolError(f"wrong arguments for {name}: {e}") from None
    except (ValueError, KeyError) as e:
        raise ToolError(f"{type(e).__name__}: {e}") from None


HEAVY = ("result", "draft_result", "explanation_cache")


def _light(ws: dict) -> tuple[dict, dict]:
    """A deep copy without the timetables (edits never need them; views stay cheap)."""
    held = {k: ws[k] for k in HEAVY if k in ws}
    out = copy.deepcopy({k: v for k, v in ws.items() if k not in HEAVY})
    return out, held


def run_changes(ws: dict, changes: list[dict], stop: bool) -> tuple[dict, list[dict]]:
    """Run edits in order on a copy. Each gets ok/error and the before/after it caused.
    stop=True (Apply): the first failure ends the run."""
    work, held = _light(ws)
    out = []
    for ch in changes:
        snap = copy.deepcopy(work)
        try:
            call(work, ch["tool"], ch.get("args") or {})
            out.append({"ok": True, "error": None, "diff": diff(snap, work), "changed": work != snap})
        except ToolError as e:
            work = snap
            out.append({"ok": False, "error": str(e), "diff": []})
            if stop:
                break
    work.update(held)
    return work, out


def dependencies(ws: dict, changes: list[dict], results: list[dict]) -> list[list[int]]:
    """deps[j] = earlier changes j needs: without change i, change j fails (e.g. sections that don't exist yet)."""
    deps: list[list[int]] = [[] for _ in changes]
    for j in range(len(changes)):
        if not results[j]["ok"]:
            continue
        for i in range(j):
            if results[i]["ok"] and results[i]["diff"]:
                _, r = run_changes(ws, [c for k, c in enumerate(changes[:j + 1]) if k != i], stop=False)
                if not r[-1]["ok"]:
                    deps[j].append(i)
    return deps


# ================================================================== before / after


def _flat(obj, path: str = "") -> dict[str, Any]:
    if isinstance(obj, dict) and obj:
        out = {}
        for k, v in obj.items():
            out.update(_flat(v, f"{path}.{k}" if path else str(k)))
        return out
    return {path: obj}


def _short(v) -> str:
    if v is None:
        return "—"
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= 160 else s[:157] + "..."


def diff(a: dict, b: dict) -> list[dict]:
    """What changed, as {what, before, after} lines a person can read."""
    out: list[dict] = []

    def add(what, x, y):
        if x != y:
            out.append({"what": what, "before": _short(x), "after": _short(y)})

    ca, cb = {c["id"]: c for c in a["courses"]}, {c["id"]: c for c in b["courses"]}
    for cid in sorted(set(ca) | set(cb)):
        x, y = ca.get(cid), cb.get(cid)
        if x is None or y is None:
            add(f"course {cid}", "offered" if x else None, "offered" if y else None)
            continue
        add(f"{cid} sections", len(x["sections"]), len(y["sections"]))
        for k in sorted((set(x) | set(y)) - {"sections", "components"}):
            # a field that is missing and the same field empty ([] / {}) mean the same: not a change to show
            add(f"{cid} {k}", x.get(k) if x.get(k) not in ([], {}) else None,
                y.get(k) if y.get(k) not in ([], {}) else None)
        px = {p.get("name") or p["kind"]: p for p in x.get("components", [])}
        py = {p.get("name") or p["kind"]: p for p in y.get("components", [])}
        for n in sorted(set(px) | set(py)):
            p, q = px.get(n) or {}, py.get(n) or {}
            add(f"{cid} {n} start times", p.get("starts") or "full grid", q.get("starts") or "full grid")
            add(f"{cid} {n} meetings", len(p.get("groups") or []) or len(x["sections"]),
                len(q.get("groups") or []) or len(y["sections"]))
            add(f"{cid} {n} times", p.get("slot_kinds"), q.get("slot_kinds"))
            add(f"{cid} {n} part", p.get("kind"), q.get("kind"))
            add(f"{cid} {n} run by", {"section": "professor", "ta": "TA"}.get(p.get("teacher", "section")) if p else None,
                {"section": "professor", "ta": "TA"}.get(q.get("teacher", "section")) if q else None)
        tx = {s["id"]: s.get("instructor") for s in x["sections"]}
        ty = {s["id"]: s.get("instructor") for s in y["sections"]}
        for sid in sorted(set(tx) & set(ty)):
            add(f"{sid} fixed teacher", tx[sid], ty[sid])
        sx, sy = {s["id"]: s for s in x["sections"]}, {s["id"]: s for s in y["sections"]}
        for sid in sorted(set(sx) & set(sy)):
            add(f"{sid} parts", sx[sid].get("parts") or "all", sy[sid].get("parts") or "all")
            add(f"{sid} TA part teachers", sx[sid].get("teachers"), sy[sid].get("teachers"))
    ra, rb = {r["id"]: r for r in a["rules"]}, {r["id"]: r for r in b["rules"]}
    for rid in sorted(set(ra) | set(rb)):
        x, y = ra.get(rid), rb.get(rid)
        tx = f"{describe(core_rule(x))} [{x['status']}]" if x else None
        ty = f"{describe(core_rule(y))} [{y['status']}]" if y else None
        add(f"rule {rid}", tx, ty)
    fa, fb = _flat(a.get("planning") or {}), _flat(b.get("planning") or {})
    for k in sorted(set(fa) | set(fb)):
        add(f"plan {k}", fa.get(k), fb.get(k))
    ka, kb = a.get("cards") or {}, b.get("cards") or {}
    for n in sorted(set(ka) | set(kb)):
        x, y = (ka.get(n) or {}).get("fields") or {}, (kb.get(n) or {}).get("fields") or {}
        for k in sorted(set(x) | set(y)):
            add(f"{n} card {k}", x.get(k), y.get(k))
        for k in ("notes", "rank", "employment", "target_load"):
            add(f"{n} card {k}", (ka.get(n) or {}).get(k) or None, (kb.get(n) or {}).get(k) or None)
    add("professors", sorted(set(a["instructors"]) - set(b["instructors"])) or None,
        sorted(set(b["instructors"]) - set(a["instructors"])) or None) if set(a["instructors"]) != set(b["instructors"]) else None
    add("relaxed preferences", a.get("relaxed"), b.get("relaxed"))
    add("term name", a.get("term_name"), b.get("term_name"))
    na, nb = a.get("notes") or "", b.get("notes") or ""
    if na and nb != na and nb.startswith(na):  # appended: show only the new text (long notes would be cut)
        add("general notes, added", None, nb[len(na):].strip())
    else:
        add("general notes", na or None, nb or None)
    for k in sorted(set(a.get("slot_kinds") or {}) | set(b.get("slot_kinds") or {})):
        add(f"slot kind {k}", (a.get("slot_kinds") or {}).get(k), (b.get("slot_kinds") or {}).get(k))
    add("solve mode", a["settings"].get("solve_mode"), b["settings"].get("solve_mode"))
    add("solver time limit", a["settings"].get("time_limit"), b["settings"].get("time_limit"))
    return out


def catalog() -> list[dict]:
    """The tool list as shown to people (and, compactly, to the LLM)."""
    return [{"name": t.name, "kind": t.kind, "doc": t.doc, "params": t.params} for t in TOOLS.values()]

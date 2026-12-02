"""Core-course planning: projections + core plan + other-department demand -> students per course,
sections needed per part, and cohort take-together rules. Plain code, no LLM.

planning = {
  "programs": ["CSE", "CCE", "ECE"], "cohorts": ["E1", ...],
  "projections": {"E1": {"CSE": 68, ...}, ...},          # students per cohort
  "core_plan": {"CCE E2": ["EECE 311", ...], ...},        # courses each cohort takes this term
  "other_demand": {"EECE 210": {"INDE": 120, ...}},       # students from other departments
  "outside": ["FEAA 200"],                                # in the plan, not scheduled by us (ignored)
}
course["seats"] = {"section": 18, "lecture": 36, "lab": 36}   # max seats per section / per meeting of a part
course["plan_override"] = {"section": 17, "lab": 9}           # department's own counts (optional)
"""

from __future__ import annotations

import math
from itertools import product

from core.table_reader import course_code


def empty_plan() -> dict:
    return {"programs": ["CSE", "CCE", "ECE"], "cohorts": ["E1", "E2", "E3", "E4"], "projections": {},
            "core_plan": {}, "other_demand": {}, "outside": []}


def norm_code(v: str) -> str:
    return course_code(v) or v.strip().upper()


def students(plan: dict, cid: str, also: list[str] = ()) -> tuple[int, list[str]]:
    """Students taking a course: every cohort with it in the core plan + other departments."""
    codes = {cid, *also}
    total, why = 0, []
    for cohort, courses in (plan.get("core_plan") or {}).items():
        if codes & {norm_code(c) for c in courses}:
            prog, _, year = cohort.partition(" ")
            n = int(((plan.get("projections") or {}).get(year) or {}).get(prog) or 0)
            total += n
            why.append(f"{cohort} {n}")
    for code in codes:
        for dept, n in ((plan.get("other_demand") or {}).get(code) or {}).items():
            total += int(n or 0)
            why.append(f"{dept} {int(n or 0)}")
    return total, why


def part_names(course: dict) -> list[str]:
    return [p.get("name") or p["kind"] for p in course.get("components", [])]


def needed(course: dict, n_students: int) -> dict:
    """{"section": N, part: meetings, ...} or {"missing": [...]} when seats are not set.
    A section holds `seats.section` students (default: the smallest part's seats); a part with more
    seats than a section is shared by several sections."""
    seats = course.get("seats") or {}
    parts = part_names(course)
    missing = [p for p in parts if not seats.get(p)]
    if missing or not parts:
        return {"missing": missing or ["seats"]}
    sec_seats = seats.get("section") or min(seats[p] for p in parts)
    out = {p: max(1, math.ceil(n_students / seats[p])) for p in parts}
    out["section"] = max(max(1, math.ceil(n_students / sec_seats)), *out.values())
    return out


def counts(course: dict, n_students: int) -> dict:
    """Needed counts with the department's overrides on top."""
    need = needed(course, n_students)
    if "missing" in need:
        return need
    out = {**need, **{k: int(v) for k, v in (course.get("plan_override") or {}).items() if v}}
    out["section"] = max(out.values())
    return out


def current(course: dict) -> dict:
    """The offering's present counts in the same shape."""
    out = {"section": len(course["sections"])}
    for p in course.get("components", []):
        name = p.get("name") or p["kind"]
        attending = [s["id"] for s in course["sections"] if name in (s.get("parts") or [name])]
        groups = p.get("groups") or []
        grouped = {x for g in groups for x in g}
        out[name] = len(groups) + sum(1 for s in attending if s not in grouped)
    return out


def rebuild(course: dict, want: dict) -> dict:
    """The course with `want["section"]` sections; a part with fewer meetings is shared by
    consecutive sections (sizes differ by at most one). Format, pool and seats are kept."""
    n = want["section"]
    ids = [f"{course['id']}-{k}" for k in range(1, n + 1)]
    comps = []
    for p in course.get("components", []):
        p = {k: v for k, v in p.items() if k != "groups"}
        g = min(want.get(p.get("name") or p["kind"], n), n)
        if g < n:
            size, extra = divmod(n, g)
            groups, i = [], 0
            for k in range(g):
                step = size + (1 if k < extra else 0)
                groups.append(ids[i:i + step])
                i += step
            p["groups"] = groups
        comps.append(p)
    return {**course, "components": comps, "sections": [{"id": x} for x in ids]}


def cohort_rules(plan: dict, offered: set[str]) -> tuple[list[dict], list[str]]:
    """One hard every_section no_clash_group per distinct set of scheduled courses (cohorts sharing a set
    are named together). Courses outside our schedule are left out; sets with < 2 courses need no rule."""
    outside = {norm_code(c) for c in plan.get("outside", [])}
    sets: dict[tuple, list[str]] = {}
    notes = []
    for cohort, courses in (plan.get("core_plan") or {}).items():
        codes = [norm_code(c) for c in courses]
        left = [c for c in codes if c in outside]
        missing = [c for c in codes if c not in outside and c not in offered]
        keep = tuple(sorted(dict.fromkeys(c for c in codes if c in offered)))
        if left:
            notes.append(f"{cohort}: {', '.join(left)} is outside our schedule, ignored")
        if missing:
            notes.append(f"{cohort}: {', '.join(missing)} is not in the offering, left out")
        if len(keep) < 2:
            notes.append(f"{cohort}: only {', '.join(keep) or 'no course'} scheduled, nothing to keep apart")
            continue
        sets.setdefault(keep, []).append(cohort)
    rules = [{"type": "no_clash_group", "hard": True,
              "params": {"cohort_id": ", ".join(who), "course_ids": list(keep), "mode": "every_section"},
              "source": f"core plan: {', '.join(who)}"} for keep, who in sets.items()]
    return rules, notes


# ------------------------------------------------------------------ independent per-cohort check


def _clash(a: list[dict], b: list[dict]) -> bool:
    return any(set(x["days"]) & set(y["days"]) and x["start"] < y["end"] and y["start"] < x["end"]
               for x in a for y in b)


def cohort_report(timetable: list[dict], plan: dict, offered: set[str]) -> list[dict]:
    """From the solved timetable only: for each cohort, how many sections of each course, how many
    clash-free full combinations exist, and which sections (if any) are in none."""
    by_sec: dict[str, list[dict]] = {}
    course_of: dict[str, str] = {}
    for row in timetable:
        for sid in row.get("sections") or [row["section"]]:
            by_sec.setdefault(sid, []).append(row)
            course_of[sid] = row["course"]
    out = []
    outside = {norm_code(c) for c in plan.get("outside", [])}
    for cohort, courses in (plan.get("core_plan") or {}).items():
        codes = [c for c in dict.fromkeys(norm_code(x) for x in courses) if c in offered and c not in outside]
        secs = {c: sorted(s for s, k in course_of.items() if k == c) for c in codes}
        combos, covered = 0, set()
        for pick in product(*secs.values()):
            if all(not _clash(by_sec[a], by_sec[b]) for i, a in enumerate(pick) for b in pick[i + 1:]):
                combos += 1
                covered |= set(pick)
        every = [s for ss in secs.values() for s in ss]
        out.append({"cohort": cohort, "courses": codes, "sections": {c: len(v) for c, v in secs.items()},
                    "combinations": combos, "ok": combos > 0,
                    "sections_without_combination": [s for s in every if s not in covered]})
    return out

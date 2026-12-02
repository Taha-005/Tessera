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


def split_students(plan: dict, course: dict) -> tuple[int, int]:
    """(our cohorts' students, other departments' students) for a course."""
    codes = {course["id"], *course.get("also", [])}
    ours = sum(cohort_students(plan, k) for k, cs in (plan.get("core_plan") or {}).items()
               if codes & {norm_code(c) for c in cs})
    other = sum(int(n or 0) for code in codes for n in ((plan.get("other_demand") or {}).get(code) or {}).values())
    return ours, other


def suggested_rate(plan: dict, course: dict) -> float | None:
    """ESTIMATE: (last year's enrollment - other departments) / this year's cohort students, at most 1.
    None ("no rate") when we have no cohort students or nothing is left after other departments."""
    ours, other = split_students(plan, course)
    enrolled = course.get("last_enrolled")
    if enrolled is None or ours <= 0 or enrolled - other <= 0:
        return None
    return round(min(1.0, (enrolled - other) / ours), 2)


def rate_used(plan: dict, course: dict) -> float | None:
    """The department's choice: not set = not applied; "suggested" = the estimate; a number = their own."""
    r = course.get("take_rate")
    if r == "suggested":
        return suggested_rate(plan, course)
    return float(r) if isinstance(r, (int, float)) else None


def effective_students(plan: dict, course: dict) -> int:
    """Students used for section counts: cohorts x take rate (if chosen) + other departments as given."""
    ours, other = split_students(plan, course)
    r = rate_used(plan, course)
    return (math.ceil(ours * r) if r is not None else ours) + other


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
    fewer = [q for q in borderline(course, n_students) if q["answer"] == "fewer"]
    for q in fewer:  # the department chose overflow for this part: one meeting fewer
        out[q["part"]] = q["fewer"]
    if fewer and lecture_only(course):  # a lecture-only course's sections overflow with its lecture
        sec_seats = max_seats(course).get("section", sec_seats)
    out["section"] = max(max(1, math.ceil(n_students / sec_seats)), *out.values())
    return out


OVERFLOW = 0.10  # lectures may take 10% more than normal seats; labs and recitations none


def lecture_only(course: dict) -> bool:
    comps = course.get("components", [])
    return bool(comps) and all(p["kind"] == "lecture" for p in comps)


def max_seats(course: dict) -> dict:
    """Max seats per part (and per section): the course's own numbers, else lectures normal + 10% (rounded),
    labs and recitations = normal. A section overflows only in a lecture-only course."""
    seats = course.get("seats") or {}
    kind = {(p.get("name") or p["kind"]): p["kind"] for p in course.get("components", [])}
    out = {}
    for k, v in seats.items():
        if not v:
            continue
        lect = lecture_only(course) if k == "section" else kind.get(k) == "lecture"
        out[k] = round(v * (1 + OVERFLOW)) if lect else v
    out.update({k: int(v) for k, v in (course.get("max_seats") or {}).items() if v})
    return out


def borderline(course: dict, n_students: int) -> list[dict]:
    """Lecture parts where the students ALSO fit in one meeting fewer using max seats: a question for the
    department, not a decision. Default until answered: the higher count. Labs are never asked."""
    seats, mx = course.get("seats") or {}, max_seats(course)
    out = []
    for p in course.get("components", []):
        name = p.get("name") or p["kind"]
        if p["kind"] != "lecture" or not seats.get(name) or n_students <= 0:
            continue
        more = math.ceil(n_students / seats[name])
        if more > 1 and n_students <= (more - 1) * mx.get(name, seats[name]):
            out.append({"part": name, "students": n_students, "more": more, "fewer": more - 1,
                        "seats": seats[name], "max": mx[name], "empty_if_more": more * seats[name] - n_students,
                        "per_meeting_if_fewer": math.ceil(n_students / (more - 1)),
                        "answer": (course.get("borderline") or {}).get(name)})
    return out


def overflow(course: dict, n_students: int, have: dict) -> list[str]:
    """Parts whose count only holds the students by using overflow seats (or not even then)."""
    seats, mx = course.get("seats") or {}, max_seats(course)
    out = []
    for k, n in have.items():
        if not seats.get(k) or not n or n_students <= n * seats[k]:
            continue
        per = math.ceil(n_students / n)
        out.append(f"{k}: {n} x {seats[k]} seats < {n_students} students, ~{per} each"
                   + (f" (max {mx.get(k)})" if n_students <= n * mx.get(k, 0) else f" - MORE THAN MAX {mx.get(k)}"))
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
    cohorts = [{"id": who, "students": cohort_students(plan, who), "course_ids": list(keep)}
               for keep, names in sets.items() for who in names]
    if cohorts:
        rules.append({"type": "cohort_overlap", "hard": False, "weight": 1, "params": {"cohorts": cohorts},
                      "source": "core plan: fewest overlaps between courses each cohort needs"})
    return rules, notes


def cohort_students(plan: dict, cohort: str) -> int:
    prog, _, year = cohort.partition(" ")
    return int(((plan.get("projections") or {}).get(year) or {}).get(prog) or 0)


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
        n = cohort_students(plan, cohort)
        pairs = [(a, b, n / (len(secs[x]) * len(secs[y]))) for i, x in enumerate(codes) for y in codes[i + 1:]
                 for a in secs[x] for b in secs[y] if _clash(by_sec[a], by_sec[b])]
        out.append({"cohort": cohort, "courses": codes, "sections": {c: len(v) for c, v in secs.items()},
                    "combinations": combos, "ok": combos > 0,
                    "sections_without_combination": [s for s in every if s not in covered],
                    "overlaps": len(pairs), "overlap_cost": round(sum(w for _, _, w in pairs), 1),
                    "overlap_pairs": sorted(([a, b, round(w, 2)] for a, b, w in pairs), key=lambda p: -p[2])})
    return out


def cohort_schedules(timetable: list[dict], plan: dict, offered: set[str], cohort: str, top: int = 20,
                     contains: str | None = None) -> dict:
    """One cohort's week, from the timetable only: its courses, how many clash-free combinations exist,
    the `top` most compact ones (fewest days on campus, then the shortest total daily span), and the
    overlaps that remain (from cohort_report)."""
    rep = next((r for r in cohort_report(timetable, plan, offered) if r["cohort"] == cohort), None)
    if rep is None:
        return {"cohort": cohort, "courses": [], "combinations": 0, "schedules": [], "overlaps": []}
    by_sec: dict[str, list[dict]] = {}
    for row in timetable:
        for sid in row.get("sections") or [row["section"]]:
            by_sec.setdefault(sid, []).append(row)
    secs = [sorted((s for s, rows in by_sec.items() if rows[0]["course"] == c), key=_num) for c in rep["courses"]]
    found = []
    for pick in product(*secs):
        if any(_clash(by_sec[a], by_sec[b]) for i, a in enumerate(pick) for b in pick[i + 1:]):
            continue
        days: dict[str, list[int]] = {}
        for sid in pick:
            for r in by_sec[sid]:
                for d in r["days"]:
                    days.setdefault(d, []).extend([r["start"], r["end"]])
        span = sum(max(v) - min(v) for v in days.values())
        found.append((len(days), span, list(pick)))
    found.sort()
    if contains:  # only combinations with this section (e.g. a student already in 311-3)
        found = [x for x in found if contains in x[2]]
    return {"cohort": cohort, "courses": rep["courses"], "students": cohort_students(plan, cohort),
            "combinations": rep["combinations"], "contains": contains,
            "sections": [s for ss in secs for s in ss],
            "schedules": [{"sections": p, "days": d, "minutes_on_campus": m} for d, m, p in found[:top]],
            "overlaps": [{"a": a, "b": b, "students": w} for a, b, w in rep["overlap_pairs"]],
            "overlap_cost": rep["overlap_cost"]}


def _num(sid: str) -> tuple:
    head, _, tail = sid.rpartition("-")
    return (head, int(tail) if tail.isdigit() else 0)

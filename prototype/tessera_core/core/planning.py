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


TAKE_RATES = False  # department decision (2026-12-03): take rates off for now; the code stays for later


def effective_students(plan: dict, course: dict) -> int:
    """Students used for section counts: cohorts x take rate (if chosen and TAKE_RATES) + other departments."""
    ours, other = split_students(plan, course)
    r = rate_used(plan, course) if TAKE_RATES else None
    return (math.ceil(ours * r) if r is not None else ours) + other


E_SEATS = 40  # an e-classroom lab takes 40 students (a normal lab 18)
E_ROOMS = 3   # e-classrooms in the engineering building: at most 3 e-classroom labs at the same time


def lab_part(course: dict) -> str | None:
    return next(((p.get("name") or p["kind"]) for p in course.get("components", []) if p["kind"] == "lab"), None)


def e_count(course: dict) -> int:
    """How many of the course's lab meetings are e-classrooms (0 when "Add e-classroom" is not ticked)."""
    return int(course.get("e_classrooms") or 0) if lab_part(course) else 0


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
    cap = {p: max_seats(course).get(p, seats[p]) for p in parts}  # counts use the max room capacity
    sec_seats = min(cap[p] for p in parts)  # a section is as big as its smallest part (no separate box)
    out = {p: max(1, math.ceil(n_students / cap[p])) for p in parts}
    lost = seats_lost(course)
    if lost:  # someone's sections are smaller (their max students): the main part needs more meetings
        out[parts[0]] = max(1, math.ceil((n_students + lost) / cap[parts[0]]))
    k, lab = e_count(course), lab_part(course)
    if k:  # e-classrooms: labs so that normal x seats + k x 40 >= students; a lecture holds what its labs hold
        out[lab] = k + max(0, math.ceil((n_students - k * E_SEATS) / cap[lab]))
        for p in parts:
            if p != lab and seats[p] > seats[lab]:  # a shared part follows the labs (e.g. 2 labs per lecture)
                out[p] = max(1, math.ceil(out[lab] / max(1, round(seats[p] / seats[lab]))))
        out["section"] = max(out.values())  # one section per lab meeting
    else:
        out["section"] = max(max(1, math.ceil(n_students / sec_seats)), *out.values())
    n = out["section"]
    small = min(seats[p] for p in parts)  # normal seats say which parts are shared (bigger than a section)
    for p in parts:
        if seats[p] <= small and not k:  # one per section (e.g. 210's lecture and recitation)
            out[p] = n
    for p in parts:  # never a shared lecture with one section alone: the last group takes it (as done in
        g = out[p]   # past terms, e.g. 11 sections -> 2,2,2,2,3); 17 sections, 9 lectures -> 8 lectures
        if seats[p] > small and 1 < g < n < 2 * g and not (lost and p == parts[0]):  # capped: smaller groups
            out[p] = n // 2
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
        if not v or k == "section":
            continue
        out[k] = round(v * (1 + OVERFLOW)) if kind.get(k) == "lecture" else v
    out.update({k: int(v) for k, v in (course.get("max_seats") or {}).items() if v and k != "section"})
    return out


def borderline(course: dict, n_students: int) -> list[dict]:
    """Lecture parts where the students ALSO fit in one meeting fewer using max seats: a question for the
    department, not a decision. Default until answered: the higher count. Labs are never asked."""
    seats, mx = course.get("seats") or {}, max_seats(course)
    out = []
    if e_count(course):  # with e-classrooms the lectures follow the labs: no overflow question
        return out
    for p in course.get("components", []):
        name = p.get("name") or p["kind"]
        if p["kind"] != "lecture" or not seats.get(name) or n_students <= 0:
            continue
        more = math.ceil(n_students / mx.get(name, seats[name]))  # counts already use max: rarely asked
        if more > 1 and n_students <= (more - 1) * mx.get(name, seats[name]):
            out.append({"part": name, "students": n_students, "more": more, "fewer": more - 1,
                        "seats": seats[name], "max": mx[name], "empty_if_more": more * seats[name] - n_students,
                        "per_meeting_if_fewer": math.ceil(n_students / (more - 1)),
                        "answer": (course.get("borderline") or {}).get(name)})
    return out


def overflow(course: dict, n_students: int, have: dict) -> list[str]:
    """Parts whose count only holds the students by using overflow seats (or not even then)."""
    seats, mx = course.get("seats") or {}, max_seats(course)
    e, lab = e_count(course), lab_part(course)
    out = []
    for k, n in have.items():
        if k == "section" or not seats.get(k) or not n:
            continue
        if e and k != lab:  # a lecture holds what its labs hold
            continue
        cap = (n - e) * seats[k] + e * E_SEATS if e and k == lab else n * seats[k]
        if n_students <= cap:
            continue
        if e and k == lab:
            out.append(f"{k}: {n - e} x {seats[k]} + {e} e-classroom x {E_SEATS} = {cap} seats < {n_students} students")
            continue
        per = math.ceil(n_students / n)
        out.append(f"{k}: {n} x {seats[k]} seats < {n_students} students, ~{per} each"
                   + (f" (max {mx.get(k)})" if n_students <= n * mx.get(k, 0) else f" - MORE THAN MAX {mx.get(k)}"))
    return out


def student_caps(course: dict, cards: dict) -> dict[str, dict[str, int]]:
    """People in the pool with a "max students" for this course below its section size:
    {name: {"students": m, "sections": k}}; k = their max sections for it, else their soft cap (the seat math
    assumes they teach that many, all capped)."""
    main = next(iter(part_names(course)), "")
    size = max_seats(course).get(main, (course.get("seats") or {}).get(main, 0))  # sections fill to max capacity
    caps, out = teach_caps(course), {}
    for name in course.get("pool") or []:
        f = (cards.get(name) or {}).get("fields") or {}
        cnt = (f.get("counts") or {}).get(course["id"]) or {}
        m = cnt.get("max_students") or f.get("max_students")  # the course's own number, else the card default
        if m and size and int(m) < size:
            out[name] = {"students": int(m), "sections": int(cnt.get("exact") or cnt.get("max") or caps.get(name, 1))}
    return out


def seats_lost(course: dict) -> int:
    main = next(iter(part_names(course)), "")
    size = max_seats(course).get(main, (course.get("seats") or {}).get(main, 0))  # sections fill to max capacity
    return sum(v["sections"] * (size - v["students"]) for v in (course.get("student_caps") or {}).values())


def counts(course: dict, n_students: int) -> dict:
    """Needed counts with the department's overrides on top.
    A course with one part (EECE 321L, 410L, 430L: labs only) has one meeting per section: its part count IS
    its section count, so an override of either sets both (the part wins if both are given)."""
    need = needed(course, n_students)
    if "missing" in need:
        return need
    over = {k: int(v) for k, v in (course.get("plan_override") or {}).items() if v}
    parts = part_names(course)
    if len(parts) == 1:
        n = over.get(parts[0]) or over.get("section")
        return {"section": n, parts[0]: n} if n else need
    out = {**need, **over}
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
                step = size + (1 if k >= g - extra else 0)  # the last groups take the extra sections
                groups.append(ids[i:i + step])
                i += step
            p["groups"] = groups
        comps.append(p)
    return {**course, "components": comps, "sections": [{"id": x} for x in ids]}


def default_slot_kinds(kind: str, slot_kinds: dict) -> list[str]:
    """Slot kinds for a new lab / recitation: single-day patterns; labs the longest, recitations ~1h45."""
    single = {k: v for k, v in slot_kinds.items() if all(len(d) == 1 for d in v["day_patterns"])}
    if not single:
        return []
    if kind == "lab":
        top = max(v["minutes"] for v in single.values())
        return sorted(k for k, v in single.items() if v["minutes"] == top)
    mid = [k for k, v in single.items() if 90 <= v["minutes"] < 150]
    return sorted(mid) or [min(single, key=lambda k: single[k]["minutes"])]


def set_part(course: dict, kind: str, on: bool, slot_kinds: dict) -> dict:
    """Add (one per section, TA-taught, seats to enter) or remove a lab / recitation part."""
    if kind not in ("lab", "recitation"):
        raise ValueError("only a lab or a recitation can be added or removed")
    comps = [dict(p) for p in course.get("components", [])]
    have = [p for p in comps if p["kind"] == kind]
    if on and not have:
        comps.append({"kind": kind, "name": kind, "slot_kinds": default_slot_kinds(kind, slot_kinds), "teacher": "ta"})
    elif not on and have:
        if len(comps) == len(have):
            raise ValueError(f"{course['id']} has no other part: it cannot lose its {kind}")
        names = {p.get("name") or p["kind"] for p in have}
        comps = [p for p in comps if p["kind"] != kind]
        course = {**course, **{f: {k: v for k, v in (course.get(f) or {}).items() if k not in names}
                               for f in ("seats", "max_seats", "plan_override", "borderline")}}
        course["sections"] = [{**x, "parts": [n for n in x["parts"] if n not in names]} if x.get("parts") else x
                              for x in course["sections"]]
        if kind == "lab":
            course.pop("e_classrooms", None)  # e-classrooms are labs: no lab, no e-classroom
    return {**course, "components": comps}


def teach_caps(course: dict) -> dict[str, int]:
    """Soft cap per person in the pool: the department's own number, else last year's sections + 1."""
    last, own = course.get("last_year") or {}, course.get("caps") or {}
    return {p: int(own.get(p, last.get(p, 0) + 1)) for p in dict.fromkeys(course.get("pool") or [])}


def cap_note(course: dict) -> str | None:
    """Shown on the course when the pool's caps add up to fewer sections than the pool must teach."""
    caps = teach_caps(course)
    n = sum(1 for s in course.get("sections", []) if not s.get("instructor"))
    if not caps or sum(caps.values()) >= n:
        return None
    return f"caps cover {sum(caps.values())} of {n} sections: raise someone's cap or add a teacher"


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
        def counts(x: str, y: str, a: str, b: str) -> bool:
            """A lecture vs its own lab only counts when no section of the lab fits that lecture section."""
            if not (x == y + "L" or y == x + "L"):
                return True
            lec, lab = (a, y) if y == x + "L" else (b, x)
            return all(_clash(by_sec[lec], by_sec[o]) for o in secs[lab])
        pairs = [(a, b, n / (len(secs[x]) * len(secs[y]))) for i, x in enumerate(codes) for y in codes[i + 1:]
                 for a in secs[x] for b in secs[y] if _clash(by_sec[a], by_sec[b]) and counts(x, y, a, b)]
        out.append({"cohort": cohort, "courses": codes, "sections": {c: len(v) for c, v in secs.items()},
                    "combinations": combos, "ok": combos > 0, "students_without_week": 0 if combos else n,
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

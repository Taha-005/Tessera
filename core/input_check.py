"""Checks term data and constraints BEFORE solving. Anything wrong -> clear error, nothing runs.

This is the safety boundary for LLM output: a constraint that names an unknown
course, a bad time or an unknown type is rejected, never guessed.
"""

from __future__ import annotations

import re

from core.term import DAY_LETTERS

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
COMPONENTS = {"lecture", "lab", "recitation", "in-lecture lab"}

# Allowed params per constraint type: name -> required?
SCHEMAS: dict[str, dict[str, bool]] = {
    "instructor_days": {"instructor_id": True, "allowed_patterns": True},
    "instructor_time_window": {"instructor_id": True, "earliest": False, "latest": False, "days": False},
    "component_time_window": {"component": True, "course_id": False, "earliest": False, "latest": False,
                              "below_number": False},  # below_number 500: undergraduate courses only
    "course_days": {"course_id": True, "allowed_patterns": True, "component": False},  # default: main part
    "no_clash_group": {"cohort_id": False, "course_ids": True, "mode": False},
    "clash_exception": {"a": True, "b": True, "reason": True},
    # instructor pools (release 3)
    "teach_count": {"instructor_id": True, "course_id": True, "exact": False, "max": False},  # sections
    "max_parallel": {"course_id": True, "max": True},
    # sections of a part per slot / day / start: min and/or max, each a number or a formula (core/formula.py)
    "count": {"course_id": False, "part": True, "per": True, "min": False, "max": False, "days": False},
    # a part may start only at these times on these days (the course's allowed-starts setting, per rule)
    "allowed_starts": {"course_id": True, "part": True, "days": True, "starts": True},
    # soft goal: the part's sections spread evenly over its allowed days and start times
    "spread": {"course_id": True, "part": True},
    # parallel blocks: each distinct time a course's part uses costs the weight (soft only; no course = all)
    "few_blocks": {"course_id": False, "part": True},  # rooms: at most max meetings of the course at once
    "max_load": {"instructor_id": True, "max": True},  # taught meetings (shared lecture = 1, TA parts = 0)
    "instructor_blocked": {"instructor_id": True, "days": True, "start": True, "end": True},
    # available slots: every meeting the person teaches fits entirely inside ONE of the windows
    "instructor_windows": {"instructor_id": True, "windows": True},
    "fixed_section": {"section_id": True, "instructor_id": True},
    # core planning: as few overlaps as possible between courses a cohort needs (its own objective level)
    "cohort_overlap": {"cohorts": True, "apart": False},
    # department defaults: full-timers reach their target load first (targets filled in at solve time)
    "fulltime_first": {"targets": False},
    # MWF / TR balance of lectures across the department: the bigger side at most max_share %
    "day_balance": {"max_share": True},
}
SOFT_ONLY = {"cohort_overlap", "fulltime_first", "day_balance", "spread", "few_blocks"}
HARD_ONLY = {"no_clash_group", "clash_exception", "teach_count", "max_load", "fixed_section", "allowed_starts"}
NO_CLASH_MODES = {"every_section", "at_least_one"}


def check_term(raw: dict) -> list[str]:
    errors = []
    kinds = raw.get("slot_kinds", {})
    for name, k in kinds.items():
        for p in k.get("day_patterns", []):
            if not p or any(d not in DAY_LETTERS for d in p):
                errors.append(f"slot kind {name}: bad day pattern {p!r}")
        for s in k.get("starts", []):
            if not _TIME.match(s):
                errors.append(f"slot kind {name}: bad start time {s!r}")
        if not isinstance(k.get("minutes"), int) or k["minutes"] <= 0:
            errors.append(f"slot kind {name}: minutes must be a positive integer")
    seen = set()
    section_ids: set[str] = set()
    instructors = set(raw.get("instructors", []))
    for c in raw.get("courses", []):
        for code in [c["id"]] + list(c.get("also", [])):
            if code in seen:
                errors.append(f"course {code} listed twice")
            seen.add(code)
        if not c.get("sections"):
            errors.append(f"course {c['id']}: no sections")
        sids = [s["id"] for s in c.get("sections", [])]
        for sid in sids:
            if sid in section_ids:
                errors.append(f"section {sid} listed twice")
            section_ids.add(sid)
        for s in c.get("sections", []):
            if s.get("instructor") and s["instructor"] not in instructors:
                errors.append(f"section {s['id']}: instructor {s['instructor']!r} not in instructor list")
        pool = c.get("pool") or []
        for who in pool:
            if who not in instructors:
                errors.append(f"course {c['id']}: {who!r} can teach it but is not in the instructor list")
        if len(set(pool)) != len(pool):
            errors.append(f"course {c['id']}: someone is listed twice under who can teach")
        if "components" not in c:  # v1: one meeting per section
            if c.get("component") not in COMPONENTS:
                errors.append(f"course {c['id']}: unknown component {c.get('component')!r}")
            for k in c.get("slot_kinds", []):
                if k not in kinds:
                    errors.append(f"course {c['id']}: unknown slot kind {k!r}")
            continue
        errors += _check_components(c, kinds, instructors)
    return errors


def _check_components(c: dict, kinds: dict, instructors: set[str]) -> list[str]:
    errors = []
    where = f"course {c['id']}"
    comps = c["components"]
    if not comps:
        return [f"{where}: no components"]
    names = [x.get("name") or x.get("kind") for x in comps]
    if len(set(names)) != len(names):
        errors.append(f"{where}: two components with the same name; give them different names")
    secs = {s["id"]: s for s in c.get("sections", [])}
    for comp, name in zip(comps, names):
        if comp.get("kind") not in COMPONENTS:
            errors.append(f"{where}: unknown component {comp.get('kind')!r}")
        if not comp.get("slot_kinds"):
            errors.append(f"{where} {name}: no slot kinds")
        for k in comp.get("slot_kinds", []):
            if k not in kinds:
                errors.append(f"{where} {name}: unknown slot kind {k!r}")
        if comp.get("teacher", "section") not in ("section", "ta"):
            errors.append(f"{where} {name}: teacher must be 'section' or 'ta'")
        groups = comp.get("groups")
        if groups is None:
            continue
        attending = [sid for sid, s in secs.items() if name in s.get("parts", [name])]
        flat = [sid for g in groups for sid in g]
        for sid in flat:
            if sid not in secs:
                errors.append(f"{where} {name}: group names unknown section {sid!r}")
        if sorted(flat) != sorted(attending):
            errors.append(f"{where} {name}: every section that has this part must be in exactly one group")
        teacher = comp.get("teacher", "ta" if comp.get("kind") in ("lab", "recitation") else "section")
        for g in groups:
            if not g:
                errors.append(f"{where} {name}: empty group")
                continue
            if teacher == "section":
                who = {secs[sid].get("instructor") for sid in g if sid in secs}
                if len(who) > 1:
                    errors.append(f"{where} {name}: shared meeting {g} has different instructors {sorted(map(str, who))}")
    for s in secs.values():
        for part in s.get("parts", []):
            if part not in names:
                errors.append(f"section {s['id']}: unknown part {part!r}")
        if "parts" in s and not s["parts"]:
            errors.append(f"section {s['id']}: attends no part")
        for part, who in (s.get("teachers") or {}).items():
            if part not in names:
                errors.append(f"section {s['id']}: teacher given for unknown part {part!r}")
            if who not in instructors:
                errors.append(f"section {s['id']}: {part} teacher {who!r} not in instructor list")
    return errors


def _check_part(p: dict, raw_term: dict, where: str, errors: list[str]) -> None:
    """allowed_starts / spread: a real part of the course; allowed_starts: days and starts the part's format has."""
    from core.term import components
    if not p.get("course_id"):  # every course with that part (none this term: applies to nothing)
        if not isinstance(p.get("part"), str) or not p["part"]:
            errors.append(f"{where}: part must be a part name such as \"lecture\"")
        return
    course = next((c for c in raw_term["courses"] if c["id"] == p.get("course_id")), None)
    if course is None:
        return  # "unknown course" is reported by the common check
    part = next((x for x in components(course) if x["name"] == p.get("part")), None)
    if part is None:
        errors.append(f"{where}: {p.get('course_id')} has no part {p.get('part')!r} "
                      f"(parts: {', '.join(x['name'] for x in components(course))})")
        return
    if "starts" not in p:
        return
    kinds = [raw_term["slot_kinds"][k] for k in part.get("slot_kinds") or [] if k in raw_term["slot_kinds"]]
    days = {d for k in kinds for pat in k["day_patterns"] for d in pat}
    grid = {s for k in kinds for s in k["starts"]}
    if not isinstance(p.get("days"), str) or not p["days"] or set(p["days"]) - days:
        errors.append(f"{where}: days must be letters from {''.join(d for d in 'MTWRF' if d in days)}, got {p.get('days')!r}")
    bad = [x for x in p.get("starts") or [] if x not in grid] if isinstance(p.get("starts"), list) else ["?"]
    if bad or not p.get("starts"):
        errors.append(f"{where}: starts must be times of the part's format ({', '.join(sorted(grid))}), got {p.get('starts')!r}")


def capacity_problems(constraints: list[dict], raw_term: dict) -> list[str]:
    """Hard max_parallel rules that can't fit: more sections than max x allowed slots. Said before solving
    (Rules tab, Solve), instead of letting the solve fail."""
    from core.translate import parallel_capacity
    out = []
    for c in constraints:
        p = c.get("params") or {}
        if c.get("type") != "max_parallel" or not c.get("hard", True) or not isinstance(p.get("max"), int) \
                or p["max"] < 1 or p.get("course_id") not in {x["id"] for x in raw_term["courses"]}:
            continue
        n, k = parallel_capacity(raw_term, constraints, p["course_id"])
        if n > p["max"] * k:
            out.append(f"constraint {c.get('id', '?')}: {p['course_id']} has {n} sections but only {k} slots: at most "
                       f"{p['max']} at a time can't fit (needs {-(-n // max(k, 1))}); use max \"auto\" or make it a preference")
    return out


def check_constraints(constraints: list[dict], raw_term: dict) -> list[str]:
    errors = []
    courses = {code for c in raw_term.get("courses", []) for code in [c["id"]] + list(c.get("also", []))}
    instructors = set(raw_term.get("instructors", []))
    sections = {s["id"] for c in raw_term.get("courses", []) for s in c["sections"]}
    ids = set()
    for i, c in enumerate(constraints):
        where = f"constraint {c.get('id', f'#{i}')}"
        if not c.get("id"):
            errors.append(f"{where}: missing id")
        elif c["id"] in ids:
            errors.append(f"{where}: duplicate id")
        ids.add(c.get("id"))
        t = c.get("type")
        if t == "unsupported":
            continue  # kept for the human, never solved
        if t not in SCHEMAS:
            errors.append(f"{where}: unknown type {t!r} (known: {', '.join(SCHEMAS)}, unsupported)")
            continue
        hard = c.get("hard", True)
        if hard and c.get("weight") is not None:
            errors.append(f"{where}: a hard constraint has no weight")
        if not hard and not (isinstance(c.get("weight"), int) and c["weight"] >= 1):
            errors.append(f"{where}: a soft constraint needs an integer weight >= 1")
        if not hard and t in HARD_ONLY:
            errors.append(f"{where}: {t} can only be hard for now")
        if hard and t in SOFT_ONLY:
            errors.append(f"{where}: {t} is always soft (hard: false, weight 1)")
        if t == "cohort_overlap":
            for co in c.get("params", {}).get("cohorts", []):
                if not isinstance(co.get("students"), int) or co["students"] < 0:
                    errors.append(f"{where}: cohort {co.get('id')!r} needs a whole number of students")
                for cid in co.get("course_ids", []):
                    if cid not in courses:
                        errors.append(f"{where}: unknown course {cid!r} in cohort {co.get('id')!r}")
            for pair in c.get("params", {}).get("apart", []):
                if len(pair) != 2 or any(x not in sections for x in pair):
                    errors.append(f"{where}: apart needs two known section ids, got {pair!r}")
        p = c.get("params", {})
        schema = SCHEMAS[t]
        for name in p:
            if name not in schema:
                errors.append(f"{where}: unexpected param {name!r}")
        for name, required in schema.items():
            if required and name not in p:
                errors.append(f"{where}: missing param {name!r}")
        # References must exist in the term.
        if "instructor_id" in p and p["instructor_id"] not in instructors:
            errors.append(f"{where}: unknown instructor {p['instructor_id']!r}")
        if p.get("course_id") and p["course_id"] not in courses:
            errors.append(f"{where}: unknown course {p['course_id']!r}")
        for cid in p.get("course_ids", []):
            if cid not in courses:
                errors.append(f"{where}: unknown course {cid!r}")
        if t == "no_clash_group":
            if len(set(p.get("course_ids", []))) < 2:
                errors.append(f"{where}: needs at least 2 different courses")
            if p.get("mode", "every_section") not in NO_CLASH_MODES:
                errors.append(f"{where}: mode must be one of {sorted(NO_CLASH_MODES)}")
        if t == "clash_exception":
            for key in ("a", "b"):
                if p.get(key) not in courses | sections:
                    errors.append(f"{where}: {key}={p.get(key)!r} is not a course or section")
        if "component" in p and p["component"] not in COMPONENTS:
            errors.append(f"{where}: unknown component {p['component']!r}")
        if t == "teach_count":
            if ("exact" in p) == ("max" in p):
                errors.append(f"{where}: give exact or max (one of them)")
            for key in ("exact", "max"):
                if key in p and not (isinstance(p[key], int) and p[key] >= 0):
                    errors.append(f"{where}: {key} must be a whole number >= 0")
        if t == "fulltime_first":
            for who, n in (p.get("targets") or {}).items():
                if who not in instructors:
                    errors.append(f"{where}: unknown instructor {who!r}")
                if not (isinstance(n, int) and n >= 0):
                    errors.append(f"{where}: target for {who!r} must be a whole number >= 0")
        if t == "day_balance" and not (isinstance(p.get("max_share"), int) and 50 <= p["max_share"] <= 100):
            errors.append(f"{where}: max_share must be a whole number from 50 to 100")
        if "below_number" in p and not (isinstance(p["below_number"], int) and p["below_number"] > 0):
            errors.append(f"{where}: below_number must be a whole number, e.g. 500")
        if t in ("allowed_starts", "spread", "count", "few_blocks"):
            _check_part(p, raw_term, where, errors)
        if t == "count":
            from core.formula import check as formula_problem
            if p.get("per") not in ("slot", "day", "start"):
                errors.append(f"{where}: per must be slot, day or start, got {p.get('per')!r}")
            if p.get("min") is None and p.get("max") is None:
                errors.append(f"{where}: give min, max or both")
            for k in ("min", "max"):
                why = formula_problem(p[k]) if p.get(k) is not None else None
                if why:
                    errors.append(f"{where}: {k}: {why} (use numbers, sections, slots, days, starts, + - * / floor ceil)")
            if p.get("days") and (not isinstance(p["days"], str) or set(p["days"]) - set("MTWRF")):
                errors.append(f"{where}: days must be letters from MTWRF, got {p['days']!r}")
        if t == "max_parallel" and p.get("max") != "auto" and not (isinstance(p.get("max"), int) and p["max"] >= 1):
            errors.append(f"{where}: max must be a whole number >= 1 or \"auto\"")
        if t == "max_load" and not (isinstance(p.get("max"), int) and p["max"] >= 0):
            errors.append(f"{where}: max must be a whole number >= 0")
        if t == "fixed_section":
            if p.get("section_id") not in sections:
                errors.append(f"{where}: unknown section {p.get('section_id')!r}")
            if p.get("instructor_id") not in instructors:
                errors.append(f"{where}: unknown instructor {p.get('instructor_id')!r}")
        if t == "instructor_blocked":
            for key in ("start", "end"):
                if not _TIME.match(str(p.get(key, ""))):
                    errors.append(f"{where}: {key} must be HH:MM, got {p.get(key)!r}")
            if _TIME.match(str(p.get("start", ""))) and _TIME.match(str(p.get("end", ""))) and p["start"] >= p["end"]:
                errors.append(f"{where}: start must be before end")
        if t == "instructor_windows":
            ws_ = p.get("windows")
            if not isinstance(ws_, list) or not ws_:
                errors.append(f"{where}: windows must be a non-empty list of {{days, start, end}}")
            for w in ws_ if isinstance(ws_, list) else []:
                if not (isinstance(w, dict) and w.get("days") and all(d in DAY_LETTERS for d in str(w["days"]))):
                    errors.append(f"{where}: each window needs days like TR, got {w!r}")
                    continue
                if not (_TIME.match(str(w.get("start", ""))) and _TIME.match(str(w.get("end", "")))):
                    errors.append(f"{where}: window start and end must be HH:MM, got {w!r}")
                elif w["start"] >= w["end"]:
                    errors.append(f"{where}: window start must be before end, got {w!r}")
        for key in ("earliest", "latest"):
            if key in p and not _TIME.match(str(p[key])):
                errors.append(f"{where}: {key} must be HH:MM, got {p[key]!r}")
        if p.get("earliest") and p.get("latest") and p["earliest"] >= p["latest"]:
            errors.append(f"{where}: earliest must be before latest")
        if t.endswith("time_window") and not (p.get("earliest") or p.get("latest")):
            errors.append(f"{where}: give earliest, latest or both")
        for pat in p.get("allowed_patterns", []) + ([p["days"]] if p.get("days") else []):
            if not pat or any(d not in DAY_LETTERS for d in pat):
                errors.append(f"{where}: bad day pattern {pat!r}")
    return errors or capacity_problems(constraints, raw_term)

"""JSON constraint -> CP-SAT rules. Deterministic: same JSON, same rules, every time.

Two families:
- time filters (instructor_days, instructor_time_window, component_time_window,
  course_days): say which time options a section may take. Hard -> forbidden
  options are switched off. Soft -> each forbidden option chosen costs `weight`.
- groups (no_clash_group, clash_exception): rules between sections.

To add a new type: write one function here, register it, add its params to
input_check.SCHEMAS, add a check in checker.py and a test that breaks it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from itertools import combinations

from core.term import Meeting, TimeOption, to_min

# ------------------------------------------------------------------ time filters
# Each returns True if `opt` is allowed for meeting `m` (or the constraint doesn't apply to it).
# A meeting has .instructor (None = TA part), .course, .component (kind) and .main.


def _fits_patterns(opt: TimeOption, patterns: list[str]) -> bool:
    # A single-day lab on T fits a TR-only instructor, so test "days are a subset".
    return any(set(opt.days) <= set(p) for p in patterns)


def _in_window(opt: TimeOption, p: dict) -> bool:
    if p.get("earliest") and opt.start < to_min(p["earliest"]):
        return False
    if p.get("latest") and opt.end > to_min(p["latest"]):
        return False
    return True


def instructor_days(p: dict, m: Meeting, opt: TimeOption) -> bool:
    return m.instructor != p["instructor_id"] or _fits_patterns(opt, p["allowed_patterns"])


def instructor_time_window(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.instructor != p["instructor_id"]:
        return True
    if p.get("days") and not set(opt.days) & set(p["days"]):
        return True  # window only applies on the given days
    return _in_window(opt, p)


def component_time_window(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.component != p["component"] or (p.get("course_id") and m.course != p["course_id"]):
        return True
    return _in_window(opt, p)


def course_days(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.course != p["course_id"]:
        return True
    if (m.component != p["component"]) if p.get("component") else not m.main:
        return True  # default: the course's main part (its lecture), not its labs
    return _fits_patterns(opt, p["allowed_patterns"])


def instructor_blocked(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.instructor != p["instructor_id"]:
        return True
    return not (set(opt.days) & set(p["days"]) and opt.start < to_min(p["end"]) and to_min(p["start"]) < opt.end)


TIME_FILTERS: dict[str, Callable[[dict, Meeting, TimeOption], bool]] = {
    "instructor_days": instructor_days,
    "instructor_time_window": instructor_time_window,
    "component_time_window": component_time_window,
    "course_days": course_days,
    "instructor_blocked": instructor_blocked,
}
# Filters that depend on WHO teaches: with a pool they apply to (meeting, teacher) pairs.
BY_TEACHER = {"instructor_days", "instructor_time_window", "instructor_blocked"}


def apply_time_filter(ctx, con: dict) -> None:
    rule = TIME_FILTERS[con["type"]]
    on = ctx.switch[con["id"]]
    for m in ctx.term.meetings:
        # (teacher, literal): literal True = certain; a BoolVar = "if the solver gives it to this person".
        who_list = ctx.teachers(m) if con["type"] in BY_TEACHER else [(m.instructor, True)]
        for who, lit in who_list:
            mm = m if who == m.instructor else replace(m, instructor=who)
            for k, opt in enumerate(m.options):
                if rule(con["params"], mm, opt):
                    continue
                var = ctx.x[m.id][k]
                if con.get("hard", True):
                    if lit is True:
                        ctx.model.Add(var == 0).OnlyEnforceIf(on)
                    else:
                        ctx.model.AddBoolOr([var.Not(), lit.Not()]).OnlyEnforceIf(on)
                elif lit is True:
                    ctx.penalties.append((con["weight"] * ctx.SOFT_SCALE, var, con["id"]))
                else:
                    both = ctx.model.NewBoolVar(f"{con['id']} {m.id} {who} {k}")
                    ctx.model.AddBoolOr([var.Not(), lit.Not(), both])
                    ctx.penalties.append((con["weight"] * ctx.SOFT_SCALE, both, con["id"]))


def canonical(constraints: list[dict], term) -> list[dict]:
    """Copies of the constraints with cross-listed codes replaced by the course they belong to."""
    def fix(v):
        if isinstance(v, str):
            return term.canon(v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    keys = ("course_id", "course_ids", "a", "b")
    return [{**c, "params": {k: fix(v) if k in keys else v for k, v in c.get("params", {}).items()}}
            for c in constraints]


# ------------------------------------------------------------------ groups


def exempt_pairs(constraints: list[dict], term) -> set[frozenset]:
    """Section pairs allowed to clash because of a clash_exception (course or section ids)."""
    out = set()
    for c in constraints:
        if c["type"] != "clash_exception":
            continue
        a_secs = term.sections_of(c["params"]["a"]) or [term.section(c["params"]["a"])]
        b_secs = term.sections_of(c["params"]["b"]) or [term.section(c["params"]["b"])]
        out |= {frozenset((a.id, b.id)) for a in a_secs for b in b_secs}
    return out


def apply_no_clash_group(ctx, con: dict) -> None:
    """Students in this group must be able to take one section of every course without clashes.

    mode every_section: whichever section a student lands in, a clash-free full
    combination containing it exists (one "witness" combination per section).
    mode at_least_one: at least one clash-free full combination exists.
    """
    p = con["params"]
    course_ids = list(dict.fromkeys(p["course_ids"]))  # 440 and 640 are one course once cross-listed
    groups = {c: ctx.term.sections_of(c) for c in course_ids}
    members = [s for c in course_ids for s in groups[c]]
    anchors = members if p.get("mode", "every_section") == "every_section" else [None]
    on = ctx.switch[con["id"]]
    for anchor in anchors:
        tag = anchor.id if anchor else "any"
        pick = {s.id: ctx.model.NewBoolVar(f"{con['id']} {tag} picks {s.id}") for s in members}
        for course, secs in groups.items():
            if anchor and course == anchor.course:
                ctx.model.Add(pick[anchor.id] == 1)
            else:
                ctx.model.AddExactlyOne(pick[s.id] for s in secs)
        for a, b in combinations(members, 2):
            if a.course == b.course or frozenset((a.id, b.id)) in ctx.exempt:
                continue
            ctx.model.AddBoolOr([pick[a.id].Not(), pick[b.id].Not(), ctx.clash(a, b).Not()]).OnlyEnforceIf(on)


# ------------------------------------------------------------------ instructor pools


def _units(ctx, course: str):
    """Teaching units of a course: main meetings (a shared lecture is one unit)."""
    return [m for m in ctx.term.meetings if m.course == course and m.main and not m.follows]


def _sum(ctx, terms: list, const: int, cmp: str, bound: int, on) -> None:
    if not terms:
        ok = const == bound if cmp == "==" else const <= bound
        if not ok:
            ctx.model.AddBoolOr([on.Not()])  # impossible while this rule is on
        return
    expr = sum(terms) + const
    (ctx.model.Add(expr == bound) if cmp == "==" else ctx.model.Add(expr <= bound)).OnlyEnforceIf(on)


def apply_teach_count(ctx, con: dict) -> None:
    """`who` teaches exactly / at most N SECTIONS of the course (a shared lecture brings all its sections)."""
    p, on = con["params"], ctx.switch[con["id"]]
    terms, const = [], 0
    for m in _units(ctx, p["course_id"]):
        for who, lit in ctx.teachers(m):
            if who == p["instructor_id"]:
                if lit is True:
                    const += len(m.sections)
                else:
                    terms.append(len(m.sections) * lit)
    if "exact" in p:
        _sum(ctx, terms, const, "==", p["exact"], on)
    if "max" in p:
        _sum(ctx, terms, const, "<=", p["max"], on)


def apply_max_load(ctx, con: dict) -> None:
    """At most N taught meetings (what the person stands in front of: a shared lecture counts once)."""
    p, on = con["params"], ctx.switch[con["id"]]
    terms, const = [], 0
    for m in ctx.term.meetings:
        for who, lit in ctx.teachers(m):
            if who == p["instructor_id"]:
                if lit is True:
                    const += 1
                else:
                    terms.append(lit)
    _sum(ctx, terms, const, "<=", p["max"], on)


def apply_fixed_section(ctx, con: dict) -> None:
    p, on = con["params"], ctx.switch[con["id"]]
    unit = next((m for m in ctx.term.meetings if m.main and p["section_id"] in m.sections), None)
    lits = dict(ctx.teachers(unit)) if unit else {}
    lit = lits.get(p["instructor_id"])
    if lit is None:
        ctx.model.AddBoolOr([on.Not()])  # not someone who can teach it: impossible while on
    elif lit is not True:
        ctx.model.Add(lit == 1).OnlyEnforceIf(on)


OVERLAP_SCALE = 10  # overlap cost unit = 0.1 expected student


def overlap_weights(term, con: dict) -> dict[frozenset, int]:
    """Section pair (different courses) -> cost. For every cohort taking both courses add
    students / (sections of X * sections of Y): the cohort's students expected in BOTH sections if they
    spread evenly. In units of 0.1 student, at least 1."""
    acc: dict[frozenset, float] = {}
    for co in con["params"]["cohorts"]:
        courses = list(dict.fromkeys(term.canon(c) for c in co["course_ids"]))
        for x, y in combinations(courses, 2):
            sx, sy = term.sections_of(x), term.sections_of(y)
            if not sx or not sy:
                continue
            share = co["students"] / (len(sx) * len(sy))
            for a in sx:
                for b in sy:
                    k = frozenset((a.id, b.id))
                    acc[k] = acc.get(k, 0) + share
    return {k: max(1, round(v * OVERLAP_SCALE)) for k, v in acc.items()}


def apply_cohort_overlap(ctx, con: dict) -> None:
    """Soft, own objective level: each overlapping pair costs its weight. `apart` pairs never overlap
    (used to ask "could this overlap be avoided?")."""
    for (a, b) in con["params"].get("apart", []):
        ctx.model.AddBoolOr([ctx.clash(ctx.term.section(a), ctx.term.section(b)).Not(), ctx.switch[con["id"]].Not()])
    for k, w in overlap_weights(ctx.term, con).items():
        if k in ctx.exempt:
            continue
        a, b = sorted(k)
        ctx.overlaps.append((w, ctx.clash(ctx.term.section(a), ctx.term.section(b)), con["id"]))


GROUPS = {"cohort_overlap": apply_cohort_overlap, "no_clash_group": apply_no_clash_group, "teach_count": apply_teach_count,
          "max_load": apply_max_load, "fixed_section": apply_fixed_section}

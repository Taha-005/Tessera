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
import re
from itertools import combinations, permutations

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


def course_number(cid: str) -> int | None:
    """EECE 210 -> 210 (the first 3-digit number in the code)."""
    found = re.search(r"\d{3}", cid or "")
    return int(found.group()) if found else None


def below(p: dict, course: str) -> bool:
    """True when the rule covers this course: no "below_number", or the course number is under it."""
    return not p.get("below_number") or (course_number(course) or 0) < p["below_number"]


def component_time_window(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.component != p["component"] or (p.get("course_id") and m.course != p["course_id"]) or not below(p, m.course):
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


def fits_a_window(days: str, start: int, end: int, windows: list[dict]) -> bool:
    """A meeting fits when ALL its days and its whole time are inside one window."""
    return any(set(days) <= set(w["days"]) and to_min(w["start"]) <= start and end <= to_min(w["end"]) for w in windows)


def instructor_windows(p: dict, m: Meeting, opt: TimeOption) -> bool:
    return m.instructor != p["instructor_id"] or fits_a_window(opt.days, opt.start, opt.end, p["windows"])


def allowed_starts(p: dict, m: Meeting, opt: TimeOption) -> bool:
    if m.course != p["course_id"] or m.name != p["part"]:
        return True
    return set(opt.days) <= set(p["days"]) and opt.start in {to_min(s) for s in p["starts"]}


def with_rule_settings(raw: dict, constraints: list[dict]) -> dict:
    """allowed_starts rules set the part's allowed-starts setting (the same one the Courses tab edits), so a
    start the setting had left out becomes an option; the time filter then keeps only the rule's days.
    The length always comes from the part's format (slot kinds)."""
    rules = [c for c in constraints if c["type"] == "allowed_starts"]
    if not rules:
        return raw
    raw = {**raw, "courses": [dict(c) for c in raw["courses"]]}
    for c in raw["courses"]:
        for r in rules:
            if r["params"]["course_id"] == c["id"]:
                c["components"] = [{**x, "starts": list(r["params"]["starts"])}
                                   if (x.get("name") or x["kind"]) == r["params"]["part"] else x
                                   for x in c.get("components") or []]
    return raw


TIME_FILTERS: dict[str, Callable[[dict, Meeting, TimeOption], bool]] = {
    "allowed_starts": allowed_starts,
    "instructor_days": instructor_days,
    "instructor_time_window": instructor_time_window,
    "component_time_window": component_time_window,
    "course_days": course_days,
    "instructor_blocked": instructor_blocked,
    "instructor_windows": instructor_windows,
}
# Filters that depend on WHO teaches: with a pool they apply to (meeting, teacher) pairs.
BY_TEACHER = {"instructor_days", "instructor_time_window", "instructor_blocked", "instructor_windows"}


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
    every = p.get("mode", "every_section") == "every_section"
    # every_section ignores fixed-slot labs (accepted exception: lab vs anything); then one extra witness with
    # every meeting counted, so at least one section of each fixed lab stays clash-free with the other courses.
    fixed = every and any(mt.fixed for s in members for mt in ctx.mtgs[s.id])
    anchors = (members + ([None] if fixed else [])) if every else [None]
    on = ctx.switch[con["id"]]
    for anchor in anchors:
        clash = ctx.overlap_clash if anchor is not None and every else ctx.clash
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
            v = clash(a, b)
            if v is not None:
                ctx.model.AddBoolOr([pick[a.id].Not(), pick[b.id].Not(), v.Not()]).OnlyEnforceIf(on)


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


def parallel_capacity(raw: dict, constraints: list[dict], course_id: str) -> tuple[int, int]:
    """(meetings of the course, distinct time slots they may use once the hard time rules are applied)."""
    from core.term import load_term
    term = load_term(with_rule_settings(raw, constraints))
    rules = [c for c in constraints if c["type"] in TIME_FILTERS and c["type"] not in BY_TEACHER and c.get("hard", True)]
    mts = [m for m in term.meetings if m.course == course_id]
    slots = {o for m in mts for o in m.options if all(TIME_FILTERS[c["type"]](c["params"], m, o) for c in rules)}
    return len(mts), len(slots)


def count_buckets(raw: dict, constraints: list[dict], p: dict, term=None) -> dict:
    """A count rule's numbers from the term data: allowed options of the part (after the hard time rules), its
    buckets (one per slot / day / start) and the formula names sections, slots, days, starts."""
    from core.term import load_term
    term = term or load_term(with_rule_settings(raw, constraints))
    rules = [c for c in constraints if c["type"] in TIME_FILTERS and c["type"] not in BY_TEACHER and c.get("hard", True)]
    mts = [m for m in term.meetings if m.course == p["course_id"] and m.name == p["part"]]
    allowed = sorted({o for m in mts for o in m.options if all(TIME_FILTERS[c["type"]](c["params"], m, o) for c in rules)},
                     key=lambda o: ("MTWRF".find(o.days[0]), o.start, o.days))
    days = sorted({d for o in allowed for d in o.days}, key="MTWRF".find)
    starts = sorted({o.start for o in allowed})
    env = {"sections": len(mts), "slots": len(allowed), "days": len(days), "starts": len(starts)}
    if p["per"] == "slot":
        keys = [[o.days, o.start, o.end] for o in allowed]
    elif p["per"] == "day":
        keys = [d for d in days if not p.get("days") or d in p["days"]]
    else:
        keys = starts
    return {"env": env, "keys": keys}


def in_bucket(per: str, key, o: TimeOption) -> bool:
    if per == "slot":
        return [o.days, o.start, o.end] == list(key)
    return key in o.days if per == "day" else o.start == key


def resolve_count(raw: dict, constraints: list[dict], c: dict, term=None) -> dict:
    """The rule with its formulas evaluated now (min rounds up, max rounds down), under c["count"]."""
    import math

    from core.formula import evaluate
    b = count_buckets(raw, constraints, c["params"], term)
    lo, hi = c["params"].get("min"), c["params"].get("max")
    b["min"] = None if lo is None else max(0, math.ceil(evaluate(lo, b["env"]) - 1e-9))
    b["max"] = None if hi is None else math.floor(evaluate(hi, b["env"]) + 1e-9)
    return {**c, "count": b}


def resolve_auto(raw: dict, constraints: list[dict]) -> list[dict]:
    """max_parallel "max": "auto" -> ceil(sections / allowed slots), recomputed at every solve (e.g. 13 / 10 -> 2);
    count rules -> their formulas evaluated from the term data."""
    out, term = [], None
    for c in constraints:
        if c["type"] == "count" and not c["params"].get("course_id"):  # every course with that part, one each
            from core.term import load_term
            term = term or load_term(with_rule_settings(raw, constraints))
            for course in sorted({m.course for m in term.meetings if m.name == c["params"]["part"]}):
                # each copy gets its own id ("D7 EECE 311") so ids stay unique; "rule_id" keeps the rule it came from
                one = {**c, "id": f'{c["id"]} {course}', "rule_id": c.get("rule_id", c["id"]),
                       "params": {**c["params"], "course_id": course}}
                out.append(resolve_count(raw, constraints, one, term))
            continue
        if c["type"] == "count":
            c = resolve_count(raw, constraints, c)
        elif c["type"] == "max_parallel" and c["params"].get("max") == "auto":
            n, k = parallel_capacity(raw, constraints, c["params"]["course_id"])
            c = {**c, "params": {**c["params"], "max": max(1, -(-n // max(k, 1)))}, "auto": {"sections": n, "slots": k}}
        out.append(c)
    return out


def apply_max_parallel(ctx, con: dict) -> None:
    """Rooms: at most `max` meetings of the course at overlapping times. Checked at every start point of every
    option (two intervals overlap iff one starts inside the other), so it holds over the whole week.
    Soft: each meeting beyond `max` at a point costs the weight."""
    p, on = con["params"], ctx.switch[con["id"]]
    opts = [(m, i, o) for m in ctx.term.meetings if m.course == p["course_id"] for i, o in enumerate(m.options)]
    for d, t in sorted({(d, o.start) for _, _, o in opts for d in o.days}):
        here = [ctx.x[m.id][i] for m, i, o in opts if d in o.days and o.start <= t < o.end]
        if len(here) <= p["max"]:
            continue
        if con.get("hard", True):
            ctx.model.Add(sum(here) <= p["max"]).OnlyEnforceIf(on)
        else:
            extra = ctx.model.NewIntVar(0, len(here), f"{con['id']} extra {d} {t}")
            ctx.model.Add(extra >= sum(here) - p["max"])
            ctx.penalties.append((con["weight"] * ctx.SOFT_SCALE, extra, con["id"]))


def apply_count(ctx, con: dict) -> None:
    """Sections of a part per slot / day / start between min and max (evaluated by resolve_count). Hard, or soft:
    each section short of min or over max costs the weight."""
    p, r, m, on = con["params"], con["count"], ctx.model, ctx.switch[con["id"]]
    mts = [mt for mt in ctx.term.meetings if mt.course == p["course_id"] and mt.name == p["part"]]
    for key in r["keys"]:
        here = [ctx.x[mt.id][i] for mt in mts for i, o in enumerate(mt.options) if in_bucket(p["per"], key, o)]
        for bound, low in ((r["min"], True), (r["max"], False)):
            if bound is None:
                continue
            if not here:
                if low and bound > 0 and con.get("hard", True):
                    m.AddBoolOr([on.Not()])  # impossible while this rule is on
                continue
            n = sum(here)
            if con.get("hard", True):
                m.Add(n >= bound if low else n <= bound).OnlyEnforceIf(on)
            else:
                off = m.NewIntVar(0, len(here) + max(bound, 0), f"{con['id']} {key} {'short' if low else 'over'}")
                m.Add(off >= (bound - n if low else n - bound))
                ctx.penalties.append((con["weight"] * ctx.SOFT_SCALE, off, con["id"]))


def blocked_parts(term, constraints: list[dict]) -> set[tuple[str, str]]:
    """(course, part) pairs a few_blocks rule groups (no course_id = every course with that part)."""
    out = set()
    for c in constraints:
        if c["type"] == "few_blocks":
            p = c["params"]
            out |= {(m.course, m.name) for m in term.meetings
                    if m.name == p["part"] and (not p.get("course_id") or m.course == p["course_id"])}
    return out


def apply_few_blocks(ctx, con: dict) -> None:
    """Soft, own level (below cohort conflicts, above professor preferences): each distinct (days, start) that a
    course's `part` sections use costs the weight, so sections run in parallel blocks (different professors)
    instead of one time each. Parallel sections of one course are never a conflict (a student takes one)."""
    p = con["params"]
    for course, part in sorted(blocked_parts(ctx.term, [con])):
        mts = [m for m in ctx.term.meetings if m.course == course and m.name == part]
        if len(mts) < 2:
            continue
        slots: dict[tuple[str, int], list] = {}
        for m in mts:
            for i, o in enumerate(m.options):
                slots.setdefault((o.days, o.start), []).append(ctx.x[m.id][i])
        for (d, s), xs in sorted(slots.items()):
            used = ctx.model.NewBoolVar(f"{con['id']} {course} {p['part']} uses {d} {s}")
            for x in xs:
                ctx.model.AddImplication(x, used)
            ctx.blocks.append((con["weight"], used, con["id"]))


def apply_spread(ctx, con: dict) -> None:
    """Soft: the part's sections evenly over its days and over its start times (busiest - quietest, each)."""
    p, m = con["params"], ctx.model
    mts = [mt for mt in ctx.term.meetings if mt.course == p["course_id"] and mt.name == p["part"]]
    if len(mts) < 2:
        return
    gaps = []
    for key, buckets in (("day", sorted({d for mt in mts for o in mt.options for d in o.days})),
                         ("start", sorted({o.start for mt in mts for o in mt.options}))):
        if len(buckets) < 2:
            continue
        top = m.NewIntVar(0, len(mts), f"{con['id']} busiest {key}")
        bottom = m.NewIntVar(0, len(mts), f"{con['id']} quietest {key}")
        for b in buckets:
            n = sum(ctx.x[mt.id][i] for mt in mts for i, o in enumerate(mt.options)
                    if (b in o.days if key == "day" else o.start == b))
            m.Add(n <= top)
            m.Add(n >= bottom)
        gaps.append(top - bottom)
    if gaps:
        pen = m.NewIntVar(0, 2 * len(mts), f"{con['id']} uneven")
        m.Add(pen == sum(gaps))
        ctx.penalties.append((con["weight"] * ctx.SOFT_SCALE, pen, con["id"]))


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


def overlap_cohorts(term, con: dict) -> dict[frozenset, int]:
    """Section pair -> how many cohorts take both courses (the summary counts an overlap once per cohort)."""
    acc: dict[frozenset, int] = {}
    for co in con["params"]["cohorts"]:
        courses = list(dict.fromkeys(term.canon(c) for c in co["course_ids"]))
        for x, y in combinations(courses, 2):
            for a in term.sections_of(x):
                for b in term.sections_of(y):
                    k = frozenset((a.id, b.id))
                    acc[k] = acc.get(k, 0) + 1
    return acc


def own_lab(x: str, y: str) -> bool:
    """A lecture course and its own lab (EECE 321 / EECE 321L)."""
    return x == y + "L" or y == x + "L"


def apply_cohort_overlap(ctx, con: dict) -> None:
    """Soft, two levels. Top ("forced"): a section of X whose cohort has NO section of Y that fits it costs the
    students expected in it (the clash cannot be avoided by picking another section). Below ("overlap"): each
    overlapping pair costs its weight, except a lecture vs its own lab (321 / 321L), which only counts as forced.
    `apart` pairs never overlap (used to ask "could this overlap be avoided?")."""
    for (a, b) in con["params"].get("apart", []):
        ctx.model.AddBoolOr([ctx.clash(ctx.term.section(a), ctx.term.section(b)).Not(), ctx.switch[con["id"]].Not()])
    times = overlap_cohorts(ctx.term, con)
    for k, w in overlap_weights(ctx.term, con).items():
        a, b = sorted(k)
        sa, sb = ctx.term.section(a), ctx.term.section(b)
        if k in ctx.exempt or own_lab(sa.course, sb.course):
            continue
        v = ctx.clash(sa, sb)
        ctx.overlaps.append((w, v, con["id"]))
        ctx.overlap_count.append((times.get(k, 1), v))  # counted once per cohort, as the summary counts
    for co in con["params"]["cohorts"]:
        courses = list(dict.fromkeys(ctx.term.canon(c) for c in co["course_ids"]))
        for x, y in permutations(courses, 2):
            sx, sy = ctx.term.sections_of(x), ctx.term.sections_of(y)
            if not sx or not sy:
                continue
            w = max(1, round(co["students"] / len(sx) * OVERLAP_SCALE))
            for a in sx:
                if any(frozenset((a.id, b.id)) in ctx.exempt for b in sy):
                    continue  # an allowed clash: never forced
                cl = [ctx.clash(a, b) for b in sy]
                f = ctx.model.NewBoolVar(f"{con['id']} {a.id} has no {y}")
                ctx.model.Add(sum(cl) - (len(cl) - 1) <= f)
                ctx.forced.append((w, f, con["id"]))


def apply_fulltime_first(ctx, con: dict) -> None:
    """Soft, own level: each full-timer's taught meetings below their target cost 1 each. Nothing beyond the
    target, so part-timers still teach."""
    for who, target in sorted((con["params"].get("targets") or {}).items()):
        terms, const = [], 0
        for m in ctx.term.meetings:
            for p, lit in ctx.teachers(m):
                if p == who:
                    if lit is True:
                        const += 1
                    else:
                        terms.append(lit)
        if not target or const >= target:
            continue
        short = ctx.model.NewIntVar(0, target, f"{who} below target load")
        ctx.model.Add(short >= target - const - sum(terms))
        ctx.fulltime.append((who, target, short))


def apply_day_balance(ctx, con: dict) -> None:
    """Soft: MWF vs TR lectures across the department (each lecture meeting once, a shared lecture once).
    The bigger side may hold at most max_share % of them; each lecture beyond costs 1."""
    lect = [m for m in ctx.term.meetings if m.component == "lecture"]
    n = len(lect)
    if n < 2:
        return
    top = n * con["params"]["max_share"] // 100
    tr = sum(ctx.on_tr(m) for m in lect)
    over = ctx.model.NewIntVar(0, n, "MWF/TR imbalance")
    ctx.model.Add(over >= tr - top)
    ctx.model.Add(over >= (n - tr) - top)
    ctx.day_balance.append((n, over))


GROUPS = {"cohort_overlap": apply_cohort_overlap, "no_clash_group": apply_no_clash_group, "teach_count": apply_teach_count,
          "max_load": apply_max_load, "max_parallel": apply_max_parallel, "count": apply_count, "few_blocks": apply_few_blocks, "spread": apply_spread, "fixed_section": apply_fixed_section, "fulltime_first": apply_fulltime_first,
          "day_balance": apply_day_balance}

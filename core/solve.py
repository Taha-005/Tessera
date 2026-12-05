"""The deterministic pipeline: check input -> translate -> CP-SAT -> check result -> report.

Statuses
- INVALID_INPUT: the term or a constraint is wrong; nothing was solved.
- SOLVED: proven best timetable.            - SOLVED_TIME_LIMIT: valid, maybe not the best.
- NO_SOLUTION: impossible; `conflict` lists the smallest set of constraints that clash.
- UNKNOWN: time ran out before any timetable was found.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from itertools import combinations

from ortools.sat.python import cp_model

from core import checker
from core.input_check import SOFT_ONLY, check_constraints, check_term
from core.planning import E_ROOMS, teach_caps
from core.term import Meeting, Section, Term, load_term
from core.translate import (GROUPS, TIME_FILTERS, apply_time_filter, blocked_parts, canonical, exempt_pairs, resolve_auto,
                            with_rule_settings)


class _Ctx:
    """Everything a translator needs: the model, the time choices (one per MEETING) and helpers."""

    SOFT_SCALE = 10  # one unit of department preference outweighs 10 "same-time" pairs

    def __init__(self, term: Term, constraints: list[dict]):
        self.term = term
        self.model = cp_model.CpModel()
        self.switch = {c["id"]: self.model.NewBoolVar(f"switch {c['id']}") for c in constraints}
        self.x = {m.id: [self.model.NewBoolVar(f"{m.id} @ {o.label()}") for o in m.options]
                  for m in term.meetings}
        for m in term.meetings:
            self.model.AddExactlyOne(self.x[m.id])
        self.mtgs = {s.id: [term.meeting(mid) for mid in s.meetings] for s in term.sections}
        # Who teaches: one choice per teaching unit that has 2+ candidates (pool). Followers reuse it.
        self.a = {}
        for m in term.meetings:
            if len(m.candidates) > 1 and not m.follows:
                self.a[m.id] = {p: self.model.NewBoolVar(f"{m.id} taught by {p}") for p in m.candidates}
                self.model.AddExactlyOne(self.a[m.id].values())
        self.penalties: list[tuple[int, cp_model.IntVar, str]] = []
        self.overlaps: list[tuple[int, cp_model.IntVar, str]] = []  # cohort overlap level
        self.blocks: list[tuple[int, cp_model.IntVar, str]] = []
        self.forced: list[tuple[int, cp_model.IntVar, str]] = []  # a section with no fitting section of a course
        self.overlap_count: list[tuple[int, cp_model.IntVar]] = []  # (cohorts taking both, clash) per pair
        self.fulltime: list[tuple[str, int, cp_model.IntVar]] = []   # (full-timer, target, classes below it)
        self.day_balance: list[tuple[int, cp_model.IntVar]] = []     # (lectures, MWF/TR excess)
        self._on_tr: dict[str, object] = {}
        self._oclash: dict[tuple[str, str], object] = {}
        self.exempt = exempt_pairs(constraints, term)
        self._clash: dict[tuple[str, str], cp_model.IntVar] = {}
        self._mclash: dict[tuple[str, str], cp_model.IntVar] = {}

    def teachers(self, m: Meeting) -> list[tuple[str | None, object]]:
        """(teacher, literal) pairs: literal True = certain, a BoolVar = "if the solver picks this person"."""
        if m.follows:
            return self.teachers(self.term.meeting(m.follows))
        if m.id in self.a:
            return list(self.a[m.id].items())
        return [(m.instructor, True)]

    def meeting_clash(self, a: Meeting, b: Meeting) -> cp_model.IntVar:
        """Boolean that is forced to 1 whenever meetings a and b overlap."""
        key = tuple(sorted((a.id, b.id)))
        if key not in self._mclash:
            v = self.model.NewBoolVar(f"clash {key}")
            for i, oa in enumerate(a.options):
                for j, ob in enumerate(b.options):
                    if oa.overlaps(ob):
                        self.model.AddBoolOr([self.x[a.id][i].Not(), self.x[b.id][j].Not(), v])
            self._mclash[key] = v
        return self._mclash[key]

    def on_tr(self, mt: Meeting):
        """1 when the meeting is placed on T/R days only (0 = MWF-type days): an int or a BoolVar."""
        if mt.id not in self._on_tr:
            tr = [self.x[mt.id][i] for i, o in enumerate(mt.options) if set(o.days) <= set("TR")]
            if not tr:
                self._on_tr[mt.id] = 0
            elif len(tr) == len(mt.options):
                self._on_tr[mt.id] = 1
            else:
                f = self.model.NewBoolVar(f"{mt.id} on TR")
                self.model.Add(f == sum(tr))
                self._on_tr[mt.id] = f
        return self._on_tr[mt.id]

    def overlap_clash(self, a: Section, b: Section):
        """Like clash(), but meetings of fixed-slot labs are left out (their overlaps are accepted).
        None when nothing else could overlap."""
        key = tuple(sorted((a.id, b.id)))
        if key not in self._oclash:
            parts = [self.meeting_clash(ma, mb) for ma in self.mtgs[a.id] for mb in self.mtgs[b.id]
                     if ma.id != mb.id and not ma.fixed and not mb.fixed]
            if len(parts) == len([1 for ma in self.mtgs[a.id] for mb in self.mtgs[b.id] if ma.id != mb.id]):
                self._oclash[key] = self.clash(a, b)
            elif not parts:
                self._oclash[key] = None
            else:
                v = self.model.NewBoolVar(f"overlap {key}")
                for part in parts:
                    self.model.AddImplication(part, v)
                self._oclash[key] = v
        return self._oclash[key]

    def clash(self, a: Section, b: Section) -> cp_model.IntVar:
        """Boolean that is forced to 1 whenever ANY meeting of section a overlaps any meeting of b."""
        key = tuple(sorted((a.id, b.id)))
        if key not in self._clash:
            parts = [self.meeting_clash(ma, mb) for ma in self.mtgs[a.id] for mb in self.mtgs[b.id]
                     if ma.id != mb.id]
            if len(parts) == 1:
                v = parts[0]
            else:
                v = self.model.NewBoolVar(f"clash {key}")
                for part in parts:
                    self.model.AddImplication(part, v)
            self._clash[key] = v
        return self._clash[key]


def _never_together(ctx: _Ctx, a: Meeting, b: Meeting) -> None:
    for i, oa in enumerate(a.options):
        for j, ob in enumerate(b.options):
            if oa.overlaps(ob):
                ctx.model.AddBoolOr([ctx.x[a.id][i].Not(), ctx.x[b.id][j].Not()])


def _e_classrooms(ctx: _Ctx) -> None:
    """Built-in, hard: a course with k e-classrooms has k of its labs in one (the solver picks which), and
    at most E_ROOMS e-classroom labs run at the same time across all courses."""
    term, m = ctx.term, ctx.model
    ctx.e_lab: dict[str, object] = {}
    used: list[tuple[Meeting, int, object]] = []  # (lab, option, "this lab is an e-classroom AND at option")
    for cid, c in term.courses.items():
        labs = [mt for mt in term.meetings if mt.course == cid and mt.component == "lab"]
        k = min(int(c.get("e_classrooms") or 0), len(labs))
        if not k:
            continue
        for mt in labs:
            ctx.e_lab[mt.id] = m.NewBoolVar(f"{mt.id} in an e-classroom")
        m.Add(sum(ctx.e_lab[mt.id] for mt in labs) == k)
        for mt in labs:
            for i in range(len(mt.options)):
                y = m.NewBoolVar(f"{mt.id} e-classroom @ {i}")
                m.AddBoolAnd([ctx.e_lab[mt.id], ctx.x[mt.id][i]]).OnlyEnforceIf(y)
                m.AddBoolOr([ctx.e_lab[mt.id].Not(), ctx.x[mt.id][i].Not(), y])
                used.append((mt, i, y))
    points = {(d, mt.options[i].start) for mt, i, _ in used for d in mt.options[i].days}
    for d, t in sorted(points):
        here = [y for mt, i, y in used if d in mt.options[i].days and mt.options[i].start <= t < mt.options[i].end]
        if len(here) > E_ROOMS:
            m.Add(sum(here) <= E_ROOMS)


# Goal order per solve mode, LOWEST first. Every level outranks everything below it (strict weights).
_LOWER = ["gap", "balance", "same_time", "days", "mixed_days", "mwf_tr", "dept_soft"]
ORDER = {
    # B "Students + professors": overlaps > full-timers first > professor preferences > department soft rules >
    # MWF/TR balance > professor day pattern > day spread > same-time spread > balance between teachers.
    "students_profs": _LOWER + ["preference", "fulltime", "blocks", "overlap"],
    # A "Students first", pass 1: professor preferences left out.
    "students": _LOWER + ["fulltime", "blocks", "overlap"],
    # A, pass 2: the overlap total is fixed at pass 1's; preferences only use the freedom left (lowest level).
    "students_pass2": ["preference"] + _LOWER + ["fulltime", "blocks", "overlap"],
    # Pass 0 (any mode): forced conflicts only; later passes keep the total it found (a cap, not a weight:
    # as a weighted level above everything it overflows 64-bit integers on a real term).
    "forced_only": ["forced"],
}
MAX_OBJECTIVE = 2 ** 60  # CP-SAT rejects a model whose objective can overflow 64-bit integers
FORCED_SHARE = 0.25  # share of the time limit for pass 0
ORDER["weights"] = ORDER["students_profs"]
MODES = ("students", "students_profs", "weights")


def _build(term: Term, constraints: list[dict], optimize: bool, mode: str = "students_profs",
           overlap_cap: int | None = None, hint: dict | None = None, count_cap: int | None = None,
           forced_cap: int | None = None) -> _Ctx:
    constraints = canonical(constraints, term)  # cross-listed codes -> their course
    ctx = _Ctx(term, constraints)
    m = ctx.model

    # Built-in rules (always on):
    # 1. a teacher is never in two places at once (a shared lecture is ONE meeting; TA parts have no teacher);
    # 2. the meetings of one section never overlap each other.
    pairs: set[tuple[str, str]] = set()
    possible: dict[str, list[tuple[Meeting, object]]] = {}
    for mt in term.meetings:
        for who, lit in ctx.teachers(mt):
            if who:
                possible.setdefault(who, []).append((mt, lit))
    for ms in possible.values():
        for (a, la), (b, lb) in combinations(ms, 2):
            if la is True and lb is True:
                pairs.add(tuple(sorted((a.id, b.id))))
            else:  # only if the solver gives BOTH to this person
                m.AddBoolOr([ctx.meeting_clash(a, b).Not()] + [lit.Not() for lit in (la, lb) if lit is not True])
    for s in term.sections:
        pairs |= {tuple(sorted((a.id, b.id))) for a, b in combinations(ctx.mtgs[s.id], 2)}
    for a, b in sorted(pairs):
        _never_together(ctx, term.meeting(a), term.meeting(b))

    _e_classrooms(ctx)

    for con in constraints:
        if con["type"] in TIME_FILTERS:
            apply_time_filter(ctx, con)
        elif con["type"] in GROUPS:
            GROUPS[con["type"]](ctx, con)

    if optimize:
        # 1. same-time spread: the main meetings of one course at different times (not parts grouped in blocks).
        grouped = blocked_parts(term, constraints)
        mains = [mt for mt in term.meetings if mt.main and (mt.course, mt.name) not in grouped]
        spread = [ctx.meeting_clash(a, b) for a, b in combinations(mains, 2) if a.course == b.course]
        # 2. day spread: each course's labs / recitations evenly over the days they may use (max - min per day).
        days, day_max = [], 0
        parts: dict[tuple[str, str], list[Meeting]] = {}
        for mt in term.meetings:
            if mt.component in ("lab", "recitation"):
                parts.setdefault((mt.course, mt.name), []).append(mt)
        for (course, name), mts in sorted(parts.items()):
            allowed = sorted({d for mt in mts for o in mt.options for d in o.days})
            if len(mts) < 2 or len(allowed) < 2:
                continue
            top = m.NewIntVar(0, len(mts), f"busiest day {course} {name}")
            bottom = m.NewIntVar(0, len(mts), f"quietest day {course} {name}")
            for d in allowed:
                n = sum(ctx.x[mt.id][i] for mt in mts for i, o in enumerate(mt.options) if d in o.days)
                m.Add(n <= top)
                m.Add(n >= bottom)
            days.append(top - bottom)
            day_max += len(mts)
        # 3. balance: nobody teaches more sections of a course than their soft cap (last year + 1, editable);
        #    tie-breaker below everything: the gap between the biggest and smallest share inside a course.
        over, gap = [], []
        bal_max = 0
        for course in sorted({mt.course for mt in term.meetings if mt.id in ctx.a}):
            units = [mt for mt in term.meetings if mt.course == course and mt.id in ctx.a]
            people = sorted({p for mt in units for p in ctx.a[mt.id]})
            total = sum(len(mt.sections) for mt in units)
            bal_max += total
            caps = teach_caps({**term.courses.get(course, {}), "pool": people})
            top = m.NewIntVar(0, total, f"largest share {course}")
            bottom = m.NewIntVar(0, total, f"smallest share {course}")
            for p in people:
                share = sum(len(mt.sections) * ctx.a[mt.id][p] for mt in units if p in ctx.a[mt.id])
                m.Add(share <= top)
                m.Add(share >= bottom)
                ex = m.NewIntVar(0, total, f"{p} over cap in {course}")
                m.Add(ex >= share - caps[p])
                over.append(ex)
            gap.append(top - bottom)
            # Hint (not a rule): a starting split that respects the caps, so the search begins balanced.
            if hint:
                continue
            given = dict.fromkeys(people, 0)
            for mt in sorted(units, key=lambda u: -len(u.sections)):
                who = max(ctx.a[mt.id], key=lambda p: (caps[p] - given[p], -given[p]))
                given[who] += len(mt.sections)
                for p, v in ctx.a[mt.id].items():
                    m.AddHint(v, p == who)
        # 4. professor day pattern: each professor's lectures all on MWF or all on TR, not mixed (soft only;
        #    a card rule such as "TR only" is a hard rule or a preference, both above this level).
        mixed = []
        lect: dict[str, list[tuple[Meeting, object]]] = {}
        for mt in term.meetings:
            if mt.component == "lecture":
                for who, lit in ctx.teachers(mt):
                    if who:
                        lect.setdefault(who, []).append((mt, lit))
        for who, mts in sorted(lect.items()):
            if len(mts) < 2:
                continue
            use_tr, use_mwf = m.NewBoolVar(f"{who} lectures on TR"), m.NewBoolVar(f"{who} lectures on MWF")
            for mt, lit in mts:
                f = ctx.on_tr(mt)
                if lit is True:
                    m.Add(use_tr >= f)
                    m.Add(use_mwf >= 1 - f)
                else:  # only if the solver gives this lecture to this person
                    m.Add(use_tr >= f + lit - 1)
                    m.Add(use_mwf >= lit - f)
            mx = m.NewBoolVar(f"{who} mixes MWF and TR")
            m.Add(mx >= use_tr + use_mwf - 1)
            mixed.append((who, mx))
        # Soft rules about one professor are "professor preferences"; the other soft rules are the department's.
        prof = {c["id"] for c in constraints if "instructor_id" in c.get("params", {})}
        pref = [(w, v) for w, v, cid in ctx.penalties if cid in prof]
        dept = [(w, v) for w, v, cid in ctx.penalties if cid not in prof]
        levels = {"gap": (sum(gap), bal_max), "balance": (sum(over), bal_max),
                  "same_time": (sum(spread), len(spread)), "days": (sum(days), day_max),
                  "mixed_days": (sum(v for _, v in mixed), len(mixed)),
                  "mwf_tr": (sum(v for _, v in ctx.day_balance), sum(n for n, _ in ctx.day_balance)),
                  "dept_soft": (sum(w * v for w, v in dept), sum(w for w, _ in dept)),
                  "preference": (sum(w * v for w, v in pref), sum(w for w, _ in pref)),
                  "fulltime": (sum(v for _, _, v in ctx.fulltime), sum(t for _, t, _ in ctx.fulltime)),
                  "blocks": (sum(w * v for w, v, _ in ctx.blocks), sum(w for w, _, _ in ctx.blocks)),
                  "overlap": (sum(w * v for w, v, _ in ctx.overlaps), sum(w for w, _, _ in ctx.overlaps)),
                  "forced": (sum(w * v for w, v, _ in ctx.forced), sum(w for w, _, _ in ctx.forced))}
        # Strict order in ONE objective: each level's unit weight is one more than the largest possible total
        # of everything below it (bounds from the data). Empty levels are skipped so the weights stay small.
        # The lower goals share ONE level with weights doubling in their order (strictly ordered weights for all
        # ten levels overflow 64-bit integers on a real term).
        low = [k for k in ORDER[mode] if k in _LOWER[:-2] and levels[k][1]]
        if low:
            lw = {k: 2 ** i for i, k in enumerate(low)}
            levels["lower"] = (sum(lw[k] * levels[k][0] for k in low), sum(lw[k] * levels[k][1] for k in low))
        seq = [("lower" if k == _LOWER[0] else k) for k in ORDER[mode] if k == _LOWER[0] or k not in _LOWER[:-2]]
        seq = [k for k in seq if k in levels and levels[k][1]]

        def stack(names: list[str]) -> tuple[dict[str, int], int]:
            w, under = {}, 0
            for name in names:  # "lower" takes the place of the lowest goal (pass 2 keeps preferences under it)
                w[name] = under + 1
                under += w[name] * levels[name][1]
            return w, under
        weights, under = stack(seq)
        ctx.dropped_levels = []
        while under > MAX_OBJECTIVE and len(seq) > 1:  # strict weights overflow 64 bits: drop the lowest goal
            ctx.dropped_levels.append(seq.pop(0))
            weights, under = stack(seq)
        terms = [weights[n] * levels[n][0] for n in seq]  # no "+=": it can grow a level's own expression in place
        obj = sum(terms)
        ctx.level_weights = weights
        ctx.level_exprs = {k: e for k, (e, b) in levels.items() if b and k != "lower"}
        if overlap_cap is not None and "overlap" in ctx.level_exprs:
            m.Add(ctx.level_exprs["overlap"] <= overlap_cap)
        if forced_cap is not None and "forced" in ctx.level_exprs:
            m.Add(ctx.level_exprs["forced"] <= forced_cap)
        if count_cap is not None and ctx.overlap_count:  # hard: never more overlaps (as counted per cohort)
            m.Add(sum(n * v for n, v in ctx.overlap_count) <= count_cap)
        ctx.cap_excess, ctx.day_gaps, ctx.mixed = over, days, mixed
        m.Minimize(obj)
    if hint:
        for mid, vs in ctx.x.items():
            for i, v in enumerate(vs):
                m.AddHint(v, hint["x"].get(mid) == i)
        for mid, d in ctx.a.items():
            for p, v in d.items():
                m.AddHint(v, hint["a"].get(mid) == p)
        for mid, v in ctx.e_lab.items():
            if mid in hint.get("e", {}):
                m.AddHint(v, hint["e"][mid])
    m.AddAssumptions(list(ctx.switch.values()))
    return ctx


def _run(ctx: _Ctx, time_limit: float, seed: int):
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = 8
    solver.parameters.random_seed = seed
    return solver, solver.Solve(ctx.model)


def _feasible(term: Term, constraints: list[dict], time_limit: float, seed: int) -> bool | None:
    ctx = _build(term, constraints, optimize=False)
    _, st = _run(ctx, time_limit, seed)
    if st == cp_model.INFEASIBLE:
        return False
    return True if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None


def minimal_conflict(term: Term, constraints: list[dict], time_limit: float = 20, seed: int = 1,
                     fixed: list[dict] = (), deadline: float | None = None) -> list[dict]:
    """Smallest set of `constraints` that is still impossible together (drop one at a time).
    `fixed` constraints are always kept and never blamed. Past `deadline` (perf_counter) it stops: the set
    is still impossible together, just maybe not the smallest."""
    keep = list(constraints)
    for con in list(constraints):
        left = time_limit if deadline is None else min(time_limit, deadline - time.perf_counter())
        if left <= 0:
            break
        trial = [k for k in keep if k is not con]
        if _feasible(term, list(fixed) + trial, left, seed) is False:
            keep = trial
    return keep


def _picked(ctx: _Ctx, solver) -> dict:
    """The solution as a hint for another pass: chosen option per meeting, chosen teacher per unit."""
    return {"x": {mid: next(i for i, v in enumerate(vs) if solver.BooleanValue(v)) for mid, vs in ctx.x.items()},
            "a": {mid: next(p for p, v in d.items() if solver.BooleanValue(v)) for mid, d in ctx.a.items()},
            "e": {mid: solver.BooleanValue(v) for mid, v in ctx.e_lab.items()}}


def _count(ctx: _Ctx, solver) -> int | None:
    return sum(n * int(solver.BooleanValue(v)) for n, v in ctx.overlap_count) if ctx.overlap_count else None


def solve(term_source, constraints: list[dict], time_limit: float = 60, seed: int = 1,
          mode: str = "students_profs", start: dict | None = None, pass1_share: float = 0.7) -> dict:
    """mode "students_profs" (B): one pass, preferences ranked below overlaps and full-timers first.
    mode "students" (A): pass 1 without professor preferences (half the time), then pass 2 keeps pass 1's
    overlap total and uses the remaining freedom for preferences (the rest of the time).
    start: another result's "_start" ({"hint", "overlap"}), e.g. B's in Compare: A's pass 1 begins from it and
    may not have more overlaps than it, so A is never worse than B on overlaps."""
    t0 = time.perf_counter()
    raw = term_source if isinstance(term_source, dict) else load_term(term_source).raw
    errors = check_term(raw) + check_constraints(constraints, raw)
    if mode not in MODES:
        errors.append(f"unknown solve mode {mode!r} (known: {', '.join(MODES)})")
    if errors:
        return {"status": "INVALID_INPUT", "errors": errors}
    constraints = resolve_auto(raw, constraints)  # max_parallel "auto" -> a number, recomputed every solve

    term = load_term(with_rule_settings(raw, [c for c in constraints if c["type"] != "unsupported"]))
    unsupported = [c for c in constraints if c["type"] == "unsupported"]
    active = [c for c in constraints if c["type"] != "unsupported"]

    passes = []
    hint0, fcap0 = (start or {}).get("hint"), None
    if any(c["type"] == "cohort_overlap" for c in active):
        ctx0 = _build(term, active, optimize=True, mode="forced_only", hint=hint0)
        solver0, st0 = _run(ctx0, time_limit * FORCED_SHARE, seed)
        ok0 = st0 in (cp_model.OPTIMAL, cp_model.FEASIBLE) and "forced" in ctx0.level_exprs
        if ok0:
            fcap0, hint0 = int(solver0.Value(ctx0.level_exprs["forced"])), _picked(ctx0, solver0)
        passes.append({"pass": 0, "goal": "fewest forced conflicts (a cohort section with no fitting section)",
                       "seconds": round(solver0.WallTime(), 2), "status": solver0.StatusName(st0), "forced": fcap0})
        time_limit = max(1.0, time_limit - solver0.WallTime())
    if mode == "students":
        ctx = _build(term, active, optimize=True, mode="students", hint=hint0, forced_cap=fcap0,
                     overlap_cap=(start or {}).get("overlap"), count_cap=(start or {}).get("overlap_count"))
        solver, st = _run(ctx, time_limit * pass1_share, seed)
        passes.append({"pass": 1, "goal": "fewest conflicts, preferences left out", "seconds": round(solver.WallTime(), 2),
                       "status": solver.StatusName(st), "started_from": "B's timetable" if start else None,
                       "overlap": int(solver.Value(ctx.level_exprs["overlap"]))
                       if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) and "overlap" in ctx.level_exprs else None})
        if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            cap = int(solver.Value(ctx.level_exprs["overlap"])) if "overlap" in ctx.level_exprs else None
            fcap = int(solver.Value(ctx.level_exprs["forced"])) if "forced" in ctx.level_exprs else None
            ctx2 = _build(term, active, optimize=True, mode="students_pass2", overlap_cap=cap, hint=_picked(ctx, solver),
                          count_cap=_count(ctx, solver), forced_cap=fcap)
            solver2, st2 = _run(ctx2, time_limit * (1 - pass1_share), seed)
            passes.append({"pass": 2, "goal": "preferences, conflict total kept at pass 1's", "overlap_cap": cap,
                           "seconds": round(solver2.WallTime(), 2), "status": solver2.StatusName(st2)})
            if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                ctx, solver, st = ctx2, solver2, (cp_model.OPTIMAL if st == cp_model.OPTIMAL and st2 == cp_model.OPTIMAL
                                                  else cp_model.FEASIBLE)
            else:
                st = cp_model.FEASIBLE  # pass 2 found nothing in time: keep pass 1's timetable
    else:
        ctx = _build(term, active, optimize=True, mode=mode, hint=hint0, forced_cap=fcap0)
        solver, st = _run(ctx, time_limit, seed)
        if passes:
            passes.append({"pass": 1, "goal": "the goals in order, forced conflicts kept at pass 0's",
                           "seconds": round(solver.WallTime(), 2), "status": solver.StatusName(st)})
    seconds = round(sum(p["seconds"] for p in passes) if passes else solver.WallTime(), 2)
    out: dict = {
        "term": term.name, "solve_mode": mode,
        "stats": {"sections": len(term.sections), "meetings": len(term.meetings), "constraints": len(active),
                  "variables": len(ctx.model.Proto().variables),
                  "cp_sat_rules": len(ctx.model.Proto().constraints),
                  "solve_seconds": seconds, "seed": seed},
        "unsupported": [{"id": c["id"], "source": c.get("source")} for c in unsupported],
    }
    if passes:
        out["passes"] = passes
    if getattr(ctx, "dropped_levels", None):
        out["dropped_goals"] = ctx.dropped_levels  # lowest tie-breakers left out: their weights would overflow

    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        tt, who = {}, {}
        for mt in term.meetings:
            k = next(k for k, v in enumerate(ctx.x[mt.id]) if solver.BooleanValue(v))
            tt[mt.id] = mt.options[k]
            who[mt.id] = next((p for p, lit in ctx.teachers(mt) if lit is True or solver.BooleanValue(lit)), None)
        out["assignment"] = who
        out["no_teacher"] = sorted({sid for mt in term.meetings if mt.needs_teacher for sid in mt.sections})
        out["status"] = "SOLVED" if st == cp_model.OPTIMAL else "SOLVED_TIME_LIMIT"
        # One row per meeting. For a one-part course the meeting id IS the section id (same rows as v1).
        out["timetable"] = [{"section": mt.id, "meeting": mt.id, "sections": mt.sections, "course": mt.course,
                             "also": term.courses[mt.course].get("also", []), "component": mt.component,
                             "part": mt.name, "instructor": who[mt.id], "no_teacher": mt.needs_teacher,
                             "chosen": mt.id in ctx.a or bool(mt.follows), "time": tt[mt.id].label(),
                             "days": tt[mt.id].days, "start": tt[mt.id].start, "end": tt[mt.id].end,
                             "e_classroom": mt.id in ctx.e_lab and solver.BooleanValue(ctx.e_lab[mt.id]),
                             "fixed": mt.fixed}
                            for mt in term.meetings]
        unmet = {}
        for w, v, cid in ctx.penalties:
            if solver.BooleanValue(v):
                unmet[cid] = unmet.get(cid, 0) + 1
        out["soft_unmet"] = unmet  # soft constraint id -> how many sections break it
        if ctx.overlaps:
            hit = [(w, v) for w, v, _ in ctx.overlaps if solver.BooleanValue(v)]
            out["cohort_overlap"] = {"pairs": len(hit), "cost": round(sum(w for w, _ in hit) / 10, 1)}
        if ctx.fulltime:
            out["fulltime_short"] = {who_: int(solver.Value(v)) for who_, _, v in ctx.fulltime if solver.Value(v)}
        if ctx.day_balance:
            out["mwf_tr_excess"] = sum(int(solver.Value(v)) for _, v in ctx.day_balance)
        if getattr(ctx, "level_exprs", None):
            out["goals"] = {k: int(solver.Value(e)) for k, e in ctx.level_exprs.items()}
        # a starting point for another solve (Compare: B -> A); in memory only, never stored
        out["_start"] = {"hint": _picked(ctx, solver), "overlap": (out.get("goals") or {}).get("overlap"),
                         "overlap_count": _count(ctx, solver)}
        if getattr(ctx, "cap_excess", None) is not None:
            out["over_cap"] = sum(solver.Value(v) for v in ctx.cap_excess)  # sections above someone's soft cap
            out["day_gap"] = sum(solver.Value(v) for v in ctx.day_gaps)    # sum of (busiest - quietest day)
            out["mixed_days"] = sorted(w for w, v in ctx.mixed if solver.Value(v))  # lectures on MWF and TR
        out["check"] = checker.check(term, active, tt, who)
    elif st == cp_model.INFEASIBLE:
        out["status"] = "NO_SOLUTION"
        conflict = minimal_conflict(term, active, seed=seed)
        out["conflict"] = [{"id": c["id"], "type": c["type"], "params": c["params"],
                            "source": c.get("source")} for c in conflict]
        if not conflict:
            out["conflict_note"] = ("impossible even with no department constraints: the built-in rule "
                                    "(no instructor in two places at once) cannot be met with this offering")
    else:
        out["status"] = "UNKNOWN"
        out["note"] = "time limit reached before any timetable was found; try a longer limit"
    out["stats"]["total_seconds"] = round(time.perf_counter() - t0, 2)
    return out


def without_professor_preferences(constraints: list[dict]) -> list[dict]:
    """Mode A ignores professor preferences: soft rules about one professor (from the professor cards) are left
    out of both passes. Their hard rules (days, slots, blocked, load, counts) and every other rule stay."""
    return [c for c in constraints if c.get("hard", True) or "instructor_id" not in c.get("params", {})]


# ---------------------------------------------------------------- preferences-first mode


def _as_hard(c: dict) -> dict:
    h = {k: v for k, v in c.items() if k != "weight"}
    h["hard"] = True
    return h


CLASH_SEARCH_SECONDS = 60  # "finding which preferences clash" has its own budget, then it reports what it found


def solve_preferences_first(term_source, constraints: list[dict], relaxed: list[str] = (),
                            time_limit: float = 60, seed: int = 1, max_clashes: int = 5,
                            mode: str = "students_profs", professors_only: bool = False,
                            clash_budget: float = CLASH_SEARCH_SECONDS, on_step: Callable[[str, str, float], None] | None = None) -> dict:
    """Try to meet EVERY preference. Only if that is impossible, say which preferences clash.

    1. Every soft constraint (preference) is treated as a hard rule, except the ids in
       `relaxed`, which stay soft (still tried, may be broken).
    2. Possible -> normal result, every non-relaxed preference met.
    3. Impossible because of the real hard rules -> NO_SOLUTION (same as solve()).
    4. Impossible only because of preferences -> PREFERENCES_CLASH with:
       - clashes: groups of preferences that cannot all hold together
       - fixes: for each preference in a clash, whether relaxing it alone removes that clash
       Nothing is relaxed automatically: the department (or the agent, for approval) picks.
    """
    raw = term_source if isinstance(term_source, dict) else load_term(term_source).raw
    errors = check_term(raw) + check_constraints(constraints, raw)
    unknown = [r for r in relaxed if r not in {c.get("id") for c in constraints}]
    errors += [f"--relax: no constraint with id {r!r}" for r in unknown]
    if errors:
        return {"status": "INVALID_INPUT", "errors": errors}
    constraints = resolve_auto(raw, constraints)  # max_parallel "auto" -> a number, recomputed every solve

    # soft-only types (department defaults such as day balance) can't be made hard: they stay preferences
    prefs = [c for c in constraints if c["type"] not in ("unsupported", "cohort_overlap", *SOFT_ONLY) and not c.get("hard", True)
             and c["id"] not in relaxed and (not professors_only or "instructor_id" in c.get("params", {}))]
    hardened = [_as_hard(c) if c in prefs else c for c in constraints]
    res = solve(raw, hardened, time_limit, seed, mode=mode)
    res.pop("_start", None)
    res["mode"] = "preferences_first"
    res["preferences_tried_as_hard"] = [c["id"] for c in prefs]
    res["relaxed"] = list(relaxed)
    if res["status"] != "NO_SOLUTION":
        return res

    term = load_term(with_rule_settings(raw, [c for c in constraints if c["type"] != "unsupported"]))
    hard = [c for c in constraints if c["type"] != "unsupported" and c.get("hard", True)]
    pref_ids = {c["id"] for c in prefs}
    if not any(c["id"] in pref_ids for c in res["conflict"]):
        return res  # the real hard rules clash; preferences are not the problem

    # Collect independent groups of clashing preferences: its own budget (clash_budget seconds), then partial.
    if on_step:
        on_step("clashes", "start", clash_budget)
    deadline = time.perf_counter() + clash_budget

    def left() -> float:
        return min(time_limit, deadline - time.perf_counter())
    still_relaxed_soft = [c for c in constraints if c.get("id") in relaxed]
    fixed = hard + still_relaxed_soft
    remaining = [_as_hard(c) for c in prefs]
    clashes, partial = [], False
    while remaining and len(clashes) < max_clashes:
        if left() <= 0:
            partial = True
            break
        if _feasible(term, fixed + remaining, left(), seed) is not False:
            break
        group = minimal_conflict(term, remaining, time_limit, seed, fixed=fixed, deadline=deadline)
        if not group:
            break
        # Relaxing any one member removes THIS clash (the group is minimal). Also say whether
        # relaxing it alone makes every other preference fit, so the cheapest fix is visible.
        all_prefs = [_as_hard(c) for c in prefs]
        fixes = []
        for p in group:
            rest = [q for q in all_prefs if q["id"] != p["id"]]
            fits = _feasible(term, fixed + rest, left(), seed) is True if left() > 0 else None
            partial = partial or fits is None
            fixes.append({"relax": p["id"], "then_everything_else_fits": fits})
        original = {c["id"]: c for c in prefs}
        clashes.append({"preferences": [{"id": p["id"], "type": p["type"], "params": p["params"],
                                         "source": p.get("source"), "weight": original[p["id"]].get("weight")}
                                        for p in group],
                        "fixes": fixes})
        ids = {p["id"] for p in group}
        remaining = [r for r in remaining if r["id"] not in ids]
    partial = partial or (bool(remaining) and len(clashes) < max_clashes and left() <= 0)
    if on_step:
        on_step("clashes", "end", clash_budget)
    return {"status": "PREFERENCES_CLASH", "mode": "preferences_first", "term": term.name,
            "relaxed": list(relaxed), "clashes": clashes, "clash_search_partial": partial,
            "clash_search_seconds": clash_budget,
            "next_step": "pick a preference to relax in each clash and run again with --relax ID "
                         "(or run with --mode weights for an automatic compromise)"}

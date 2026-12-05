"""Evaluation harness: build a held-out term the way the app would, solve it with Tessera, and score Tessera's
timetable and the department's real one with the SAME code.

Two tasks (see eval/README.md):
- "times": the department's own sections and lecturers are kept; Tessera only chooses the times.
- "full":  the structure comes from last year's same term, section counts from the term's projections,
           lecturers from history (last year's pools + the history baseline); Tessera chooses lecturers and times.

Scoring (both schedules, same functions):
- hard rules: the independent checker (core/checker.py);
- cohorts: core/planning.cohort_report (clash-free combinations, students without a clash-free week, overlaps,
  expected students in a clash);
- preferences and department time rules: core/translate.TIME_FILTERS, the solver's own definitions;
- MWF/TR split, lectures after 17:00, EECE 210 lecture ends, loads: from the timetable rows.
Real data is read from paths given on the command line; nothing real is stored in this folder.
"""

from __future__ import annotations

import copy
import re
import csv
import sys
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path


def app_dir() -> Path:
    """The app folder (with core/solve.py): prototype/tessera_core now, the repository root after the move."""
    here = Path(__file__).resolve().parent.parent
    for p in (here / "prototype" / "tessera_core", here):
        if (p / "core" / "solve.py").is_file():
            return p
    raise SystemExit("cannot find the app (core/solve.py)")


APP = app_dir()
sys.path.insert(0, str(APP))

from api.cards import _approve  # noqa: E402
from api.defaults import employment_map, seed_defaults, targets  # noqa: E402
from api.planning import apply_counts, make_cohort_rules  # noqa: E402
from api.workspace import approved, core_rule, empty, normalize_offering, term_raw  # noqa: E402
from core import checker  # noqa: E402
from core.planning import cohort_report, empty_plan  # noqa: E402
from core.registrar import _hm, _kind, _min, import_registrar  # noqa: E402
from core.solve import solve  # noqa: E402
from core.term import TimeOption, load_term, to_hhmm  # noqa: E402
from core.translate import TIME_FILTERS, course_number  # noqa: E402
from db.readers.planning_workbook import read as read_workbook  # noqa: E402
from scripts.load_baseline import apply as apply_baseline  # noqa: E402

DAYS = "MTWRF"


# ----------------------------------------------------------------------------------------------- inputs

def plan_from_workbook(path: Path, season: str) -> dict:
    """The department's planning workbook -> the app's planning dict (projections, core plan, other demand).
    Courses that are not EECE (FEAA, INDE) are outside our schedule: the EECE export has no times for them."""
    p = read_workbook(path.read_bytes(), season)
    plan = empty_plan()
    for x in p["projection"]:
        plan["projections"].setdefault(x["cohort"], {})[x["program"]] = x["students"]
    for x in p["core_plan"]:
        if x["season"] == season:
            plan["core_plan"].setdefault(f"{x['program']} {x['cohort']}", []).append(x["course_code"])
    for x in p["other_demand"]:
        if x.get("students") and x.get("department"):
            d = plan["other_demand"].setdefault(x["course_code"], {})
            d[x["department"]] = d.get(x["department"], 0) + x["students"]
    plan["outside"] = sorted({c for cs in plan["core_plan"].values() for c in cs if not c.startswith("EECE")})
    return plan


def faculty_rows(path: Path | None) -> list[dict]:
    """The faculty list (Last Name, First Name, Rank) for full-time / part-time; empty without the file."""
    if not path:
        return []
    from openpyxl import load_workbook
    ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = [[str(c or "").strip() for c in r] for r in ws.iter_rows(values_only=True)]
    head = next(i for i, r in enumerate(rows) if any(c.lower().startswith("last") for c in r))
    h = [c.lower() for c in rows[head]]
    col = lambda *k: next(i for i, c in enumerate(h) if any(c.startswith(x) for x in k))  # noqa: E731
    li, fi, ri = col("last"), col("first"), col("rank")
    return [{"last": r[li], "first": r[fi], "rank": r[ri]} for r in rows[head + 1:] if r[li]]


def build(task: str, target_csv: Path, previous_csv: Path, plan: dict, baseline: dict | None,
          faculty: list[dict]) -> dict:
    """The term's workspace as the app would hold it before solving."""
    src = target_csv if task == "times" else previous_csv
    import core.registrar as reg
    own = reg.OWN_PARTS
    if task == "times":
        # The term as the department actually ran it: EECE 210's sections in pairs sharing one lecture. The
        # Dec 3 decision (each 210 section its own 36-seat lecture) is for planning new terms: the full task.
        reg.OWN_PARTS = set()
    try:
        raw, _ = import_registrar(src.read_text(encoding="utf-8-sig"), pools=(task == "full"))
    finally:
        reg.OWN_PARTS = own
    ws = empty()
    ws.update(term_name=f"{raw['term']} ({task})", slot_kinds=raw["slot_kinds"], people=raw["people"],
              courses=raw["courses"], instructors=raw["instructors"], planning=copy.deepcopy(plan), faculty=faculty)
    if task == "full":
        ws["instructors"] = sorted({p for c in ws["courses"] for p in c.get("pool", [])} | set(ws["instructors"]))
    normalize_offering(ws)
    if task == "full":
        apply_counts(ws)  # section counts from the projections, as the Planning tab's Apply does
    seed_defaults(ws)
    make_cohort_rules(ws)
    if baseline:
        apply_baseline(ws, baseline)
        for name, card in list((ws.get("cards") or {}).items()):  # a person approves the proposals
            if card.get("baseline"):
                _approve(ws, name)
    return ws


FIX_LAB_END = ("lab_end limited to courses below 500, like lecture_end: graduate labs (e.g. EECE 661, "
               "17:00-19:45) have only evening slots, so the default as seeded makes the term impossible")


FIX_LATE_PART = ("undergraduate lab parts that kept only last year's starts, all ending after 18:15 (e.g. EECE 433's "
                 "16:00-18:45 lab in Spring 2025-26), get the slot kind's usual starts: last year's structure "
                 "conflicts with the department's own 'labs end by 18:15' default (found by Tessera: NO_SOLUTION "
                 "with that default as the whole conflict)")


def apply_fix(ws: dict) -> str:
    """The fix a person applies after the first attempt fails on the lab_end default (same for both schedules)."""
    for r in ws["rules"]:
        if r.get("default_key") == "lab_end":
            r["params"] = {**r["params"], "below_number": 500}
    return FIX_LAB_END


def free_late_parts(ws: dict) -> list[str]:
    """The second fix, needed only when last year's structure is copied (the "full" task): a lab part whose kept
    starts all end after 18:15 gets its slot kind's starts back, as a person would on the Courses tab."""
    freed = []
    for c in ws["courses"]:
        if course_number(c["id"]) >= 500:
            continue
        for comp in c.get("components") or []:
            if comp.get("kind") != "lab" or not comp.get("starts"):
                continue
            mins = max(ws["slot_kinds"][k]["minutes"] for k in comp["slot_kinds"] if k in ws["slot_kinds"])
            if all(int(x[:2]) * 60 + int(x[3:]) + mins > 18 * 60 + 15 for x in comp["starts"]):
                del comp["starts"]
                freed.append(f"{c['id']} {comp['name']}")
    return freed


def solve_inputs(ws: dict) -> tuple[dict, list[dict]]:
    """Exactly what the app hands the solver (api/routes._inputs, without the HTTP layer)."""
    from api.defaults import applies
    offered = {c["id"] for c in ws["courses"]}
    tg, _ = targets(ws)
    rules = []
    for r in approved(ws):
        if not applies(r, offered):
            continue
        c = core_rule(r)
        if c["type"] == "fulltime_first":
            c = {**c, "params": {"targets": {n: t for n, t in tg.items() if t}}}
        rules.append(c)
    return copy.deepcopy(term_raw(ws)), rules


# ----------------------------------------------------------------------------------------------- the department

def department_result(ws: dict, target_csv: Path, rules: list[dict]) -> dict:
    """The department's real timetable as a result in the solver's format: every meeting at its real time,
    taught by its real lecturer. Only valid for the "times" task (same sections as the export)."""
    term = load_term(term_raw(ws))
    rows = [r for r in csv.DictReader(open(target_csv, encoding="utf-8-sig")) if r["start"].strip()]
    by_sec = defaultdict(list)
    for r in rows:
        by_sec[f"{r['course'].strip()}-{r['section'].strip()}"].append(r)
    real: dict[str, list[tuple[str, str, str, str]]] = {}
    for sid, rs in by_sec.items():
        joined = defaultdict(set)
        for r in rs:
            joined[(_hm(r["start"].strip()), _hm(r["end"].strip()))] |= set(r["days"].strip())
        real[sid] = []
        for (a, b), d in joined.items():
            days = "".join(x for x in DAYS if x in d)
            kind = "lab" if sid.split("-")[0].endswith("L") else _kind(rs[0]["schedule_type"], days,
                                                                      _min(b) - _min(a), len(joined) == 1, a)
            real[sid].append((kind, days, a, b))
    tt, who, missing = {}, {}, []
    for m in term.meetings:
        hit = None
        for sid in m.sections:
            options = [sid] + [f"{a}-{sid.rsplit('-', 1)[1]}" for a, c in term.aliases.items() if c == m.course]
            hit = next((x for alt in options for x in real.get(alt, []) if x[0] == m.component), None)
            if hit:
                break
        if not hit:
            missing.append(m.id)
            continue
        _, days, a, b = hit
        tt[m.id] = next((o for o in m.options if o.days == days and o.start == _min(a)), None) or \
            TimeOption(days, _min(a), _min(b))
        who[m.id] = m.instructor
    if missing:
        raise SystemExit(f"{len(missing)} meetings have no real time: {missing[:5]}")
    timetable = [{"section": m.id, "meeting": m.id, "sections": m.sections, "course": m.course,
                  "also": term.courses[m.course].get("also", []), "component": m.component, "part": m.name,
                  "instructor": who[m.id], "no_teacher": m.needs_teacher, "chosen": True, "time": tt[m.id].label(),
                  "days": tt[m.id].days, "start": tt[m.id].start, "end": tt[m.id].end, "e_classroom": False,
                  "fixed": m.fixed} for m in term.meetings]
    return {"status": "DEPARTMENT", "timetable": timetable, "assignment": who,
            "check": checker.check(term, rules, tt, who), "rules_used": [r["id"] for r in rules],
            "stats": {"total_seconds": None}}


# ----------------------------------------------------------------------------------------------- scoring

def score(ws: dict, res: dict, rules: list[dict]) -> dict:
    """The same numbers for any result: Tessera's or the department's."""
    out = {"status": res["status"], "seconds": (res.get("stats") or {}).get("total_seconds")}
    rows = res.get("timetable") or []
    if not rows:
        return out
    check = res.get("check") or {}
    out["checker_passed"] = check.get("passed")
    out["hard_violations"] = len(check.get("problems") or [])
    out["hard_violation_examples"] = (check.get("problems") or [])[:5]
    plan, offered = ws.get("planning") or {}, {c["id"] for c in ws["courses"]}
    rep = cohort_report(rows, plan, offered) if plan.get("core_plan") else []
    out["cohorts"] = len(rep)
    out["cohorts_clash_free"] = sum(1 for c in rep if c["ok"])
    out["cohorts_with_a_problem"] = sorted(c["cohort"] for c in rep if not c["ok"])
    # the app's headline (Solve tab, A/B comparison): students whose cohort has no clash-free week
    out["students_without_a_clash_free_week"] = sum(c["students_without_week"] for c in rep)
    out["overlapping_section_pairs"] = sum(c["overlaps"] for c in rep)
    out["expected_students_in_a_clash"] = round(sum(c["overlap_cost"] for c in rep), 1)

    # rules checked with the solver's own time filters, on each meeting's real teacher and time
    term = load_term(term_raw(ws))
    meetings = {m.id: m for m in term.meetings}
    placed = []
    for r in rows:
        m = meetings[r["meeting"]]
        placed.append((replace(m, instructor=r["instructor"]), TimeOption(r["days"], r["start"], r["end"])))
    by_id = {r["id"]: r for r in ws["rules"]}

    def broken(rule: dict) -> int:
        f = TIME_FILTERS.get(rule["type"])
        return sum(1 for m, o in placed if f and not f(rule["params"], m, o)) if f else 0

    prefs = [r for r in rules if by_id.get(r["id"], {}).get("origin") == "card" and r["type"] in TIME_FILTERS]
    soft = [r for r in prefs if not r.get("hard", True)]
    out["preferences"] = len(soft)
    out["preferences_met"] = sum(1 for r in soft if broken(r) == 0)
    out["hard_card_rules_broken"] = sum(1 for r in prefs if r.get("hard", True) and broken(r))
    dept = [r for r in rules if by_id.get(r["id"], {}).get("origin") == "defaults" and r["type"] in TIME_FILTERS]
    out["department_time_rules_broken"] = {by_id[r["id"]].get("default_key", r["id"]): broken(r)
                                           for r in dept if broken(r)}

    lect = [r for r in rows if r["component"] == "lecture"]
    tr = sum(1 for r in lect if set(r["days"]) <= set("TR"))
    out["lectures"] = len(lect)
    out["mwf_share_pct"] = round(100 * (len(lect) - tr) / len(lect)) if lect else None
    out["undergrad_lectures_ending_after_17"] = sum(1 for r in lect if r["end"] > 17 * 60
                                                    and (course_number(r["course"]) or 0) < 500)
    ends: dict[str, int] = {}
    for r in lect:
        if r["course"] == "EECE 210":
            ends[to_hhmm(r["end"])] = ends.get(to_hhmm(r["end"]), 0) + 1
    out["eece210_lecture_ends"] = dict(sorted(ends.items()))

    load: dict[str, int] = defaultdict(int)
    for r in rows:
        if r.get("instructor") and r["component"] in ("lecture",) or (r.get("instructor") and r["course"].endswith("L")):
            load[r["instructor"]] += 1
    emp = employment_map(ws)
    tg, est = targets(ws)
    out["lecturers"] = len(load)
    out["sections_by_employment"] = {k: sum(n for p, n in load.items() if (emp.get(p) or "unknown") == k)
                                     for k in ("Full-time", "Part-time", "unknown")}
    out["fulltimers_below_target"] = sorted(n for n, t in tg.items() if load.get(n, 0) < t)
    out["targets_estimated"] = len(est)
    out["no_teacher"] = len(res.get("no_teacher") or [])
    return out


def run_tessera(ws: dict, mode: str, limit: float, seed: int) -> tuple[dict, list[dict], float]:
    term, rules = solve_inputs(ws)
    t0 = time.perf_counter()
    res = solve(term, rules, time_limit=limit, seed=seed, mode=mode)
    return res, rules, round(time.perf_counter() - t0, 2)


# ----------------------------------------------------------------------------------------------- the runs

PUBLIC = ("status", "seconds", "checker_passed", "hard_violations", "cohorts", "cohorts_clash_free",
          "students_without_a_clash_free_week",
          "overlapping_section_pairs", "expected_students_in_a_clash", "preferences", "preferences_met",
          "hard_card_rules_broken", "department_time_rules_broken", "lectures", "mwf_share_pct",
          "undergrad_lectures_ending_after_17", "eece210_lecture_ends", "lecturers", "no_teacher")
SOLVED = ("SOLVED", "SOLVED_TIME_LIMIT")


def public(s: dict) -> dict:
    """Totals only: no names, no section ids. This is all that may go into reports/ (the repository is public)."""
    return {k: s.get(k) for k in PUBLIC}


def sha(path: Path | None) -> str | None:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path else None


def machine() -> dict:
    """The conditions every timing was measured under: system, processor, cores, Python, the solver's threads."""
    import os
    import platform
    cpu = platform.processor() or ""
    try:  # Linux names the processor in /proc/cpuinfo; platform.processor() is often empty there
        cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), cpu)
    except OSError:
        pass
    m = re.search(r"num_workers\s*=\s*(\d+)", (APP / "core" / "solve.py").read_text(encoding="utf-8"))
    return {"system": f"{platform.system()} {platform.release()}", "processor": cpu or "unknown",
            "cores": os.cpu_count(), "python": platform.python_version(),
            "solver_threads": int(m.group(1)) if m else None}


def machine() -> dict:
    """The conditions every number was measured under: system, processor, cores, solver threads, versions."""
    import os
    import platform
    try:
        threads = int(re.search(r"num_workers\s*=\s*(\d+)", (APP / "core" / "solve.py").read_text()).group(1))
    except (OSError, AttributeError):
        threads = None
    try:
        from importlib.metadata import version
        ortools = version("ortools")
    except Exception:  # noqa: BLE001
        ortools = None
    return {"system": f"{platform.system()} {platform.release()}", "processor": platform.processor() or platform.machine(),
            "cores": os.cpu_count(), "solver_threads": threads, "python": platform.python_version(), "ortools": ortools}


def commit() -> str:
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(APP), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        dirty = subprocess.run(["git", "-C", str(APP), "status", "--porcelain"], capture_output=True, text=True)
        return out.stdout.strip() + ("+uncommitted" if dirty.stdout.strip() else "")
    except OSError:
        return "unknown"


# The final case, declared in eval/README.md ("Final case") on 2026-12-04, before any run on it. It is run once, at
# the end, on a committed version, with --final; every other run of it is refused.
FINAL_CASES = ("Spring 2025-26",)


def term_key(label: str) -> tuple[int, int]:
    """'Fall 2024-25' -> (2024, 0), 'Spring 2024-25' -> (2024, 1): the order terms happen in."""
    import re
    m = re.fullmatch(r"\s*(Fall|Spring|Summer)\s+(\d{4})-\d{2}\s*", label)
    if not m:
        raise SystemExit(f"cannot read the term {label!r} (expected e.g. 'Spring 2025-26')")
    return int(m.group(2)), ("Fall", "Spring", "Summer").index(m.group(1))


def check_case(term: str, baseline: dict | None, final: bool, version: str) -> None:
    """Refuse a run that could leak the answer or spend the final case early."""
    if baseline:
        if term not in (baseline.get("held_out") or []):
            raise SystemExit(f"the baseline was not built with {term!r} held out: refusing (no leakage)")
        later = [t for t in baseline.get("terms") or [] if term_key(t) >= term_key(term)]
        if later:
            raise SystemExit(f"the baseline uses {later}, not earlier than {term!r}: refusing (no future data)")
    if term in FINAL_CASES and not final:
        raise SystemExit(f"{term!r} is the declared final case: it is run once, at the end, with --final")
    if final and term not in FINAL_CASES:
        raise SystemExit(f"--final is only for the declared final case(s): {FINAL_CASES}")
    if final and (version.endswith("+uncommitted") or version == "unknown"):
        raise SystemExit("the final run needs a committed version (no uncommitted changes), so it can be reproduced")


def evaluate(a) -> dict:
    plan = plan_from_workbook(a.workbook, a.season)
    baseline = __import__("json").loads(a.baseline.read_text(encoding="utf-8")) if a.baseline else None
    check_case(a.term_label, baseline, a.final, commit())
    faculty = faculty_rows(a.faculty)
    runs, private, freed = [], [], {}
    # the department's real timetable, scored once with the same code (only defined for the "times" build)
    ws = build("times", a.target, a.previous, plan, baseline, faculty)
    fix = apply_fix(ws)
    _, rules = solve_inputs(ws)
    dep = score(ws, department_result(ws, a.target, rules), rules)
    private.append({"who": "department", **dep})
    for task in a.tasks:
        for mode in a.modes:
            for limit in a.limits:
                for seed in a.seeds:
                    w = build(task, a.target, a.previous, plan, baseline, faculty)
                    apply_fix(w)
                    if task == "full":
                        freed[task] = free_late_parts(w)
                    res, rules, secs = run_tessera(w, mode, limit, seed)
                    s = score(w, res, rules) if res.get("timetable") else {"status": res["status"], "seconds": secs}
                    s["seconds"] = secs
                    runs.append({"task": task, "mode": mode, "limit": limit, "seed": seed, **public(s)})
                    private.append({"task": task, "mode": mode, "limit": limit, "seed": seed, **s})
                    print(f"{task:5} {mode:14} limit={limit:<5} seed={seed} {s['status']:17} {secs:7.1f}s "
                          f"overlaps={s.get('overlapping_section_pairs')} prefs={s.get('preferences_met')}/"
                          f"{s.get('preferences')}", flush=True)
    return {"term": a.term_label, "season": a.season, "commit": commit(), "final": a.final, "machine": machine(), "machine": machine(),
            "inputs": {"target": [a.target.name, sha(a.target)], "previous": [a.previous.name, sha(a.previous)],
                       "workbook": [a.workbook.name, sha(a.workbook)],
                       "baseline": [a.baseline.name, sha(a.baseline)] if a.baseline else None,
                       "baseline_terms": (baseline or {}).get("terms"), "held_out": (baseline or {}).get("held_out"),
                       "faculty": [a.faculty.name, sha(a.faculty)] if a.faculty else None},
            "fix_applied_to_both": fix, "fix_full_task_only": FIX_LATE_PART, "freed_parts": freed, "department": public(dep), "runs": runs, "private": private}


def main(argv=None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Score Tessera and the department's real timetable on a held-out term.")
    ap.add_argument("--term-label", required=True, help='e.g. "Spring 2026-27" (must be held out of the baseline)')
    ap.add_argument("--season", required=True, choices=("fall", "spring"))
    ap.add_argument("--target", type=Path, required=True, help="registrar export of the held-out term")
    ap.add_argument("--previous", type=Path, required=True, help="registrar export of last year's same term")
    ap.add_argument("--workbook", type=Path, required=True, help="the department's planning workbook")
    ap.add_argument("--baseline", type=Path, help="card_baseline.json built with this term held out")
    ap.add_argument("--faculty", type=Path, help="faculty list (full-time / part-time); optional")
    ap.add_argument("--tasks", nargs="+", default=["times", "full"], choices=("times", "full"))
    ap.add_argument("--modes", nargs="+", default=["students", "students_profs"])
    ap.add_argument("--limits", nargs="+", type=float, default=[120])
    ap.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3])
    ap.add_argument("--final", action="store_true", help="the one run of the declared final case (eval/README.md)")
    ap.add_argument("--private-out", type=Path, required=True, help="full scores (with names): OUTSIDE the repo")
    ap.add_argument("--public-out", type=Path, required=True, help="totals only, safe to commit (reports/...)")
    a = ap.parse_args(argv)
    repo = next((p for p in (APP, *APP.parents) if (p / ".git").exists()), APP)
    if repo == a.private_out.resolve() or repo in a.private_out.resolve().parents:
        raise SystemExit("--private-out must be outside the repository (it holds real names)")
    out = evaluate(a)
    a.private_out.parent.mkdir(parents=True, exist_ok=True)
    a.private_out.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    pub = {k: v for k, v in out.items() if k != "private"}
    pub["command"] = "python eval/harness.py " + " ".join(argv if argv is not None else sys.argv[1:])
    pub["command"] = pub["command"].replace(str(Path.home()), "~")
    a.public_out.parent.mkdir(parents=True, exist_ok=True)
    a.public_out.write_text(json.dumps(pub, indent=1, default=str), encoding="utf-8")
    print(f"public totals: {a.public_out}\nprivate scores: {a.private_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

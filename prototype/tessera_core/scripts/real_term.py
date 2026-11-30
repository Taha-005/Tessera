"""Scale test on the REAL term (data/real/, never committed): import the registrar export, drop
all times, solve, and report status, time, model size and checker result.

  python scripts/real_term.py [fall|spring] [--groups data/real/no_clash_groups.csv]
                              [--mode every_section|at_least_one] [--time 60] [--explain]

--groups reads the "take together" file (Nov 20 analysis) and runs two passes:
  1. CONFIRMED groups (E1/E2) as hard no_clash_group rules;
  2. CONFIRMED + each PROPOSED group (E3/E4), to report which proposed groups cannot hold.
Rules for the file: only rows of this term's season; course sets repeated across catalogue years are
one group; courses not offered this term are dropped from the group and listed; groups left with fewer
than 2 EECE courses are skipped (external_fixed / open_slots are out of scope).
--explain shows a failure the way the UI would (needs the LLM; names are hidden as P01...).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.registrar import import_registrar  # noqa: E402
from core.registrar import read_groups as core_read_groups  # noqa: E402
from core.solve import solve  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent / "data" / "real"


def read_groups(path: Path, season: str, known: set[str], mode: str) -> tuple[list[dict], list[dict], list[str]]:
    """-> (confirmed constraints, proposed constraints, report lines). Same reader as the app."""
    groups, notes = core_read_groups(path.read_text(encoding="utf-8-sig"), season, known, mode)
    strip = lambda g: {k: v for k, v in g.items() if k != "basis"}  # noqa: E731
    return ([strip(g) for g in groups if g["basis"] == "CONFIRMED"],
            [strip(g) for g in groups if g["basis"] == "PROPOSED"], notes)


def run(raw, cons, limit, label):
    res = solve(raw, cons, time_limit=limit)
    s = res.get("stats", {})
    chk = res.get("check")
    print(f"\n[{label}] status: {res['status']}  solve {s.get('solve_seconds')}s, total {s.get('total_seconds')}s"
          + (f", {len(res['no_teacher'])} sections without a teacher" if res.get("no_teacher") else ""))
    if res.get("assignment"):
        chosen = [r for r in res["timetable"] if r.get("chosen")]
        print(f"  teacher chosen by the solver for {len(chosen)} teaching units")
    print(f"  model: {s.get('sections')} sections, {s.get('meetings')} meetings, {s.get('constraints')} rules -> "
          f"{s.get('variables')} variables, {s.get('cp_sat_rules')} CP-SAT rules")
    if chk:
        print(f"  checker: {'PASS' if chk['passed'] else 'FAIL'} ({len(chk['problems'])} problems)")
        for p in chk["problems"][:10]:
            print("   -", p)
    if res["status"] == "NO_SOLUTION":
        print("  conflict:", [c["id"] for c in res["conflict"]], res.get("conflict_note", ""))
    if res["status"] == "INVALID_INPUT":
        print("  errors:", res["errors"][:10])
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("term", nargs="?", default="fall")
    ap.add_argument("--groups")
    ap.add_argument("--mode", default="every_section")
    ap.add_argument("--time", type=float, default=60)
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("--pools", action="store_true", help="last year's teachers as pools; the solver picks who")
    a = ap.parse_args()

    raw, rep = import_registrar((ROOT / f"eece_{a.term}_2026-27.csv").read_text(encoding="utf-8-sig"), pools=a.pools)
    print(f"import: {rep['courses']} courses, {rep['sections']} sections")
    if a.pools:
        sizes = [len(c.get("pool", [])) for c in raw["courses"]]
        print(f"pools: {sum(1 for n in sizes if n > 1)} courses with 2+ people, {sum(1 for n in sizes if n == 1)} with one, "
              f"{sum(1 for n in sizes if n == 0)} empty (lab-only = TA)")
    if not a.groups:
        run(raw, [], a.time, "built-in rules only")
        return
    known = {c["id"] for c in raw["courses"]} | {x for c in raw["courses"] for x in c.get("also", [])}
    confirmed, proposed, notes = read_groups(Path(a.groups), a.term, known, a.mode)
    print(f"groups ({a.term}, mode {a.mode}): {len(confirmed)} CONFIRMED, {len(proposed)} PROPOSED")
    for c in confirmed + proposed:
        print(f"  {c['id']}: {', '.join(c['params']['course_ids'])}   <- {c['source']}")
    for n in notes:
        print("  note:", n)

    res = run(raw, confirmed, a.time, "pass 1: CONFIRMED groups, hard")
    if res["status"] == "NO_SOLUTION" and a.explain:
        explain_like_ui(res, raw, confirmed)
    for p in proposed:
        r = run(raw, confirmed + [p], a.time, f"pass 2: CONFIRMED + {p['id']}")
        print(f"  => {p['id']} {'CAN hold' if r['status'].startswith('SOLVED') else 'CANNOT hold'} "
              f"with the confirmed groups")
    if len(proposed) > 1:
        run(raw, confirmed + proposed, a.time, "pass 2: CONFIRMED + all PROPOSED")


def explain_like_ui(res, raw, cons):
    """What the conflict panel would show: rules with their source, facts, proven options, LLM text."""
    from agent.explain import explain
    from agent.llm import OpenRouterLLM
    from agent.names import PrivateLLM, Pseudonyms
    out = explain(res, raw, PrivateLLM(OpenRouterLLM(), Pseudonyms.from_term(raw)), cons)
    print(json.dumps(out, indent=1)[:4000])


if __name__ == "__main__":
    main()

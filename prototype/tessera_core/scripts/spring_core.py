"""Real Spring CORE term (data/real/, never committed): import the export with pools and seat caps, keep
the plan's courses, add the INDE courses (40 seats, TEST VALUE), make the cohort rules, then solve twice:
  A. last year's section counts      B. counts computed from the projections (after Apply)
and report status, time, checker and the per-cohort check side by side. Writes workspace_spring.json
(gitignored) holding run B, for the app:  set TESSERA_WORKSPACE=workspace_spring.json

  python scripts/spring_core.py [--time 60]
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api.planning import apply_counts, make_cohort_rules, plan_view  # noqa: E402
from api.workspace import core_rule, empty, normalize_offering  # noqa: E402
from core.planning import cohort_report, norm_code  # noqa: E402
from core.registrar import import_registrar  # noqa: E402
from core.solve import solve  # noqa: E402

REAL = ROOT / "data" / "real"
INDE_SEATS = 40  # TEST VALUE agreed for tonight: INDE has no data yet


def build() -> dict:
    plan = json.loads((REAL / "spring_plan.json").read_text(encoding="utf-8"))
    raw, _ = import_registrar((REAL / "eece_spring_2026-27.csv").read_text(encoding="utf-8-sig"), pools=True)
    wanted = {norm_code(c) for cs in plan["core_plan"].values() for c in cs} | set(plan["other_demand"])
    wanted -= set(plan["outside"])
    ws = empty()
    ws.update(term_name=f"{raw['term']} core (planned)", slot_kinds=raw["slot_kinds"], people=raw["people"],
              courses=[c for c in raw["courses"] if c["id"] in wanted], planning=plan)
    have = {c["id"] for c in ws["courses"]}
    for cid in sorted(wanted - have):
        ws["courses"].append({"id": cid, "title": "", "pool": [], "seats": {"lecture": INDE_SEATS},
                              "seats_note": "test value", "sections": [{"id": f"{cid}-1"}],
                              "components": [{"kind": "lecture", "name": "lecture", "teacher": "section",
                                              "slot_kinds": ["lecture_MWF", "lecture_TR"]}]})
    ws["instructors"] = sorted({p for c in ws["courses"] for p in c.get("pool", [])})
    normalize_offering(ws)
    make_cohort_rules(ws)
    return ws


def run(ws: dict, label: str, limit: float) -> dict:
    rules = [core_rule(r) for r in ws["rules"] if r["status"] == "approved"]
    res = solve(copy.deepcopy({"term": ws["term_name"], "slot_kinds": ws["slot_kinds"], "instructors": ws["instructors"],
                               "courses": ws["courses"], "people": ws["people"]}), rules, time_limit=limit)
    s = res.get("stats", {})
    offered = {c["id"] for c in ws["courses"]}
    rep = cohort_report(res.get("timetable") or [], ws["planning"], offered) if res.get("timetable") else []
    return {"label": label, "status": res["status"], "seconds": s.get("total_seconds"),
            "sections": sum(len(c["sections"]) for c in ws["courses"]), "meetings": s.get("meetings"),
            "checker": ("PASS" if res["check"]["passed"] else f"FAIL {res['check']['problems'][:3]}") if res.get("check") else "-",
            "no_teacher": len(res.get("no_teacher") or []), "cohorts": rep, "res": res,
            "conflict": [c.get("source") or c["id"] for c in res.get("conflict", [])]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--time", type=float, default=60)
    a = ap.parse_args()
    base = build()
    print("cohort rules:")
    for r in base["rules"]:
        print(f"  {r['id']}: {', '.join(r['params']['course_ids'])}  <- {r['source']}")
    for n in base["groups_report"]:
        print("  note:", n)

    last = copy.deepcopy(base)
    planned = copy.deepcopy(base)
    changed = apply_counts(planned)
    pv, pv_last = plan_view(planned), plan_view(last)
    print("\nsections (last year -> computed), students:")
    for c in planned["courses"]:
        v, old = pv[c["id"]], pv_last[c["id"]]["now"]
        note = " (seats: test value)" if c.get("seats_note") else ""
        print(f"  {c['id']:10} {v['students']:4} students  {old} -> {v['now']}{note}")

    out = [run(last, "A. last year's counts", a.time), run(planned, "B. computed counts", a.time)]
    print("\n" + f"{'':24}{'status':16}{'time s':>8}{'sections':>10}{'meetings':>10}  checker")
    for r in out:
        print(f"{r['label']:24}{r['status']:16}{r['seconds'] or 0:>8}{r['sections']:>10}{r['meetings'] or 0:>10}  {r['checker']}"
              + (f"  (no teacher: {r['no_teacher']})" if r["no_teacher"] else ""))
        if r["conflict"]:
            print("   conflict:", r["conflict"])
    print("\nper-cohort check (from the timetable only): clash-free combinations")
    print(f"{'cohort':8}" + "".join(f"{r['label'][:2]:>14}" for r in out))
    for i, row in enumerate(out[0]["cohorts"] or out[1]["cohorts"]):
        cells = []
        for r in out:
            c = r["cohorts"][i] if r["cohorts"] else None
            cells.append("-" if not c else f"{'OK' if c['ok'] and not c['sections_without_combination'] else 'NO'} {c['combinations']}")
        print(f"{row['cohort']:8}" + "".join(f"{x:>14}" for x in cells))
        for r in out:
            c = r["cohorts"][i] if r["cohorts"] else None
            if c and c["sections_without_combination"]:
                print(f"   {r['label'][:2]} sections in no combination: {c['sections_without_combination']}")
    planned["result"] = out[1]["res"]
    (ROOT / "workspace_spring.json").write_text(json.dumps(planned, indent=1), encoding="utf-8")
    print("\nsaved workspace_spring.json (run B); changed:", ", ".join(changed))


if __name__ == "__main__":
    main()

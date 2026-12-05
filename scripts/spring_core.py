"""Real Spring CORE term (data/real/, never committed): import the export with pools and seat caps, keep
the plan's courses, add the INDE courses (40 seats, TEST VALUE), make the cohort rules, then solve twice:
  A. last year's section counts      B. counts computed from the projections (after Apply)
and report status, time, checker and the per-cohort check side by side. Writes workspace_spring.json
(gitignored) holding run B, for the app:  set TESSERA_WORKSPACE=workspace_spring.json

  python scripts/spring_core.py [--time 120]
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
from api.workspace import core_rule, empty, next_id, normalize_offering  # noqa: E402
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
    ws["settings"]["time_limit"] = 120  # every goal level is reached on real Spring at about 120 s
    make_cohort_rules(ws)
    # Learned from history + interview: 210's recitations ran 17:00-18:45; "E1 recitations after 5 pm".
    ws["rules"].append({"id": next_id(ws, "H"), "type": "component_time_window", "hard": True,
                        "params": {"component": "recitation", "course_id": "EECE 210", "earliest": "17:00"},
                        "source": "history: EECE 210 recitations ran 17:00-18:45 last year; interview: "
                                  "E1 recitations after 5 pm", "status": "approved", "origin": "import"})
    return ws


def run(ws: dict, label: str, limit: float, soft: bool = True, apart: list | None = None) -> dict:
    rules = [core_rule(r) for r in ws["rules"] if r["status"] == "approved" and (soft or r["type"] != "cohort_overlap")]
    if apart:
        for r in rules:
            if r["type"] == "cohort_overlap":
                r["params"] = {**r["params"], "apart": apart}
    res = solve(copy.deepcopy({"term": ws["term_name"], "slot_kinds": ws["slot_kinds"], "instructors": ws["instructors"],
                               "courses": ws["courses"], "people": ws["people"]}), rules, time_limit=limit)
    s = res.get("stats", {})
    offered = {c["id"] for c in ws["courses"]}
    rep = cohort_report(res.get("timetable") or [], ws["planning"], offered) if res.get("timetable") else []
    return {"label": label, "status": res["status"], "seconds": s.get("total_seconds"),
            "sections": sum(len(c["sections"]) for c in ws["courses"]), "meetings": s.get("meetings"),
            "checker": ("PASS" if res["check"]["passed"] else f"FAIL {res['check']['problems'][:3]}") if res.get("check") else "-",
            "no_teacher": len(res.get("no_teacher") or []), "cohorts": rep, "res": res,
            "overlap_cost": round(sum(c["overlap_cost"] for c in rep), 1), "overlaps": sum(c["overlaps"] for c in rep),
            "conflict": [c.get("source") or c["id"] for c in res.get("conflict", [])]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--time", type=float, default=120)
    ap.add_argument("--soft", action="store_true", help="computed counts: hard cohort groups only vs + soft overlaps")
    ap.add_argument("--rates", action="store_true", help="suggested take rates applied vs last year's counts")
    a = ap.parse_args()
    old = ROOT / "workspace_spring.json"
    if old.exists():
        prev = (json.loads(old.read_text(encoding="utf-8")).get("result") or {}).get("timetable") or []
        mx = mixed_from(prev)
        print(f"BEFORE (saved timetable): professors with lectures on both MWF and TR: {len(mx)} {mx}")
    base = build()
    print("cohort rules:")
    for r in base["rules"]:
        print(f"  {r['id']}: {', '.join(r['params'].get('course_ids', [r['type']]))}  <- {r['source']}")
    for n in base["groups_report"]:
        print("  note:", n)

    last = copy.deepcopy(base)
    if a.rates:
        rates_report(base, last, a.time)
        return
    planned = copy.deepcopy(base)
    changed = apply_counts(planned)
    pv, pv_last = plan_view(planned), plan_view(last)
    print("\nsections (last year -> computed), students:")
    for c in planned["courses"]:
        v, old = pv[c["id"]], pv_last[c["id"]]["now"]
        note = " (seats: test value)" if c.get("seats_note") else ""
        print(f"  {c['id']:10} {v['students']:4} students  {old} -> {v['now']}{note}")

    if a.soft:
        soft_report(planned, a.time)
        return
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
    realism(planned, out[1])
    planned["result"] = out[1]["res"]
    (ROOT / "workspace_spring.json").write_text(json.dumps(planned, indent=1), encoding="utf-8")
    print("\nsaved workspace_spring.json (run B); changed:", ", ".join(changed))


def mixed_from(tt: list[dict]) -> list[str]:
    """Professors whose lectures are on both MWF-type days and TR."""
    fam: dict[str, set] = {}
    for x in tt:
        if x["component"] == "lecture" and x.get("instructor"):
            fam.setdefault(x["instructor"], set()).update(
                {"TR" if set(x["days"]) & set("TR") else None, "MWF" if set(x["days"]) & set("MWF") else None} - {None})
    return sorted(p for p, f in fam.items() if len(f) > 1)


def realism(ws: dict, r: dict) -> None:
    """Run B: labs / recitations by day and time, who teaches vs last year, overlaps, time, checker."""
    from collections import Counter
    from core.planning import cap_note, teach_caps
    tt = r["res"].get("timetable") or []
    for cid, part in (("EECE 230", "lab"), ("EECE 210", "recitation")):
        rows = [x for x in tt if x["course"] == cid and x["component"] == part]
        print(f"\n{cid} {part}s ({len(rows)}):", ", ".join(f"{t} x{n}" for t, n in sorted(Counter(x["time"] for x in rows).items())))
    print("\nwho teaches (sections this year / last year / cap):")
    by = {c["id"]: c for c in ws["courses"]}
    for cid in ("EECE 290", "EECE 230", "EECE 210"):
        now = Counter()
        for x in tt:
            if x["course"] == cid and x["component"] == "lecture" and x.get("instructor"):
                now[x["instructor"]] += len(x.get("sections") or [x["section"]])
        last, caps = by[cid].get("last_year") or {}, teach_caps(by[cid])
        print(f"  {cid}: " + ", ".join(f"{p} {now.get(p, 0)}/{last.get(p, 0)}/{caps[p]}" for p in sorted(caps))
              + (f"   NOTE {cap_note(by[cid])}" if cap_note(by[cid]) else ""))
    res = r["res"]
    mx = mixed_from(tt)
    print(f"\nprofessors with lectures on both MWF and TR: {len(mx)} {mx}")
    print(f"\nover cap: {res.get('over_cap')} sections · day gap: {res.get('day_gap')} · overlaps: {r['overlaps']} "
          f"(cost {r['overlap_cost']}) · {r['seconds']} s · checker {r['checker']}")


def rates_report(base: dict, last: dict, limit: float) -> None:
    """Take rates (ESTIMATE): suggested rate on every course that has one, vs last year's counts."""
    rated = copy.deepcopy(base)
    for c in rated["courses"]:
        c["take_rate"] = "suggested"
    no_rate = copy.deepcopy(base)
    apply_counts(rated)
    apply_counts(no_rate)
    pv, pv0, pvl = plan_view(rated), plan_view(no_rate), plan_view(last)
    print(f"\n{'course':10}{'projected':>10}{'enrolled':>10}{'rate (est.)':>12}{'with rate':>11}{'without':>9}{'last year':>11}")
    for c in rated["courses"]:
        v = pv[c["id"]]
        print(f"{c['id']:10}{v['students']:>10}{str(v['last_enrolled'] if v['last_enrolled'] is not None else '-'):>10}"
              f"{str(v['suggested_rate'] if v['suggested_rate'] is not None else 'no rate'):>12}"
              f"{v['now']['section']:>11}{pv0[c['id']]['now']['section']:>9}{pvl[c['id']]['now']['section']:>11}")
    out = [run(last, "A. last year's counts", limit), run(rated, "C. take rates (est.)", limit)]
    print(f"\n{'':24}{'status':18}{'time s':>8}{'sections':>10}{'overlaps':>10}{'cost':>8}  checker")
    for r in out:
        print(f"{r['label']:24}{r['status']:18}{r['seconds']:>8}{r['sections']:>10}{r['overlaps']:>10}{r['overlap_cost']:>8}  {r['checker']}"
              + (f"  (no teacher: {r['no_teacher']})" if r["no_teacher"] else ""))
    bad = [(r["label"][:2], c["cohort"]) for r in out for c in r["cohorts"] if not c["ok"] or c["sections_without_combination"]]
    print("per-cohort check:", "all 12 cohorts OK in both" if not bad else bad)


def soft_report(ws: dict, limit: float) -> None:
    before = run(ws, "hard groups only", limit, soft=False)
    after = run(ws, "+ soft overlaps", limit)
    print(f"\n{'':20}{'status':12}{'time s':>8}{'overlaps':>10}{'cost (students)':>17}  checker")
    for r in (before, after):
        print(f"{r['label']:20}{r['status']:12}{r['seconds']:>8}{r['overlaps']:>10}{r['overlap_cost']:>17}  {r['checker']}")
    lw = after["res"].get("cohort_overlap")
    print(f"solver's own count (+ soft): {lw}")
    print(f"\n{'cohort':8}{'students':>9}{'before':>16}{'after':>16}   (overlapping pairs / expected students hit)")
    for b, c in zip(before["cohorts"], after["cohorts"]):
        n = ws["planning"]["projections"][c["cohort"].split()[1]][c["cohort"].split()[0]]
        print(f"{c['cohort']:8}{n:>9}{b['overlaps']:>8} / {b['overlap_cost']:<6}{c['overlaps']:>8} / {c['overlap_cost']:<6}")
    # 3 remaining overlaps with the most students hit (each pair once, summed over cohorts)
    hit: dict[tuple, list] = {}
    for c in after["cohorts"]:
        for x, y, w in c["overlap_pairs"]:
            e = hit.setdefault((x, y), [0.0, []])
            e[0] += w
            e[1].append(c["cohort"])
    rows = {r["meeting"]: r for r in after["res"]["timetable"]}
    when = lambda sid: "; ".join(f"{r['part']} {r['time']}" for r in rows.values() if sid in (r.get("sections") or [r["section"]]))  # noqa: E731
    print("\n3 remaining overlaps (most students hit) and what happens if we force them apart:")
    for (x, y), (w, who) in sorted(hit.items(), key=lambda kv: -kv[1][0])[:3]:
        probe = run(ws, "apart", limit, apart=[[x, y]])
        verdict = ("impossible together with the hard rules" if probe["status"] == "NO_SOLUTION" else
                   f"possible, but total cost rises {after['overlap_cost']} -> {probe['overlap_cost']} "
                   f"({probe['overlaps']} overlaps)" if probe["status"].startswith("SOLVED") else probe["status"])
        print(f"  {x} [{when(x)}]  x  {y} [{when(y)}]")
        print(f"     {round(w, 2)} expected students of {', '.join(who)}; forced apart: {verdict} ({probe['seconds']} s)")


if __name__ == "__main__":
    main()

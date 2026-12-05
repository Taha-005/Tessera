"""Department default rules (from the head of scheduling), full-timer targets, and the solve summary.

Defaults are ordinary rules on the Rules tab (source "department defaults"): editable, can be turned off
(rejected), never deleted, and added once per workspace. A default about a course this term does not
offer (e.g. EECE 210) is skipped at solve time, not an error.
"""

from __future__ import annotations

SOURCE = "department defaults"

DEFAULTS = [
    ("fulltime_first", {"type": "fulltime_first", "hard": False, "weight": 1, "params": {}}),
    ("lecture_end", {"type": "component_time_window", "hard": True,
                     "params": {"component": "lecture", "latest": "17:00", "below_number": 500}}),
    ("lab_end", {"type": "component_time_window", "hard": True, "params": {"component": "lab", "latest": "18:15"}}),
    ("210_end", {"type": "component_time_window", "hard": True,
                 "params": {"component": "lecture", "course_id": "EECE 210", "latest": "12:00"}}),
    ("210_end_soft", {"type": "component_time_window", "hard": False, "weight": 3,
                      "params": {"component": "lecture", "course_id": "EECE 210", "latest": "11:00"}}),
    ("day_balance", {"type": "day_balance", "hard": False, "weight": 1, "params": {"max_share": 60}}),
    # Lectures run in small parallel blocks (different professors); labs and recitations are not grouped.
    ("lecture_max3", {"type": "count", "hard": True, "params": {"part": "lecture", "per": "slot", "max": 3}}),
    ("lecture_blocks", {"type": "few_blocks", "hard": False, "weight": 3, "params": {"part": "lecture"}}),
]


def seed_defaults(ws: dict) -> None:
    """Add each department default once (a person may edit or turn it off afterwards; it is not re-added)."""
    import os
    if os.environ.get("TESSERA_NO_DEFAULTS"):  # tests of other features run without them
        return
    from api.workspace import next_id
    done = ws.setdefault("defaults_seeded", [])
    for key, rule in DEFAULTS:
        if key in done:
            continue
        rid = next_id(ws, "D")
        ws["rules"].append({"id": rid, **rule, "params": dict(rule["params"]), "source": SOURCE,
                            "status": "approved", "origin": "defaults", "default_key": key})
        done.append(key)


def applies(rule: dict, offered: set[str]) -> bool:
    """A default naming a course that is not offered this term is skipped (not an error)."""
    cid = rule.get("params", {}).get("course_id")
    return rule.get("origin") != "defaults" or not cid or cid in offered


# ------------------------------------------------------------------ full-time / part-time and targets


def employment_map(ws: dict) -> dict[str, str | None]:
    """Name -> "Full-time" / "Part-time" / None: the card first, else the faculty list's rank
    ("Part-Time Lecturer", "Adjunct ..." -> Part-time; any other rank -> Full-time)."""
    from core.registrar import person_key
    ranks = {person_key(f["last"], f["first"]): f.get("rank") for f in ws.get("faculty", [])}
    cards = ws.get("cards") or {}
    out = {}
    for name in ws["instructors"]:
        if (cards.get(name) or {}).get("employment"):
            out[name] = cards[name]["employment"]
            continue
        p = (ws.get("people") or {}).get(name) or {}
        r = (ranks.get(person_key(p.get("last", ""), p.get("first", ""))) or "").lower()
        out[name] = None if not r else "Part-time" if ("part-time" in r or "part time" in r or "adjunct" in r) else "Full-time"
    return out


def last_load(ws: dict, name: str) -> int:
    """Last year's sections for this person, from the import (the estimate when the department gave no target)."""
    return sum((c.get("last_year") or {}).get(name, 0) for c in ws["courses"])


def targets(ws: dict) -> tuple[dict[str, int], list[str]]:
    """Full-timer -> target load, and the names whose target is only an estimate (last year's load).
    Order: the card's target, else the rank's required load (db/rules.py), else last year's load (estimate)."""
    from db.rules import targets_from_ranks
    cards = ws.get("cards") or {}
    by_rank = targets_from_ranks(ws)
    out, estimated = {}, []
    for name, kind in employment_map(ws).items():
        if kind != "Full-time":
            continue
        given = (cards.get(name) or {}).get("target_load")
        if given is not None:
            out[name] = int(given)
        elif name in by_rank:
            out[name] = by_rank[name]
        else:
            out[name] = last_load(ws, name)
            estimated.append(name)
    return out, estimated


def target_checks(ws: dict) -> dict[str, list[str]]:
    """Review list: a full-timer without a department target (never used silently)."""
    _, estimated = targets(ws)
    return {n: [f"target load not given by the department: using last year's load ({last_load(ws, n)}) as an "
                "estimate. Enter the department's number on the card."] for n in estimated}


# ------------------------------------------------------------------ solve summary (Compare both, reports)


def summary(ws: dict, res: dict) -> dict:
    """The numbers the department compares: overlaps per cohort, preferences met, full-time vs part-time
    sections, MWF/TR split, lectures after 17:00, EECE 210 lecture end times, solve time, checker."""
    from core.planning import cohort_report
    from core.term import to_hhmm
    from core.translate import course_number
    rows = res.get("timetable") or []
    out: dict = {"status": res.get("status"), "mode": res.get("solve_mode"),
                 "solve_seconds": (res.get("stats") or {}).get("solve_seconds"),
                 "checker": (res.get("check") or {}).get("passed"),
                 "checker_problems": len((res.get("check") or {}).get("problems") or [])}
    if not rows:
        return out
    plan = ws.get("planning") or {}
    offered = {c["id"] for c in ws["courses"]}
    if plan.get("core_plan"):
        fixed = [r for r in rows if r.get("fixed")]
        acc = cohort_report(rows, plan, offered)  # fixed-slot lab clashes count too (minimised, accepted)
        out["overlaps"] = {c["cohort"]: c["overlaps"] for c in acc}  # conflicting pairs (detail)
        out["stranded"] = {c["cohort"]: c["students_without_week"] for c in acc}  # headline
        out["cohorts_ok"] = sum(c["ok"] for c in acc)
        out["cohorts"] = len(acc)
        out["fixed_lab_meetings"] = len(fixed)
    rules = {r["id"]: r for r in ws["rules"]}
    # Preferences: the approved professor rules (a hard one is always met). The department's own soft rules
    # (210 by 11:00, MWF/TR balance, full-timers first) are reported under "department rules broken".
    unmet = res.get("soft_unmet") or {}
    goals = [rules[i] for i in res.get("rules_used") or [] if i in rules and "instructor_id" in rules[i].get("params", {})]

    def met(r: dict) -> bool:
        return r.get("hard", True) or r["id"] in (res.get("preferences_tried_as_hard") or []) or not unmet.get(r["id"])
    out["preferences"] = len(goals)
    out["preferences_met"] = sum(1 for r in goals if met(r))
    out["preferences_met_pct"] = round(100 * out["preferences_met"] / len(goals)) if goals else None
    out["preferences_unmet"] = [r["id"] for r in goals if not met(r)]
    emp = employment_map(ws)
    by = {"Full-time": 0, "Part-time": 0, "unknown": 0}
    taught = [r for r in rows if r.get("instructor")]
    for r in taught:
        by[emp.get(r["instructor"]) or "unknown"] += 1
    out["taught_meetings"] = by
    tg, est = targets(ws)
    load: dict[str, int] = {}
    for r in taught:
        load[r["instructor"]] = load.get(r["instructor"], 0) + 1
    out["fulltimers"] = len(tg)
    out["fulltimers_below_target"] = sorted(n for n, t in tg.items() if load.get(n, 0) < t)
    out["targets_estimated"] = len(est)
    warn = []
    if any(rules[i]["type"] == "fulltime_first" for i in res.get("rules_used") or [] if i in rules) and not tg:
        warn.append("full-timers-first has no effect: fill full/part-time on the professor cards")
    out["warnings"] = warn
    lect = [r for r in rows if r["component"] == "lecture"]
    tr = sum(1 for r in lect if set(r["days"]) <= set("TR"))
    out["lectures"] = len(lect)
    out["mwf_tr"] = {"MWF": len(lect) - tr, "TR": tr}
    out["lectures_after_17"] = sorted(f"{r['meeting']} {r['time']}" for r in lect if r["end"] > 17 * 60
                                      and (course_number(r["course"]) or 0) < 500)
    out["grad_lectures_after_17"] = sorted(f"{r['meeting']} {r['time']}" for r in lect if r["end"] > 17 * 60
                                           and (course_number(r["course"]) or 0) >= 500)
    ends: dict[str, int] = {}
    for r in lect:
        if r["course"] == "EECE 210":
            ends[to_hhmm(r["end"])] = ends.get(to_hhmm(r["end"]), 0) + 1
    out["eece210_lecture_ends"] = dict(sorted(ends.items()))
    out["dept_broken"] = dept_broken(ws, res, rows)
    return out


def dept_broken(ws: dict, res: dict, rows: list[dict]) -> list[str]:
    """The department default rules this timetable breaks, one line each (e.g. "EECE 210-3 lecture ends 12:15")."""
    from core.term import to_hhmm
    from core.translate import course_number
    used = set(res.get("rules_used") or [])
    out = []
    for r in ws["rules"]:
        if r.get("origin") != "defaults" or r["id"] not in used:
            continue
        p = r.get("params", {})
        if r["type"] == "component_time_window":
            late = p.get("latest") and int(p["latest"][:2]) * 60 + int(p["latest"][3:])
            for x in rows:
                if x["component"] != p.get("component") or (p.get("course_id") and x["course"] != p["course_id"]):
                    continue
                if p.get("below_number") and (course_number(x["course"]) or 0) >= p["below_number"]:
                    continue
                if late and x["end"] > late:
                    out.append(f"{x['meeting']} {x['component']} ends {to_hhmm(x['end'])} ({'should' if not r.get('hard', True) else 'must'} end by {p['latest']})")
        elif r["type"] == "day_balance" and res.get("mwf_tr_excess"):
            out.append(f"MWF/TR balance: {res['mwf_tr_excess']} lectures past {p.get('max_share', 60)}%")
        elif r["type"] == "fulltime_first" and res.get("fulltime_short"):
            out.append(f"full-timers below target: {', '.join(sorted(res['fulltime_short']))}")
    return out

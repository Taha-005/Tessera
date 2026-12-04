"""Department defaults: undergraduate lecture end, full-timers first, MWF/TR balance, fixed-lab overlap
exceptions, and the two solve modes (A students first, B students + professors)."""

import copy

from core.solve import solve
from core.term import load_term
from core.translate import component_time_window, course_number

SLOTS = {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00", "10:00", "11:00", "12:00"]},
         "TR": {"day_patterns": ["TR"], "minutes": 75, "starts": ["08:00", "09:30", "11:00", "12:30", "14:00", "17:00"]},
         "LAB": {"day_patterns": ["M"], "minutes": 165, "starts": ["08:00", "11:00"]}}


def lecture(cid, sections, kinds=("MWF", "TR"), pool=None):
    c = {"id": cid, "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": list(kinds)}],
         "sections": sections}
    if pool:
        c["pool"] = pool
    return c


def term(courses, instructors=()):
    return {"term": "t", "slot_kinds": copy.deepcopy(SLOTS), "instructors": list(instructors), "courses": courses}


def test_course_number_and_below_number_filter():
    assert course_number("EECE 210") == 210 and course_number("EECE 501L") == 501 and course_number("X") is None
    t = load_term(term([lecture("EECE 210", [{"id": "EECE 210-1"}]), lecture("EECE 601", [{"id": "EECE 601-1"}])]))
    p = {"component": "lecture", "latest": "17:00", "below_number": 500}
    late = next(o for o in t.meetings[0].options if o.start == 17 * 60)
    assert not component_time_window(p, t.meetings[0], late)   # 210 may not end after 17:00
    assert component_time_window(p, t.meetings[1], late)       # graduate courses are exempt


def test_undergraduate_lectures_end_by_17_and_checker_agrees():
    # Only 17:00 TR or MWF 08:00 for 210; the rule leaves MWF. 601 may still take 17:00.
    raw = term([lecture("EECE 210", [{"id": "EECE 210-1"}]), lecture("EECE 601", [{"id": "EECE 601-1"}], kinds=("TR",))])
    raw["slot_kinds"]["TR"]["starts"] = ["17:00"]
    rule = {"id": "D1", "type": "component_time_window", "hard": True,
            "params": {"component": "lecture", "latest": "17:00", "below_number": 500}}
    res = solve(raw, [rule], time_limit=10)
    rows = {r["course"]: r for r in res["timetable"]}
    assert res["check"]["passed"] and rows["EECE 210"]["days"] == "MWF" and rows["EECE 601"]["start"] == 17 * 60


def test_fulltimers_first_up_to_target_only():
    raw = term([lecture("C 101", [{"id": f"C 101-{i}"} for i in range(1, 4)], pool=["F", "P"])], ["F", "P"])

    def shares(target):
        rule = {"id": "D2", "type": "fulltime_first", "hard": False, "weight": 1, "params": {"targets": {"F": target}}}
        res = solve(raw, [rule], time_limit=10)
        got = {}
        for who in res["assignment"].values():
            got[who] = got.get(who, 0) + 1
        return got

    assert shares(3) == {"F": 3}            # the full-timer reaches the target first
    assert shares(1).get("P", 0) >= 1       # nothing beyond the target: the part-timer still teaches


def _five_lectures_for_x():
    courses = [lecture(f"C {100 + i}", [{"id": f"C {100 + i}-1", "instructor": "X"}]) for i in range(5)]
    rules = [{"id": "D6", "type": "day_balance", "hard": False, "weight": 1, "params": {"max_share": 60}},
             {"id": "P1", "type": "instructor_days", "hard": False, "weight": 3,
              "params": {"instructor_id": "X", "allowed_patterns": ["TR"]}}]
    return term(courses, ["X"]), rules


def test_mode_b_preference_beats_mwf_tr_balance():
    raw, rules = _five_lectures_for_x()
    res = solve(raw, rules, time_limit=10, mode="students_profs")
    assert sum(r["days"] == "TR" for r in res["timetable"]) == 5
    assert res["mwf_tr_excess"] == 2 and not res.get("soft_unmet")


def test_mode_a_two_passes_balance_beats_preference():
    raw, rules = _five_lectures_for_x()
    res = solve(raw, rules, time_limit=10, mode="students")
    assert [p["pass"] for p in res["passes"]] == [1, 2]
    assert sum(r["days"] == "TR" for r in res["timetable"]) == 3  # 60/40 at most; preferences only fill what's left
    assert res["mwf_tr_excess"] == 0 and res["soft_unmet"] == {"P1": 2}


def _lab_vs_lecture(fixed):
    lab = {"kind": "lab", "name": "lab", "slot_kinds": ["LAB"]}
    if fixed:
        lab["starts"] = ["08:00"]
    a = {"id": "A 200", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["TR"]}, lab],
         "sections": [{"id": "A 200-1"}]}
    b = lecture("B 201", [{"id": "B 201-1"}], kinds=("MWF",))
    raw = term([a, b])
    raw["slot_kinds"]["MWF"]["starts"] = ["08:00"]   # B can only meet when A's lab meets
    if not fixed:
        raw["slot_kinds"]["LAB"]["starts"] = ["08:00"]  # same single option, but not a fixed part
    rule = {"id": "O", "type": "cohort_overlap", "hard": False, "weight": 1,
            "params": {"cohorts": [{"id": "E2", "students": 50, "course_ids": ["A 200", "B 201"]}]}}
    return solve(raw, [rule], time_limit=10)


def test_fixed_slot_lab_still_counts_and_take_together_needs_one_free_lab_section():
    res = _lab_vs_lecture(fixed=True)
    assert res["cohort_overlap"]["pairs"] == 1 and res["check"]["passed"]  # counted, minimised, still accepted
    from core.solve import solve as run
    group = {"id": "G", "type": "no_clash_group", "hard": True, "params": {"course_ids": ["A 200", "B 201"]}}
    raw_fixed = _lab_vs_lecture.__globals__["term"]  # noqa: F841 (same builder)
    for fixed, want in ((True, "NO_SOLUTION"), (False, "NO_SOLUTION")):
        lab = {"kind": "lab", "name": "lab", "slot_kinds": ["LAB"], **({"starts": ["08:00"]} if fixed else {})}
        a = {"id": "A 200", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["TR"]}, lab],
             "sections": [{"id": "A 200-1"}]}
        raw = term([a, lecture("B 201", [{"id": "B 201-1"}], kinds=("MWF",))])
        raw["slot_kinds"]["MWF"]["starts"] = ["08:00"]
        raw["slot_kinds"]["LAB"]["starts"] = ["08:00"]
        assert run(raw, [group], time_limit=10)["status"] == want  # the only lab section clashes: not allowed
    # two lab sections, one fixed slot each: one may clash, one must stay free
    lab = {"kind": "lab", "name": "lab", "slot_kinds": ["LAB"], "starts": ["08:00", "11:00"]}
    a = {"id": "A 200", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["TR"]}, lab],
         "sections": [{"id": "A 200-1"}, {"id": "A 200-2"}]}
    raw = term([a, lecture("B 201", [{"id": "B 201-1"}], kinds=("MWF",))])
    raw["slot_kinds"]["MWF"]["starts"] = ["08:00"]
    res = run(raw, [group], time_limit=10)
    assert res["status"] == "SOLVED" and res["check"]["passed"]


def test_defaults_seeded_once_not_deletable_and_estimates_flagged(monkeypatch, tmp_path):
    from api.defaults import DEFAULTS, seed_defaults, targets, target_checks
    from api.workspace import empty
    monkeypatch.delenv("TESSERA_NO_DEFAULTS", raising=False)
    ws = empty()
    ws["instructors"] = ["F"]
    ws["cards"] = {"F": {"employment": "Full-time", "fields": {}, "from": {}}}
    ws["courses"] = [{"id": "C 101", "last_year": {"F": 2}, "sections": []}]
    seed_defaults(ws)
    seed_defaults(ws)
    assert len(ws["rules"]) == len(DEFAULTS) and {r["source"] for r in ws["rules"]} == {"department defaults"}
    assert targets(ws) == ({"F": 2}, ["F"]) and "estimate" in target_checks(ws)["F"][0]
    ws["cards"]["F"]["target_load"] = 3
    assert targets(ws) == ({"F": 3}, []) and target_checks(ws) == {}


def test_summary_lists_broken_department_rules_and_warns_without_fulltimers(monkeypatch):
    from api.defaults import seed_defaults, summary
    from api.workspace import empty
    monkeypatch.delenv("TESSERA_NO_DEFAULTS", raising=False)
    ws = empty()
    ws["instructors"] = ["X"]
    ws["courses"] = [{"id": "EECE 210", "sections": []}]
    seed_defaults(ws)
    soft = next(r for r in ws["rules"] if r.get("default_key") == "210_end_soft")
    row = {"meeting": "EECE 210-3", "section": "EECE 210-3", "course": "EECE 210", "component": "lecture",
           "days": "TR", "start": 11 * 60, "end": 12 * 60 + 15, "instructor": "X"}
    res = {"status": "SOLVED", "timetable": [row], "rules_used": [r["id"] for r in ws["rules"]],
           "soft_unmet": {soft["id"]: 1}}
    out = summary(ws, res)
    assert any(x.startswith("EECE 210-3 lecture ends 12:15") for x in out["dept_broken"])
    assert out["preferences"] == 0 and out["preferences_met_pct"] is None  # department soft rules are not preferences
    assert out["warnings"] == ["full-timers-first has no effect: fill full/part-time on the professor cards"]


def _two_cohorts():
    """Four one-section courses, two cohorts sharing C 101; only two MWF times, so some overlaps remain."""
    raw = term([lecture(f"C {100 + i}", [{"id": f"C {100 + i}-1"}], kinds=("MWF",)) for i in range(1, 5)])
    raw["slot_kinds"]["MWF"]["starts"] = ["08:00", "09:00"]
    rule = {"id": "O", "type": "cohort_overlap", "hard": False, "weight": 1,
            "params": {"cohorts": [{"id": "E2", "students": 50, "course_ids": ["C 101", "C 102", "C 103"]},
                                   {"id": "E3", "students": 30, "course_ids": ["C 101", "C 104"]}]}}
    return raw, [rule]


def test_a_starts_from_b_and_never_has_more_overlaps():
    raw, rules = _two_cohorts()
    b = solve(copy.deepcopy(raw), rules, time_limit=10, mode="students_profs")
    start = b.pop("_start")
    assert start["hint"]["x"] and start["overlap_count"] is not None
    a = solve(copy.deepcopy(raw), rules, time_limit=10, mode="students", start=start)
    assert next(p for p in a["passes"] if p["pass"] == 1)["started_from"] == "B's timetable"
    assert a["cohort_overlap"]["pairs"] <= b["cohort_overlap"]["pairs"]
    # the cap is hard: asking for fewer overlaps than possible leaves pass 1 with no timetable
    impossible = {**start, "overlap_count": 0, "overlap": 0}
    res = solve(copy.deepcopy(raw), rules, time_limit=10, mode="students", start=impossible)
    assert next(p for p in res["passes"] if p["pass"] == 1)["status"] == "INFEASIBLE"


def test_b_professors_first_makes_only_professor_preferences_hard_and_reports_clashes():
    from core.solve import solve_preferences_first
    raw, rules = _five_lectures_for_x()   # X prefers TR (soft); department wants a 60/40 MWF/TR balance (soft)
    b = solve_preferences_first(copy.deepcopy(raw), rules, time_limit=10, mode="students", professors_only=True)
    assert b["preferences_tried_as_hard"] == ["P1"]                       # the balance rule stays soft
    assert sum(r["days"] == "TR" for r in b["timetable"]) == 5 and [p["pass"] for p in b["passes"]] == [1, 2]
    a = solve(copy.deepcopy(raw), rules, time_limit=10, mode="students")
    assert sum(r["days"] == "TR" for r in a["timetable"]) == 3           # A: the balance wins, preference partly met
    clash = rules + [{"id": "P2", "type": "instructor_days", "hard": False, "weight": 3,
                      "params": {"instructor_id": "X", "allowed_patterns": ["MWF"]}}]
    res = solve_preferences_first(copy.deepcopy(raw), clash, time_limit=10, mode="students", professors_only=True)
    assert res["status"] == "PREFERENCES_CLASH"
    assert {p["id"] for p in res["clashes"][0]["preferences"]} == {"P1", "P2"}


def add_prof_pref(ws: dict) -> None:
    """One approved professor preference, so Compare runs B and then A (without it A = B: one solve)."""
    ws["rules"].append({"id": "PP1", "type": "instructor_days", "hard": False, "weight": 1, "status": "approved",
                        "source": "test", "origin": "form", "params": {"instructor_id": ws["instructors"][0],
                                                     "allowed_patterns": ["MWF", "TR"]}})


def test_solve_runs_a_and_b_side_by_side_and_keeps_both_as_drafts(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from api import routes
    from api.main import create_app
    seen = []
    real_a, real_b = routes._solve_a, routes._solve_b
    monkeypatch.setattr(routes, "_solve_a", lambda t, r, lim: (seen.append("a"), real_a(t, r, 5))[1])
    monkeypatch.setattr(routes, "_solve_b", lambda t, r, lim, rel, step=None: (seen.append("b"), real_b(t, r, 5, rel, step))[1])
    c = TestClient(create_app(tmp_path / "ws.json", None))
    c.post("/api/workspace/example", json={"which": "prefs"})
    add_prof_pref(c.app.state.store.ws)
    out = c.post("/api/solve/compare").json()
    assert sorted(seen) == ["a", "b"]
    cmp_ = out["compare"]
    assert cmp_["shown"] == "a" and cmp_["used"] is None and out["result"] is None  # drafts until Use
    assert cmp_["a"]["solve_mode"] == "students" and cmp_["b"]["solve_mode"] == "professors_first"
    assert "_start" not in cmp_["a"] and "_start" not in cmp_["b"]
    used = c.post("/api/solve/compare/use", json={"which": "b"}).json()
    assert used["result"]["solve_mode"] == "professors_first" and used["compare"]["used"] == "b"
    total = lambda k: sum((cmp_["summary"][k].get("overlaps") or {}).values())  # noqa: E731
    assert total("a") <= total("b") and not cmp_["same"]


def test_no_professor_preferences_solves_once_a_equals_b(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from api import routes
    from api.main import create_app
    seen = []
    real_a = routes._solve_a
    monkeypatch.setattr(routes, "_solve_a", lambda t, r, lim: (seen.append("a"), real_a(t, r, 5))[1])
    monkeypatch.setattr(routes, "_solve_b", lambda *a: seen.append("b"))
    c = TestClient(create_app(tmp_path / "ws.json", None))
    c.post("/api/workspace/example", json={"which": "hard"})
    cmp_ = c.post("/api/solve/compare").json()["compare"]
    assert seen == ["a"] and cmp_["same"] and cmp_["a"]["timetable"] == cmp_["b"]["timetable"]
    assert cmp_["summary"]["a"] == cmp_["summary"]["b"]


def test_health_reports_the_commit_and_progress_is_empty_when_idle(tmp_path):
    from fastapi.testclient import TestClient
    from api.main import create_app
    c = TestClient(create_app(tmp_path / "ws.json", None))
    h = c.get("/api/health").json()
    assert h["ok"] and h["commit"] and "dirty" in h and h["started_at"]
    assert c.get("/api/solve/progress").json() == {}


def test_b_with_fewer_conflicts_gives_a_its_timetable_in_one_time_limit(tmp_path, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from api import routes
    from api.main import create_app
    real_a, real_b = routes._solve_a, routes._solve_b

    spans = {}

    def slow(fn, tag, *args):
        t = time.time()
        res = {**fn(*args), "tag": tag}
        spans[tag] = (t, time.time())
        return res
    monkeypatch.setattr(routes, "_solve_a", lambda t, r, lim: slow(real_a, "a", t, r, 5))
    monkeypatch.setattr(routes, "_solve_b", lambda t, r, lim, rel, step=None: slow(real_b, "b", t, r, 5, rel, step))
    monkeypatch.setattr(routes, "summary", lambda ws, res: {"overlaps": {"E1": 5 if res.get("tag") == "a" else 2}})
    c = TestClient(create_app(tmp_path / "ws.json", None))
    c.post("/api/workspace/example", json={"which": "prefs"})
    add_prof_pref(c.app.state.store.ws)
    t0 = time.time()
    cmp_ = c.post("/api/solve/compare").json()["compare"]
    took = time.time() - t0
    (a0, a1), (b0, b1) = spans["a"], spans["b"]
    assert a0 < b1 and b0 < a1  # side by side: the two runs overlap
    assert took < (a1 - a0) + (b1 - b0)  # about one time limit, not two
    assert cmp_["a"]["a_is_b"] and cmp_["a"]["timetable"] == cmp_["b"]["timetable"]
    assert cmp_["summary"]["a"]["overlaps"] == {"E1": 2}

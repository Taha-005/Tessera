"""Forced conflicts (a section with no fitting section of a cohort course), own-lab pairs, the clash-search
budget and B's fallback when the professor preferences cannot all hold."""

from api import routes
from core import planning as P
from core.solve import solve_preferences_first
from tests.test_dept_rules import lecture, term


def row(sec, course, days, start, end):
    return {"section": sec, "sections": [sec], "course": course, "days": days, "start": start, "end": end}


def test_own_lab_pair_counts_only_when_no_lab_section_fits():
    plan = {"core_plan": {"CCE E2": ["EECE 321", "EECE 321L"]}, "projections": {"E2": {"CCE": 40}}}
    tt = [row("321-1", "EECE 321", "MWF", 480, 530), row("321L-1", "EECE 321L", "M", 480, 645),
          row("321L-2", "EECE 321L", "T", 480, 645)]
    rep = P.cohort_report(tt, plan, {"EECE 321", "EECE 321L"})[0]
    assert rep["overlaps"] == 0 and rep["students_without_week"] == 0  # 321L-2 fits 321-1
    tt[2] = row("321L-2", "EECE 321L", "W", 480, 645)
    rep = P.cohort_report(tt, plan, {"EECE 321", "EECE 321L"})[0]
    assert rep["overlaps"] == 2 and rep["students_without_week"] == 40  # no lab fits: forced


def test_solver_avoids_forced_conflicts_first():
    # Y's only section is fixed by the slot list; X has two sections: one may clash, never both.
    one = {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00"]}}
    raw = term([lecture("X", [{"id": "X-1", "instructor": "P"}, {"id": "X-2", "instructor": "Q"}], kinds=("MWF",)),
                lecture("Y", [{"id": "Y-1", "instructor": "R"}], kinds=("MWF",))], ["P", "Q", "R"])
    raw["slot_kinds"] = one
    cohort = {"id": "C", "type": "cohort_overlap", "hard": False, "weight": 1,
              "params": {"cohorts": [{"cohort": "E1", "students": 60, "course_ids": ["X", "Y"]}]}}
    from core.solve import solve
    res = solve(raw, [cohort], time_limit=10)
    assert res["status"].startswith("SOLVED") and res["goals"]["forced"] == 0  # every section has a fitting one


def clashing_prefs():
    raw = term([lecture("X", [{"id": "X-1", "instructor": "P"}])], ["P"])
    prefs = [{"id": "W1", "type": "instructor_days", "hard": False, "weight": 1,
              "params": {"instructor_id": "P", "allowed_patterns": ["MWF"]}},
             {"id": "W2", "type": "instructor_days", "hard": False, "weight": 1,
              "params": {"instructor_id": "P", "allowed_patterns": ["TR"]}}]
    return raw, prefs


def test_clash_search_has_its_own_budget_and_reports_steps():
    raw, prefs = clashing_prefs()
    steps = []
    res = solve_preferences_first(raw, prefs, time_limit=5, professors_only=True, clash_budget=0,
                                  on_step=lambda *a: steps.append(a[:2]))
    assert res["status"] == "PREFERENCES_CLASH" and res["clash_search_partial"]
    assert steps == [("clashes", "start"), ("clashes", "end")]


def test_b_never_ends_empty_strong_wishes_and_clash_list():
    raw, prefs = clashing_prefs()
    res = routes._solve_b(raw, prefs, 5, [])
    assert res["timetable"] and res["b_fallback"] and res["clashes"]
    assert len(res.get("soft_unmet") or {}) == 1  # one of the two wishes cannot be met


def test_too_many_goals_drop_the_lowest_instead_of_an_invalid_model(monkeypatch):
    import core.solve as cs
    from tests.test_dept_rules import _five_lectures_for_x
    raw, prefs = _five_lectures_for_x()  # preference, day balance and tie-breakers: several goal levels
    monkeypatch.setattr(cs, "MAX_OBJECTIVE", 0)  # stands in for weights that would overflow 64 bits
    res = cs.solve(raw, prefs, time_limit=5, mode="students_profs")
    assert res["status"].startswith("SOLVED") and res["dropped_goals"]


def test_b_empty_still_shows_and_switch_and_relax_resolve_get_the_full_limit(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from api.main import create_app
    from tests.test_dept_rules import add_prof_pref
    limits = []
    real_a, real_b = routes._solve_a, routes._solve_b
    monkeypatch.setattr(routes, "_solve_a", lambda t, r, lim: (limits.append(lim), real_a(t, r, 5))[1])
    monkeypatch.setattr(routes, "_solve_b", lambda t, r, lim, rel, step=None: {"status": "UNKNOWN"})  # B finds nothing
    c = TestClient(create_app(tmp_path / "ws.json", None))
    c.post("/api/workspace/example", json={"which": "prefs"})
    ws = c.app.state.store.ws
    add_prof_pref(ws)
    ws["settings"]["time_limit"] = 7
    cmp_ = c.post("/api/solve/compare").json()["compare"]
    assert cmp_["b"]["timetable"] and cmp_["b"]["b_fallback"] and cmp_["b"]["from_a"]  # from A's timetable
    assert c.post("/api/solve/compare/show", json={"which": "a"}).json()["compare"]["a"]["timetable"]
    c.put("/api/relaxed", json={"relaxed": ["PP1"]})
    cmp_ = c.post("/api/solve/compare").json()["compare"]
    assert cmp_["a"]["timetable"] and limits == [7, 7]  # the re-solve gets the full time limit

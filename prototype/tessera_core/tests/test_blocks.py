"""Lecture blocks: at most 3 parallel lecture sections per slot (hard), few distinct times (soft); labs untouched."""

from collections import Counter

from api.defaults import DEFAULTS
from core.solve import solve
from tests.test_count import BALANCED
from tests.test_count import term as lab_term
from tests.test_dept_rules import lecture, term

RULES = [{"id": f"D{i}", **r} for i, (k, r) in enumerate(DEFAULTS) if k in ("lecture_max3", "lecture_blocks")]


def course(cid, n, start=0):
    return lecture(cid, [{"id": f"{cid}-{i}", "instructor": f"P{start + i}"} for i in range(1, n + 1)])


def slots(res, cid):
    return Counter((r["days"], r["time"].split()[-1]) for r in res["timetable"] if r["course"] == cid)


def test_six_sections_two_or_three_blocks_none_over_three():
    res = solve(term([course("A", 6)], [f"P{i}" for i in range(1, 7)]), RULES, time_limit=20)
    n = slots(res, "A")
    assert res["status"].startswith("SOLVED") and 2 <= len(n) <= 3 and max(n.values()) <= 3


def test_cohort_four_courses_five_sections_zero_conflicts():
    cs = [course(c, 5, 10 * k) for k, c in enumerate("WXYZ")]
    profs = [s["instructor"] for c in cs for s in c["sections"]]
    cohort = {"id": "C", "type": "cohort_overlap", "hard": False, "weight": 1,
              "params": {"cohorts": [{"cohort": "E1", "students": 100, "course_ids": list("WXYZ")}]}}
    res = solve(term(cs, profs), RULES + [cohort], time_limit=30)
    assert res["status"].startswith("SOLVED") and not res.get("cohort_overlap", {}).get("pairs")
    assert all(max(slots(res, c).values()) <= 3 for c in "WXYZ")


def test_labs_unchanged_with_defaults_on():
    raw = lab_term(13)
    raw["courses"].append({"id": "EECE 410L", "pool": [], "components": [
        {"kind": "lab", "name": "lab", "slot_kinds": ["day_165"], "teacher": "ta"}],
        "sections": [{"id": f"EECE 410L-{i}"} for i in range(1, 5)]})
    rules = RULES + [{"id": "K", "type": "count", "hard": True, "params": BALANCED},
                     {"id": "R", "type": "max_parallel", "hard": True, "params": {"course_id": "EECE 410L", "max": 1}}]
    res = solve(raw, rules, time_limit=30)
    assert res["status"].startswith("SOLVED") and res["check"]["passed"]
    n = Counter(r["time"] for r in res["timetable"] if r["course"] == "EECE 321L")
    assert len(n) == 10 and sorted(n.values()) == [1] * 7 + [2] * 3
    assert max(Counter(r["time"] for r in res["timetable"] if r["course"] == "EECE 410L").values()) == 1


def test_course_less_rule_on_two_courses_works_in_both_modes():
    # Found on the real term: the "max 3 lecture sections per slot" default (no course_id) was copied once per course
    # with the same id, and mode B (professors first) re-checked the copies -> "constraint D7: duplicate id" x N.
    from core.solve import solve_preferences_first
    from core.translate import resolve_auto
    raw = term([course("A", 4), course("B", 4, 10)], [f"P{i}" for i in (1, 2, 3, 4, 11, 12, 13, 14)])
    copies = [c for c in resolve_auto(raw, RULES) if c["type"] == "count"]
    assert len(copies) == 2 and len({c["id"] for c in copies}) == 2 and {c["rule_id"] for c in copies} == {RULES[0]["id"]}
    a = solve(raw, RULES, time_limit=10)
    b = solve_preferences_first(raw, RULES, [], time_limit=10, professors_only=True)  # as the app runs B
    assert a["status"].startswith("SOLVED"), a.get("errors")
    assert b["status"].startswith("SOLVED"), b.get("errors")

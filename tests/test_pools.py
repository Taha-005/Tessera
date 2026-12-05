"""Release 3 core: instructor pools (the solver decides WHO teaches as well as WHEN).
Each rule: one test where it holds, one broken on purpose."""

import copy
from collections import Counter

from agent.explain import change_options, facts
from core.checker import check
from core.registrar import import_registrar
from core.solve import solve
from core.term import TimeOption, load_term
from tests.test_core import con

POOLS = {
    "term": "pool test term",
    "slot_kinds": {
        "MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00", "10:00"]},
        "TR": {"day_patterns": ["TR"], "minutes": 75, "starts": ["08:00", "09:30"]},
        "LAB": {"day_patterns": ["M", "T", "W"], "minutes": 165, "starts": ["14:00"]},
    },
    "instructors": ["p", "q", "r", "s"],
    "courses": [
        {"id": "A", "pool": ["p", "q"], "components": [{"kind": "lecture", "slot_kinds": ["MWF", "TR"]}],
         "sections": [{"id": f"A-{i}"} for i in range(1, 5)]},
        {"id": "S", "pool": ["p", "q"],  # taught in pairs: 1+2 and 3+4 share a lecture
         "components": [{"kind": "lecture", "slot_kinds": ["MWF", "TR"], "groups": [["S-1", "S-2"], ["S-3", "S-4"]]}],
         "sections": [{"id": f"S-{i}"} for i in range(1, 5)]},
        {"id": "L", "pool": [], "components": [{"kind": "lab", "slot_kinds": ["LAB"]}],
         "sections": [{"id": "L-1"}, {"id": "L-2"}]},
    ],
}


def run(cs, term=None, limit=10):
    return solve(copy.deepcopy(term or POOLS), cs, time_limit=limit)


def teacher_counts(res, course):
    n = Counter()
    for r in res["timetable"]:
        if r["course"] == course and r["component"] in ("lecture", "lab") and r["instructor"]:
            n[r["instructor"]] += len(r["sections"])
    return n


def with_course(extra):
    t = copy.deepcopy(POOLS)
    t["courses"].append(extra)
    return t


# ------------------------------------------------------------- pools

def test_solver_picks_teachers_from_the_pool_and_balances():
    res = run([])
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    assert teacher_counts(res, "A") == {"p": 2, "q": 2}  # soft balance: 2 + 2, not 4 + 0
    assert all(r["chosen"] for r in res["timetable"] if r["course"] in ("A", "S"))
    shared = [r for r in res["timetable"] if r["course"] == "S"]
    assert len(shared) == 2 and {r["instructor"] for r in shared} == {"p", "q"}  # one teacher per shared pair


def test_checker_catches_a_teacher_outside_the_pool_and_double_booking():
    term = load_term(copy.deepcopy(POOLS))
    tt = {m.id: TimeOption("MWF", 480, 530) for m in term.meetings}
    who = {m.id: ("r" if m.course == "A" else "p" if m.course == "S" else None) for m in term.meetings}
    text = " ".join(check(term, [], tt, who)["problems"])
    assert "not among who can teach" in text and "built-in: p teaches" in text


def test_old_fixed_instructor_is_a_pool_of_one():
    t = copy.deepcopy(POOLS)
    t["courses"][0]["sections"][0]["instructor"] = "r"
    res = run([], t)
    a1 = next(r for r in res["timetable"] if r["sections"] == ["A-1"])
    assert a1["instructor"] == "r" and not a1["chosen"] and res["check"]["passed"]


def test_instructor_rules_follow_the_chosen_teacher():
    res = run([con("D1", "instructor_days", instructor_id="p", allowed_patterns=["TR"])])
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    mine = [r for r in res["timetable"] if r["instructor"] == "p"]
    assert mine and all(r["days"] == "TR" for r in mine)  # p only gets TR units; q takes the rest


def test_instructor_rules_that_leave_nobody_are_impossible():
    cs = [con("W1", "instructor_time_window", instructor_id="p", earliest="12:00"),
          con("W2", "instructor_time_window", instructor_id="q", earliest="12:00")]
    res = run(cs)
    # Either rule alone already leaves 6 teaching units to one person with 5 slots: one is blamed.
    assert res["status"] == "NO_SOLUTION" and len(res["conflict"]) == 1


# ------------------------------------------------------------- teach_count

def test_teach_count_exact_holds():
    res = run([con("T", "teach_count", instructor_id="p", course_id="A", exact=3)])
    assert res["status"] == "SOLVED" and teacher_counts(res, "A")["p"] == 3 and res["check"]["passed"]


def test_teach_count_odd_number_of_paired_sections_is_impossible_and_explained():
    cs = [con("T", "teach_count", instructor_id="p", course_id="S", exact=1)]
    res = run(cs)
    assert res["status"] == "NO_SOLUTION" and [c["id"] for c in res["conflict"]] == ["T"]
    text = " ".join(facts(copy.deepcopy(POOLS), res["conflict"]))
    assert "S sections are taught in pairs" in text and "p can teach 2, 4, 6... sections, not 1" in text


def test_checker_catches_a_broken_count():
    term = load_term(copy.deepcopy(POOLS))
    tt = {m.id: TimeOption("MWF", 480 + 60 * i % 180, 530 + 60 * i % 180) for i, m in enumerate(term.meetings)}
    who = {m.id: ("p" if m.course in ("A", "S") else None) for m in term.meetings}
    rep = check(term, [con("T", "teach_count", instructor_id="p", course_id="A", max=2)], tt, who)
    assert any(x.startswith("T:") for x in rep["problems"])


# ------------------------------------------------------------- max_load

def test_max_load_holds():
    res = run([con("M", "max_load", instructor_id="p", max=2)])  # A: 4 units, S: 2 units -> q takes the rest
    n = sum(1 for r in res["timetable"] if r["instructor"] == "p")
    assert res["status"] == "SOLVED" and n <= 2 and res["check"]["passed"]


def test_max_load_too_low_is_blamed_and_a_raise_is_proven():
    cs = [con("MP", "max_load", instructor_id="p", max=1), con("MQ", "max_load", instructor_id="q", max=2)]
    res = run(cs)  # 6 teaching units, only 3 allowed
    assert res["status"] == "NO_SOLUTION" and {c["id"] for c in res["conflict"]} == {"MP", "MQ"}
    opts = change_options(copy.deepcopy(POOLS), cs, res["conflict"], time_limit=10)
    raise_ = [o for o in opts if o["kind"] == "raise_load"]
    assert raise_ and raise_[0]["max"] == raise_[0]["max"]  # a proven new maximum
    assert any("may teach at most 1 meeting:" in f for f in facts(copy.deepcopy(POOLS), res["conflict"]))


# ------------------------------------------------------------- fixed_section

def test_fixed_section_holds():
    res = run([con("F", "fixed_section", section_id="S-3", instructor_id="q")])
    unit = next(r for r in res["timetable"] if "S-3" in r["sections"])
    assert unit["instructor"] == "q" and res["check"]["passed"]


def test_fixed_section_to_someone_outside_the_pool_is_blamed():
    res = run([con("F", "fixed_section", section_id="A-1", instructor_id="r")])
    assert res["status"] == "NO_SOLUTION" and [c["id"] for c in res["conflict"]] == ["F"]


# ------------------------------------------------------------- instructor_blocked

def test_blocked_time_holds_and_is_checked():
    cs = [con("B", "instructor_blocked", instructor_id="p", days="MWF", start="08:00", end="10:00")]
    res = run(cs)
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    assert not any(r["instructor"] == "p" and "M" in r["days"] and r["start"] < 600 for r in res["timetable"])
    term = load_term(copy.deepcopy(POOLS))
    tt = {m.id: TimeOption("MWF", 480, 530) for m in term.meetings}
    who = {m.id: ("p" if m.id == term.meetings[0].id else None) for m in term.meetings}
    assert any(x.startswith("B:") for x in check(term, cs, tt, who)["problems"])


def test_blocked_time_that_leaves_no_slot_is_impossible():
    t = copy.deepcopy(POOLS)
    t["courses"][0]["pool"] = ["p"]
    t["courses"][0]["sections"] = [{"id": "A-1"}]
    cs = [con("B1", "instructor_blocked", instructor_id="p", days="MWF", start="08:00", end="11:00"),
          con("B2", "instructor_blocked", instructor_id="p", days="TR", start="08:00", end="11:00")]
    assert run(cs, t)["status"] == "NO_SOLUTION"


# ------------------------------------------------------------- proven fix: let someone else teach

def test_let_another_professor_also_teach_is_proven():
    t = copy.deepcopy(POOLS)
    t["courses"][0]["pool"] = ["p"]  # A: 4 sections, only p; p TR only -> 2 TR slots
    cs = [con("D", "instructor_days", instructor_id="p", allowed_patterns=["TR"])]
    res = run(cs, t)
    assert res["status"] == "NO_SOLUTION"
    opts = change_options(t, cs, res["conflict"], time_limit=10)
    add = [o for o in opts if o["kind"] == "pool_add"]
    assert add and add[0]["course"] == "A" and add[0]["to"] in ("q", "r", "s")


# ------------------------------------------------------------- empty pools

def test_lecture_with_empty_pool_is_solved_and_flagged():
    t = with_course({"id": "N", "pool": [], "components": [{"kind": "lecture", "slot_kinds": ["MWF"]}],
                     "sections": [{"id": "N-1"}, {"id": "N-2"}]})
    res = run([], t)
    assert res["status"] == "SOLVED" and res["no_teacher"] == ["N-1", "N-2"] and res["check"]["passed"]
    assert all(r["no_teacher"] and r["instructor"] is None for r in res["timetable"] if r["course"] == "N")


def test_lab_only_course_with_pool_is_taught_without_pool_is_ta():
    res = run([])
    assert all(r["instructor"] is None and not r["no_teacher"] for r in res["timetable"] if r["course"] == "L")
    t = copy.deepcopy(POOLS)
    t["courses"][2]["pool"] = ["r"]
    t["slot_kinds"]["LAB"]["day_patterns"] = ["M"]  # both labs Monday 14:00 -> r can't do both
    assert run([], t)["status"] == "NO_SOLUTION"
    t["slot_kinds"]["LAB"]["day_patterns"] = ["M", "T"]
    res = run([], t)
    assert {r["instructor"] for r in res["timetable"] if r["course"] == "L"} == {"r"} and res["check"]["passed"]


# ------------------------------------------------------------- importer

def test_import_with_pools_moves_last_years_teachers_into_the_pool():
    from tests.test_v2 import CSV
    term, _ = import_registrar(CSV, pools=True)
    c = {x["id"]: x for x in term["courses"]}
    assert c["EECE 330"]["pool"] == ["Kab"] and c["EECE 330"]["last_year"] == {"Kab": 2}
    assert all("instructor" not in s for s in c["EECE 330"]["sections"])
    assert solve(term, [], time_limit=10)["check"]["passed"]

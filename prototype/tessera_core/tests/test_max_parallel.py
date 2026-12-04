"""max_parallel (rooms): at most N meetings of a course at overlapping times. Translator, independent checker,
plain-English text and extraction of the department's note. Invented data only; the LLM is faked."""

import copy

from agent.describe import describe
from agent.extract import extract
from core.checker import check
from core.input_check import check_constraints
from core.solve import solve
from core.term import TimeOption, load_term
from tests.test_agent import FakeLLM, c
from tests.test_core import con
from tests.test_pools import POOLS

NOTE = "for ece 321L no two sections can be given at the same time as there is only one room to do the lab in"


def term(n_sections: int) -> dict:
    """One course "L" with n lab sections; every lab has the same three possible times (Mon/Tue/Wed 14:00)."""
    t = copy.deepcopy(POOLS)
    t["courses"] = [{"id": "L", "pool": [], "components": [{"kind": "lab", "slot_kinds": ["LAB"]}],
                     "sections": [{"id": f"L-{i}"} for i in range(1, n_sections + 1)]}]
    return t


def most_at_once(res) -> int:
    rows = [r for r in res["timetable"] if r["course"] == "L"]
    return max(sum(1 for r in rows if r["time"] == x["time"]) for x in rows)


def test_solver_max_1_puts_every_section_at_its_own_time():
    res = solve(term(3), [con("R", "max_parallel", course_id="L", max=1)], time_limit=10)
    assert res["status"] == "SOLVED" and most_at_once(res) == 1 and res["check"]["passed"]


def test_solver_max_1_with_too_few_times_is_refused_before_solving():
    res = solve(term(4), [con("R", "max_parallel", course_id="L", max=1)], time_limit=10)
    assert res["status"] == "INVALID_INPUT" and "4 sections but only 3 slots" in res["errors"][0]  # said, not solved


def test_solver_max_2_allows_two_but_never_three():
    res = solve(term(6), [con("R", "max_parallel", course_id="L", max=2)], time_limit=10)
    assert res["status"] == "SOLVED" and most_at_once(res) == 2 and res["check"]["passed"]


def test_checker_counts_meetings_at_once_on_its_own():
    t = load_term(term(3))
    same, other = TimeOption("M", 840, 1005), TimeOption("T", 840, 1005)
    tt = {m.id: same if i < 2 else other for i, m in enumerate(t.meetings)}  # two at once, one apart
    assert any(p.startswith("R:") for p in check(t, [con("R", "max_parallel", course_id="L", max=1)], tt, {})["problems"])
    assert not any(p.startswith("R:") for p in check(t, [con("R", "max_parallel", course_id="L", max=2)], tt, {})["problems"])
    tt = {m.id: same for m in t.meetings}  # three at once
    assert any(p.startswith("R:") for p in check(t, [con("R", "max_parallel", course_id="L", max=2)], tt, {})["problems"])


def test_input_check_and_text():
    raw = term(2)
    assert check_constraints([con("R", "max_parallel", course_id="L", max=1)], raw) == []
    assert check_constraints([con("R", "max_parallel", course_id="L", max=0)], raw)
    assert check_constraints([con("R", "max_parallel", course_id="ZZZ", max=1)], raw)
    assert check_constraints([con("R", "max_parallel", hard=False, weight=3, course_id="L", max=1)], raw) == []  # soft allowed
    assert describe(con("R", "max_parallel", course_id="EECE 321L", max=1)) == "at most 1 section of EECE 321L at a time (rooms)"
    assert describe(con("R", "max_parallel", course_id="EECE 321L", max=2)) == "at most 2 sections of EECE 321L at a time (rooms)"


def test_the_department_note_becomes_max_parallel():
    raw = term(2)
    raw["courses"][0]["id"] = "EECE 321L"
    raw["courses"][0]["sections"] = [{"id": f"EECE 321L-{i}"} for i in (1, 2)]
    llm = FakeLLM([{"constraints": [{**c("max_parallel", course_id="EECE 321L", max=1), "source": NOTE}]}])
    ex = extract(NOTE, raw, llm)
    assert not ex["rejected"] and ex["constraints"][0]["type"] == "max_parallel"
    assert ex["constraints"][0]["params"] == {"course_id": "EECE 321L", "max": 1}
    sent = " ".join(m["content"] for _, msgs in llm.calls for m in msgs)
    assert NOTE in sent and "max_parallel" in sent  # the note goes out as written; the type is in the vocabulary


# ------------------------------------------------------------------ max "auto", soft, the capacity warning
# Found on the real term: "dont put two sections at the same time unless there are more sections than the slots"
# became a hard max 1 (condition dropped): 13 sections, 10 slots -> impossible.
AUTO_NOTE = "for eece 321L dont put two sections at the same time unless there are more sections than the slots"


def test_auto_is_sections_over_slots_and_solves():
    # L: lab Mon/Tue/Wed at 14:00 = 3 slots; 4 sections -> at most 2 at a time
    res = solve(term(4), [con("R", "max_parallel", course_id="L", max="auto")], time_limit=10)
    assert res["status"] == "SOLVED" and most_at_once(res) == 2 and res["check"]["passed"]
    res = solve(term(3), [con("R", "max_parallel", course_id="L", max="auto")], time_limit=10)
    assert res["status"] == "SOLVED" and most_at_once(res) == 1  # recomputed: 3 sections / 3 slots


def test_a_hard_max_that_cant_fit_is_said_before_solving():
    rule = con("R", "max_parallel", course_id="L", max=1)
    errs = check_constraints([rule], term(4))
    assert errs and "4 sections but only 3 slots" in errs[0] and "auto" in errs[0]
    res = solve(term(4), [rule], time_limit=10)
    assert res["status"] == "INVALID_INPUT" and "can't fit" in res["errors"][0]  # no failed solve
    assert check_constraints([con("R", "max_parallel", course_id="L", max="auto")], term(4)) == []
    assert check_constraints([con("R", "max_parallel", course_id="L", max="two")], term(4))


def test_soft_max_costs_each_extra_section():
    rule = con("R", "max_parallel", hard=False, weight=3, course_id="L", max=1)
    assert check_constraints([rule], term(4)) == []  # soft: no capacity error
    res = solve(term(4), [rule], time_limit=10)
    assert res["status"] in ("SOLVED", "SOLVED_TIME_LIMIT") and most_at_once(res) == 2  # one slot shared, not more
    res = solve(term(3), [rule], time_limit=10)
    assert most_at_once(res) == 1


def test_auto_text():
    r = con("R", "max_parallel", course_id="EECE 321L", max="auto")
    assert describe({**r, "auto": {"sections": 13, "slots": 10}}) == \
        "at most 2 sections of EECE 321L at a time (auto: 13 sections / 10 slots)"
    assert "(auto)" in describe(r)


def test_the_unless_note_is_told_to_fill_every_slot_first():
    # "unless there are more sections than slots" = every slot used before any gets a second section:
    # count per slot floor..ceil, not max "auto" (which allows empty slots next to doubled ones).
    raw = term(2)
    raw["courses"][0]["id"] = "EECE 321L"
    raw["courses"][0]["sections"] = [{"id": f"EECE 321L-{i}"} for i in (1, 2)]
    want = {"course_id": "EECE 321L", "part": "lab", "per": "slot", "min": "floor(sections/slots)", "max": "ceil(sections/slots)"}
    llm = FakeLLM([{"constraints": [{**c("count", **want), "source": AUTO_NOTE}]}])
    ex = extract(AUTO_NOTE, raw, llm)
    system = llm.calls[0][1][0]["content"]
    assert "Never drop a condition or exception" in system
    assert "floor(sections/slots)" in system and '-> max_parallel with max "auto"' not in system

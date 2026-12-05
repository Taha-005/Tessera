"""count: sections of a part per slot / day / start between min and max, numbers or formulas. Invented data."""

from collections import Counter

from agent.describe import describe
from agent.extract import VOCAB, extract
from core.checker import check
from core.input_check import check_constraints
from core.solve import solve
from core.term import TimeOption, load_term
from core.translate import resolve_auto
from tests.test_agent import FakeLLM, c
from tests.test_core import con

BALANCED = {"course_id": "EECE 321L", "part": "lab", "per": "slot",
            "min": "floor(sections/slots)", "max": "ceil(sections/slots)"}
NOTE = "for eece 321L dont put two sections at the same time unless there are more sections than the slots"


def term(n: int) -> dict:
    """EECE 321L: one 165-minute lab, any weekday at 11:00 or 14:00 = 10 slots."""
    return {"term": "t", "instructors": [],
            "slot_kinds": {"day_165": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165,
                                       "starts": ["08:00", "11:00", "14:00"]}},
            "courses": [{"id": "EECE 321L", "pool": [], "components": [
                {"kind": "lab", "name": "lab", "slot_kinds": ["day_165"], "teacher": "ta", "starts": ["11:00", "14:00"]}],
                "sections": [{"id": f"EECE 321L-{i}"} for i in range(1, n + 1)]}]}


def per_slot(res) -> Counter:
    return Counter(r["time"] for r in res["timetable"] if r["course"] == "EECE 321L")


def test_13_sections_10_slots_every_slot_used_3_doubled():
    res = solve(term(13), [con("K", "count", **BALANCED)], time_limit=20)
    assert res["status"].startswith("SOLVED") and res["check"]["passed"]
    n = per_slot(res)
    assert len(n) == 10 and sorted(n.values()) == [1] * 7 + [2] * 3


def test_8_sections_10_slots_one_each():
    res = solve(term(8), [con("K", "count", **BALANCED)], time_limit=20)
    assert res["status"].startswith("SOLVED") and sorted(per_slot(res).values()) == [1] * 8


def test_only_one_room_and_fridays():
    res = solve(term(6), [con("K", "count", course_id="EECE 321L", part="lab", per="slot", max=1),
                          con("F", "count", course_id="EECE 321L", part="lab", per="day", days="F", min=2)],
                time_limit=20)
    assert res["status"].startswith("SOLVED") and max(per_slot(res).values()) == 1
    assert sum(1 for t in per_slot(res).elements() if t.startswith("F ")) >= 2


def test_checker_evaluates_on_its_own():
    raw = term(3)
    t = load_term(raw)
    [k] = resolve_auto(raw, [con("K", "count", course_id="EECE 321L", part="lab", per="slot", max=1)])
    tt = {m.id: TimeOption("M", 660, 825) for m in t.meetings}  # all three Monday 11:00
    assert any(p.startswith("K:") for p in check(t, [k], tt, {})["problems"])


def test_formula_errors_are_rejected():
    raw = term(3)
    ok = con("K", "count", **BALANCED)
    assert check_constraints([ok], raw) == []
    for bad in ({"max": "__import__('os')"}, {"max": "sections ** 2"}, {"max": "rooms/2"}, {"min": "floor(1,2)"},
                {"max": "ceil("}, {"per": "week"}, {"min": None, "max": None}, {"days": "FX"}):
        assert check_constraints([con("K", "count", **{**BALANCED, **bad})], raw), bad


def test_text_has_the_numbers():
    [k] = resolve_auto(term(13), [con("K", "count", **BALANCED)])
    assert describe(k) == ("1 to 2 sections of EECE 321L lab per time slot "
                           "(13 sections, 10 slots: floor(sections/slots) .. ceil(sections/slots))")
    assert describe(con("F", "count", course_id="EECE 321L", part="lab", per="day", days="F", min=2)) == \
        "at least 2 sections of EECE 321L lab per day (F)"


def test_extraction_composes_count():
    assert "- count:" in VOCAB and "floor(sections/slots)" in VOCAB
    llm = FakeLLM([{"constraints": [{**c("count", **BALANCED), "source": NOTE}]}])
    ex = extract(NOTE, term(13), llm)
    assert not ex["rejected"] and ex["constraints"][0]["params"] == BALANCED and not ex["questions"]
    assert "Prefer composing count over asking" in llm.calls[0][1][0]["content"]

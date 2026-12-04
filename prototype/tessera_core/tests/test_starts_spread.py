"""allowed_starts and spread rule types, the generated vocabulary, the note context and the lookup tools.
Invented data only; the LLM is faked."""

import copy
import json
from collections import Counter

from sqlalchemy import select

from agent.describe import describe
from agent.extract import VOCAB, extract, note_context
from agent.names import PrivateLLM, Pseudonyms
from agent.vocab import DOCS
from core.checker import check
from core.input_check import SCHEMAS, check_constraints
from core.solve import solve
from core.term import TimeOption, load_term
from core.translate import GROUPS, TIME_FILTERS
from db import llm_log
from db.engine import transaction
from db.models import LlmCall
from tests.db_helpers import _template, add_term, db  # noqa: F401  (fixtures)
from tests.test_agent import FakeLLM, c
from tests.test_core import con
from tests.test_db_logs import fake_llm

NOTE = ("for eece 321L it can be given MWFTR at 11 and at 2. "
        "Distribute the section on all the possible slots as much as you can")
STARTS = {"course_id": "EECE 321L", "part": "lab", "days": "MTWRF", "starts": ["11:00", "14:00"]}
SPREAD = {"course_id": "EECE 321L", "part": "lab"}


def term(n: int = 6, starts: list[str] | None = None) -> dict:
    """EECE 321L: one 165-minute lab, any weekday, department starts 08:00 / 11:00 / 14:00 / 17:00."""
    lab = {"kind": "lab", "name": "lab", "slot_kinds": ["day_165"], "teacher": "ta"}
    if starts is not None:
        lab["starts"] = starts
    return {"term": "t", "instructors": ["x"],
            "slot_kinds": {"day_165": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165,
                                       "starts": ["08:00", "11:00", "14:00", "17:00"]}},
            "courses": [{"id": "EECE 321L", "pool": [], "components": [lab],
                         "sections": [{"id": f"EECE 321L-{i}"} for i in range(1, n + 1)]}]}


def placed(res) -> list[str]:
    return [r["time"] for r in res["timetable"] if r["course"] == "EECE 321L"]


# ------------------------------------------------------------------ vocabulary

def test_every_type_the_solver_accepts_is_in_the_vocab():
    for t in set(TIME_FILTERS) | set(GROUPS) | set(SCHEMAS):
        assert f"- {t}:" in VOCAB, t
        assert t in DOCS, t  # meaning + one example per type
    assert '"321L can be given MWFTR at 11 and at 2"' in VOCAB.replace("e.g. ", "")


# ------------------------------------------------------------------ allowed_starts

def test_allowed_starts_widens_the_setting_and_keeps_only_those_days_and_times():
    raw = term(4, starts=["17:00"])  # the course setting allows only 17:00
    rule = con("S", "allowed_starts", course_id="EECE 321L", part="lab", days="MW", starts=["11:00"])
    res = solve(raw, [rule], time_limit=10)
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    assert all(t.split()[0] in ("M", "W") and "11:00" in t for t in placed(res))


def test_allowed_starts_checker_and_input_check():
    raw = term(2)
    t = load_term(raw)
    rule = con("S", "allowed_starts", **STARTS)
    tt = {m.id: TimeOption("M", 480, 645) for m in t.meetings}  # 08:00: not allowed
    assert any(p.startswith("S:") for p in check(t, [rule], tt, {})["problems"])
    tt = {m.id: TimeOption("R", 840, 1005) for m in t.meetings}  # Thursday 14:00: allowed
    assert not any(p.startswith("S:") for p in check(t, [rule], tt, {})["problems"])
    assert check_constraints([rule], raw) == []
    for bad in ({**STARTS, "part": "lecture"}, {**STARTS, "days": "MTWRFS"}, {**STARTS, "starts": ["10:00"]}):
        assert check_constraints([con("S", "allowed_starts", **bad)], raw)
    assert check_constraints([con("S", "allowed_starts", hard=False, weight=3, **STARTS)], raw)  # hard only


# ------------------------------------------------------------------ spread

def test_spread_puts_sections_evenly_over_days_and_start_times():
    cs = [con("S", "allowed_starts", **STARTS), con("D", "spread", hard=False, weight=3, **SPREAD)]
    res = solve(term(10), cs, time_limit=20)
    assert res["status"] in ("SOLVED", "SOLVED_TIME_LIMIT") and res["check"]["passed"]
    days = Counter(t.split()[0] for t in placed(res))
    starts = Counter(t.split()[1].split("-")[0] for t in placed(res))
    assert sorted(days.values()) == [2, 2, 2, 2, 2] and sorted(starts.values()) == [5, 5]


def test_spread_is_soft_only_and_reads_well():
    raw = term(2)
    assert check_constraints([con("D", "spread", hard=False, weight=3, **SPREAD)], raw) == []
    assert check_constraints([con("D", "spread", **SPREAD)], raw)
    assert describe(con("S", "allowed_starts", **STARTS)) == "EECE 321L lab starts only MTWRF at 11:00, 14:00"
    assert "Spread EECE 321L lab sections evenly" in describe(con("D", "spread", hard=False, weight=3, **SPREAD))


# ------------------------------------------------------------------ extraction: context, tools, the note

def test_the_321L_note_gives_two_rules_and_no_question():
    llm = FakeLLM([{"constraints": [{**c("allowed_starts", **STARTS), "source": NOTE},
                                    {**c("spread", hard=False, weight=3, **SPREAD), "source": NOTE}]}])
    ex = extract(NOTE, term(6), llm)
    assert [x["type"] for x in ex["constraints"]] == ["allowed_starts", "spread"]
    assert not ex["rejected"] and not ex["questions"] and len(llm.calls) == 1
    sent = llm.calls[0][1][1]["content"]
    ctx = note_context(NOTE, term(6))["courses_mentioned"][0]
    assert ctx["parts"][0]["minutes"] == [165] and ctx["parts"][0]["department_starts"][1] == "11:00"
    assert '"minutes": [' in sent and '"slot_grid"' in sent  # the lab's length is given: nothing to ask


def test_lookup_tools_answer_from_the_term_data():
    llm = FakeLLM([{"tool_calls": [{"name": "get_course", "args": {"code": "321l"}}, {"name": "get_slots"},
                                   {"name": "get_professor", "args": {"code": "x"}}]},
                   {"constraints": [c("allowed_starts", **STARTS)]}])
    ex = extract(NOTE, term(2), llm)
    assert [s for s, _ in llm.calls] == ["extract", "extract_tools"]
    results = json.loads(llm.calls[1][1][-1]["content"].split("\n")[1])
    assert results[0]["result"]["course"] == "EECE 321L" and "day_165" in results[1]["result"]
    assert results[2]["result"] == {"can_teach": [], "sections": []}
    assert ex["constraints"][0]["type"] == "allowed_starts"


def test_unsupported_only_after_the_rule_types_were_looked_at():
    llm = FakeLLM([{"constraints": [c("unsupported")]}, {"constraints": [c("allowed_starts", **STARTS)]}])
    ex = extract(NOTE, term(2), llm)
    assert len(llm.calls) == 2 and '"type": "allowed_starts"' in llm.calls[1][1][-1]["content"]
    assert ex["constraints"][0]["type"] == "allowed_starts"


def test_tool_calls_are_in_the_ai_call_records_with_names_hidden(db, monkeypatch):
    add_term()
    raw = copy.deepcopy(term(2))
    raw["instructors"] = ["Testperson"]
    raw["courses"][0]["pool"] = ["Testperson"]
    inner = fake_llm(monkeypatch, [{"tool_calls": [{"name": "get_professor", "args": {"code": "P01"}}]},
                                   {"constraints": []}], llm_log.recorder("202710"))
    extract("Testperson: " + NOTE, raw, PrivateLLM(inner, Pseudonyms(["Testperson"])))
    with transaction() as s:
        rows = list(s.scalars(select(LlmCall).order_by(LlmCall.id)))
    assert [r.step for r in rows] == ["extract", "extract_tools"]
    assert "get_professor" in rows[1].sent_text and "EECE 321L" in rows[1].sent_text
    assert "Testperson" not in rows[0].sent_text + rows[1].sent_text

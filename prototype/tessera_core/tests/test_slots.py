"""Available slots: a professor teaches only inside one of their windows (any number of windows)."""

import copy
import json

from agent.describe import describe
from api.cards import migrate_card
from api.workspace import Store
from core.checker import check
from core.input_check import check_constraints
from core.term import TimeOption, load_term
from tests.test_core import con
from tests.test_pools import POOLS, run
from tests.test_read_all import Fake, make, notes

TWO = [{"days": "TR", "start": "09:30", "end": "10:45"}, {"days": "TR", "start": "14:00", "end": "15:15"}]


def test_meetings_fit_inside_one_window_and_the_checker_agrees():
    cs = [con("W", "instructor_windows", instructor_id="p", windows=[TWO[0]]),
          con("F", "fixed_section", section_id="A-1", instructor_id="p")]
    res = run(cs)
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    mine = [r for r in res["timetable"] if r["instructor"] == "p"]
    assert mine and all(r["days"] == "TR" and r["start"] == 570 for r in mine)
    term = load_term(copy.deepcopy(POOLS))
    tt = {m.id: TimeOption("MWF", 480, 530) for m in term.meetings}
    who = {m.id: ("p" if m.id == term.meetings[0].id else None) for m in term.meetings}
    assert any("available slots" in x for x in check(term, cs[:1], tt, who)["problems"])


def test_windows_are_input_checked_and_described():
    bad = [con("W", "instructor_windows", instructor_id="p", windows=[{"days": "TX", "start": "10:00", "end": "09:00"}])]
    assert check_constraints(bad, POOLS)
    ok = con("W", "instructor_windows", instructor_id="p", windows=TWO)
    assert not check_constraints([ok], POOLS)
    assert describe(ok) == "p MUST teach only within: TR 09:30-10:45 or TR 14:00-15:15"


def test_old_not_before_after_becomes_one_window():
    c = {"fields": {"days": ["TR"], "not_before": "10:00"}, "from": {"not_before": "hand"}}
    assert migrate_card(c)
    assert c["fields"] == {"days": ["TR"], "slots": [{"days": "TR", "start": "10:00", "end": "20:00"}]}
    assert c["from"] == {"slots": "hand"}
    c = {"fields": {"not_after": "16:00", "window_days": "F"}, "from": {}}
    migrate_card(c)
    assert c["fields"]["slots"] == [{"days": "F", "start": "08:00", "end": "16:00"}]


def test_workspace_load_migrates_cards_and_their_rules(tmp_path):
    p = tmp_path / "ws.json"
    p.write_text(json.dumps({"cards": {"p": {"notes": "", "status": "idle", "fields": {"not_before": "10:00"},
                                             "from": {"not_before": "hand"}}}}), encoding="utf-8")
    ws = Store(p).ws
    assert ws["cards"]["p"]["fields"]["slots"] == [{"days": "MTWRF", "start": "10:00", "end": "20:00"}]
    assert [r["type"] for r in ws["rules"] if r.get("card") == "p"] == ["instructor_windows"]


def test_example_note_becomes_two_windows(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"], "slots": TWO}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "he gives tr only, 9.30 till 10.45 or 2 till 3.15")
    ws = c.post("/api/cards/read-all").json()
    assert ws["cards"]["Nassar"]["fields"]["slots"] == TWO
    assert "two TR slots" in json.dumps(fake.sent[0])  # the prompt explains this exact shape


def test_a_reread_drops_fields_the_notes_no_longer_say(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"], "max_load": 3}}]},
                 {"cards": [{"code": "P01", "fields": {"days": ["TR"]}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "TR only, at most 3")
    c.post("/api/cards/read-all")
    notes(c, "Nassar", "TR only")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["fields"] == {"days": ["TR"]} and "max_load" not in k["from"]


def test_answering_a_card_question_rereads_with_the_answer(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"]}, "questions": ["Does 'late' mean after 16:00?"]}]},
                 {"cards": [{"code": "P01", "fields": {"days": ["TR"], "slots": [{"days": "TR", "start": "16:00", "end": "20:00"}]}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "TR only, late")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["status"] == "needs" and k["questions"] == ["Does 'late' mean after 16:00?"]
    k = c.post("/api/cards/Nassar/answer", json={"question": k["questions"][0], "answer": "yes, Nassar starts at 16:00"}).json()["cards"]["Nassar"]
    assert k["answers"][0]["answer"] == "yes, Nassar starts at 16:00" and k["questions"] == []
    assert k["fields"]["slots"] == [{"days": "TR", "start": "16:00", "end": "20:00"}] and k["from"]["slots"] == "notes"
    sent = json.dumps(fake.sent[1])
    assert "starts at 16:00" in sent and "Nassar" not in sent and "late" in sent  # note + answer go back, name hidden


def test_a_slot_outside_the_days_field_is_flagged():
    from api.cards import card_checks
    ws = {"slot_kinds": {}, "courses": [], "cards": {"p": {"fields": {"days": ["TR"], "slots": [{"days": "F", "start": "14:00", "end": "17:00"}]}}}}
    assert "outside the days field" in card_checks(ws)["p"][0]


def test_the_agent_only_asks_about_what_the_note_says(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"], "slots": TWO},
                             "questions": ["What is P01's maximum teaching load (max_load)?",
                                           "Which courses can P01 teach?"]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "he gives tr only, 9.30 till 10.45 or 2 till 3.15")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["questions"] == [] and k["status"] == "done"  # the note says nothing about load or courses
    assert "Never ask about a field the" in json.dumps(fake.sent[0])


def test_a_question_about_something_the_note_says_is_kept(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"]}, "questions": ["How many classes is a lighter load?"]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "TR only, wants a lighter load")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["questions"] == ["How many classes is a lighter load?"] and k["status"] == "needs"

"""A rule about one professor that a card field can hold goes on the card, so the card shows it: the assistant
fills the card instead of adding a separate rule, and an existing rule can be moved onto the card."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from api import tools as T
from api.cards import card_patch
from api.main import create_app


def rule(t, hard=True, weight=None, **params):
    return {"type": t, "hard": hard, "weight": weight, "params": {"instructor_id": "a", **params}}


@pytest.mark.parametrize("r, fields, patch", [
    (rule("instructor_days", allowed_patterns=["TR"]), {}, {"days": ["TR"]}),
    (rule("instructor_days", False, 4, allowed_patterns=["MWF"]), {}, {"preference": {"kind": "days", "days": ["MWF"], "weight": 4}}),
    (rule("instructor_time_window", False, 2, latest="12:00"), {}, {"preference": {"kind": "mornings", "weight": 2}}),
    (rule("instructor_time_window", False, None, earliest="12:00"), {}, {"preference": {"kind": "afternoons", "weight": 3}}),
    (rule("max_load", max=4), {}, {"max_load": 4}),
    (rule("teach_count", course_id="EECE 310", max=2), {"counts": {"EECE 310": {"max_students": 40}}},
     {"counts": {"EECE 310": {"max_students": 40, "max": 2}}}),
    (rule("instructor_blocked", days="M", start="14:00", end="16:00"), {"blocked": [{"days": "F", "start": "08:00", "end": "19:00"}]},
     {"blocked": [{"days": "F", "start": "08:00", "end": "19:00"}, {"days": "M", "start": "14:00", "end": "16:00"}]}),
    (rule("instructor_windows", windows=[{"days": "TR", "start": "09:30", "end": "10:45"}]), {},
     {"slots": [{"days": "TR", "start": "09:30", "end": "10:45"}]}),
])
def test_rules_the_card_can_hold(r, fields, patch):
    assert card_patch(r, fields) == patch


@pytest.mark.parametrize("r", [
    rule("instructor_time_window", earliest="10:00"),              # "not before 10": no card field
    rule("instructor_time_window", False, 3, earliest="10:00"),    # a preference other than mornings/afternoons
    rule("instructor_days", days="TR", allowed_patterns=["TR"]),   # extra params
    {**rule("instructor_days", allowed_patterns=["TR"]), "scope": "permanent"},  # copied to next term: stays a rule
    {"type": "max_load", "hard": True, "params": {"max": 3}},      # nobody named
])
def test_rules_that_stay_rules(r):
    assert card_patch(r, {}) is None


def test_count_for_a_course_not_on_the_card_stays_a_rule():
    r = rule("teach_count", course_id="EECE 320", max=2)
    assert card_patch(r, {}, teaches=["EECE 310"]) is None
    assert card_patch(r, {}, teaches=["EECE 320"]) == {"counts": {"EECE 320": {"max": 2}}}


@pytest.fixture
def client(tmp_path):
    c = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    c.post("/api/workspace/example", json={"which": "hard"})
    return c


def test_assistant_fills_the_card_instead_of_a_rule(client):
    ws = copy.deepcopy(client.app.state.store.ws)
    before = len(ws["rules"])
    after, res = T.run_changes(ws, [
        {"tool": "add_rule", "args": {"type": "instructor_days", "params": {"instructor_id": "a", "allowed_patterns": ["TR"]}}},
        {"tool": "add_rule", "args": {"type": "instructor_time_window", "params": {"instructor_id": "a", "earliest": "10:00"}}},
    ], stop=False)
    assert all(r["ok"] for r in res), [r["error"] for r in res]
    assert after["cards"]["a"]["fields"]["days"] == ["TR"]
    added = [r for r in after["rules"][before:] if r.get("origin") != "card"]
    assert [r["type"] for r in added] == ["instructor_time_window"]  # only what the card can't hold
    assert any(r.get("card") == "a" and r["type"] == "instructor_days" for r in after["rules"])


def test_move_rule_to_card(client):
    ws = client.post("/api/rules", json={"type": "instructor_days", "params": {"instructor_id": "a", "allowed_patterns": ["TR"]}}).json()
    ws = client.post("/api/rules", json={"type": "instructor_time_window", "params": {"instructor_id": "a", "earliest": "10:00"}}).json()
    days, window = [r for r in ws["rules"] if r["params"].get("instructor_id") == "a" and r["origin"] != "card"]
    assert days["fits_card"] and not window["fits_card"]

    ws = client.post("/api/cards/a/move-rule", json={"rule_id": days["id"]}).json()
    assert ws["cards"]["a"]["fields"]["days"] == ["TR"] and ws["cards"]["a"]["from"]["days"] == "hand"
    assert days["id"] not in [r["id"] for r in ws["rules"]]
    assert any(r.get("card") == "a" and r["type"] == "instructor_days" for r in ws["rules"])

    assert client.post("/api/cards/a/move-rule", json={"rule_id": window["id"]}).status_code == 422
    assert client.post("/api/cards/b/move-rule", json={"rule_id": window["id"]}).status_code == 404
    assert window["id"] in [r["id"] for r in client.get("/api/workspace").json()["rules"]]  # refused: nothing removed


def test_rank_and_employment_inside_fields_still_work(client):
    # Seen in the app: "Eid is a lecturer and full time" -> edit_card(fields={"employment": "Full-time"}) was refused
    ws = copy.deepcopy(client.app.state.store.ws)
    after, res = T.run_changes(ws, [{"tool": "edit_card", "args": {"name": "a", "fields": {"rank": "Lecturer", "employment": "full time"}}}], stop=False)
    assert res[0]["ok"], res[0]["error"]
    assert after["cards"]["a"]["rank"] == "Lecturer" and after["cards"]["a"]["employment"] == "Full-time"
    seen = T.call(after, "professor", {"name": "a"})  # the assistant now sees them when it reads the professor
    assert seen["rank"] == "Lecturer" and seen["rank_set_on_card"] and seen["employment"] == "Full-time"
    assert "set it whenever the person states a rank" in T.TOOLS["edit_card"].params["rank"]


def test_days_that_restrict_nothing_are_refused(client):
    # Seen in the demo: "Chami can't teach on Fridays" -> days ["MW", "MWF", "TR"] (MWF has Friday: no restriction)
    ws = copy.deepcopy(client.app.state.store.ws)
    _, res = T.run_changes(ws, [{"tool": "edit_card", "args": {"name": "a", "fields": {"days": ["MW", "MWF", "TR"]}}}], stop=False)
    assert not res[0]["ok"] and "MTWR" in res[0]["error"]
    after, res = T.run_changes(ws, [{"tool": "edit_card", "args": {"name": "a", "fields": {"days": ["MTWR"]}}}], stop=False)
    assert res[0]["ok"] and after["cards"]["a"]["fields"]["days"] == ["MTWR"]

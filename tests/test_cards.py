"""Professor cards: fields become the same rules the notes would; hand edits apply at once."""

import copy

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from tests.test_pools import POOLS


@pytest.fixture
def client(tmp_path):
    c = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    t = copy.deepcopy(POOLS)
    c.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                 "instructors": t["instructors"]})
    return c


def card_rules(ws, name):
    return {r["card_field"]: r for r in ws["rules"] if r.get("card") == name}


def test_hand_edited_fields_become_approved_rules(client):
    ws = client.put("/api/cards/p", json={"fields": {"days": ["TR"], "max_load": 3,
                                                       "preference": {"kind": "mornings", "weight": 2}}}).json()
    r = card_rules(ws, "p")
    assert r["days"]["type"] == "instructor_days" and r["days"]["status"] == "approved"
    assert r["days"]["source"] == "professor card: p" and r["max_load"]["params"]["max"] == 3
    assert r["preference"]["hard"] is False and r["preference"]["weight"] == 2
    assert ws["cards"]["p"]["from"]["days"] == "hand"
    res = client.post("/api/solve", json={}).json()["result"]
    assert res["check"]["passed"] and all(x["days"] == "TR" for x in res["timetable"] if x["instructor"] == "p")


def test_card_edit_is_input_checked(client):
    r = client.put("/api/cards/p", json={"fields": {"slots": [{"days": "TR", "start": "25:00", "end": "26:00"}]}})
    assert r.status_code == 422 and "HH:MM" in r.text


def test_clearing_a_field_removes_its_rule_and_ids_stay_stable(client):
    ws = client.put("/api/cards/p", json={"fields": {"days": ["TR"], "max_load": 3}}).json()
    rid = card_rules(ws, "p")["days"]["id"]
    ws = client.put("/api/cards/p", json={"fields": {"max_load": 4}}).json()
    assert card_rules(ws, "p")["days"]["id"] == rid
    ws = client.put("/api/cards/p", json={"fields": {"days": None}}).json()
    assert "days" not in card_rules(ws, "p")


def test_can_teach_on_the_card_is_the_course_pool(client):
    ws = client.put("/api/cards/r", json={"can_teach": ["A", "S"]}).json()
    pools = {c["id"]: c["pool"] for c in ws["courses"]}
    assert "r" in pools["A"] and "r" in pools["S"]
    ws = client.put("/api/cards/r", json={"can_teach": ["S"]}).json()
    assert "r" not in {c["id"]: c["pool"] for c in ws["courses"]}["A"]
    assert client.put("/api/cards/r", json={"can_teach": ["NOPE"]}).status_code == 422


def test_counts_and_deleting_a_card_rule_clears_the_field(client):
    ws = client.put("/api/cards/p", json={"fields": {"counts": {"A": {"exact": 3}}}}).json()
    r = card_rules(ws, "p")["counts"]
    assert r["type"] == "teach_count" and r["params"]["exact"] == 3
    ws = client.delete(f"/api/rules/{r['id']}").json()
    assert "counts" not in ws["cards"]["p"]["fields"] and "counts" not in card_rules(ws, "p")


def test_rank_and_employment_are_saved_on_the_card(client):
    ws = client.put("/api/cards/p", json={"rank": "Lecturer", "employment": "Part-time"}).json()
    p = next(x for x in ws["professors"] if x["name"] == "p")
    assert p["rank"] == "Lecturer" and p["employment"] == "Part-time"
    ws = client.put("/api/cards/p", json={"rank": "", "employment": ""}).json()
    p = next(x for x in ws["professors"] if x["name"] == "p")
    assert p["rank"] is None and p["employment"] is None
    assert client.put("/api/cards/p", json={"employment": "sometimes"}).status_code == 422

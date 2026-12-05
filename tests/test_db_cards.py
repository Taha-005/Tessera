"""Data foundation B4: cards keyed by person, the faculty file wins for rank and full/part time, choices and
stale-field decisions kept. Invented data only."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import create_app
from db import reference as ref
from db.engine import transaction
from db.models import Person


def client() -> TestClient:
    return TestClient(create_app(None, lambda: None))


def people():
    with transaction() as s:
        a = ref.add_person(s, "Testperson", "Alice", "Professor", "full_time").id
        b = ref.add_person(s, "Sampleton", "Carla", "Lecturer", "part_time").id
    return a, b


def test_cards_get_person_id_and_unmatched_keep_their_name():
    a, _ = people()
    c = client()
    c.put("/api/cards/Testperson", json={"notes": "mornings"})
    ws = c.put("/api/cards/Unknown Visitor", json={"notes": "visiting"}).json()
    assert ws["cards"]["Testperson"]["person_id"] == a
    assert ws["cards"]["Unknown Visitor"]["person_id"] is None
    with transaction() as s:   # the visitor joins the faculty list later: found on the next load
        v = ref.add_person(s, "Visitor", "Unknown", "Lecturer", "part_time").id
    c.app.state.store.reload()
    assert c.get("/api/workspace").json()["cards"]["Unknown Visitor"]["person_id"] == v


def test_an_older_card_value_is_replaced_by_the_faculty_file():
    people()
    c = client()
    store = c.app.state.store
    with store.lock:   # an old card (value from before the last faculty import, no date)
        store.ws["cards"]["Testperson"] = {"notes": "", "status": "idle", "error": None, "fields": {}, "from": {},
                                           "rank": "Lecturer", "history": [{"text": "old", "at": "2020-01-01T00:00:00+00:00"}]}
    import json
    store._stored["cards"] = json.dumps({"Testperson": {"rank": "Lecturer"}})  # stored like that already
    with store.lock:
        store.save()
    card = c.get("/api/workspace").json()["cards"]["Testperson"]
    assert card["rank"] == "Professor" and "faculty_check" not in card
    log = [r for r in c.get("/api/db/log").json() if r["what"] == "card"]
    assert log[0]["before"] == {"rank": "Lecturer"} and log[0]["after"] == {"rank": "Professor", "flagged": False}


def test_a_newer_card_value_is_flagged_and_a_person_chooses():
    a, b = people()
    c = client()
    ws = c.put("/api/cards/Testperson", json={"rank": "Associate Professor"}).json()
    card = ws["cards"]["Testperson"]
    assert card["rank"] == "Professor"   # the faculty file wins meanwhile
    flag = card["faculty_check"]["rank"]
    assert flag["card_value"] == "Associate Professor" and flag["faculty_value"] == "Professor"
    r = c.post("/api/db/workspace/cards/Testperson/keep", json={"field": "rank", "keep": "card"},
               headers={"X-Tessera-Client": "tab-1"})
    assert r.status_code == 200, r.text
    card = r.json()["cards"]["Testperson"]
    assert card["rank"] == "Associate Professor" and "faculty_check" not in card
    assert card["faculty_decisions"][0] | {"at": None} == {"field": "rank", "kept": "card", "value": "Associate Professor",
                                                          "other": "Professor", "who": "tab-1", "at": None}
    with transaction() as s:
        assert s.get(Person, a).rank == "Associate Professor"
    # employment: keep the faculty value
    ws = c.put("/api/cards/Sampleton", json={"employment": "Full-time"}).json()
    assert ws["cards"]["Sampleton"]["faculty_check"]["employment"]["faculty_value"] == "Part-time"
    card = c.post("/api/db/workspace/cards/Sampleton/keep", json={"field": "employment", "keep": "faculty"}).json()["cards"]["Sampleton"]
    assert card["employment"] == "Part-time" and card["faculty_decisions"][0]["kept"] == "faculty"
    with transaction() as s:
        assert s.get(Person, b).kind == "part_time"
    log = [r for r in c.get("/api/db/log").json() if r["what"] == "card" and r["action"] == "update" and "kept" in (r["after"] or {})]
    assert len(log) == 2
    assert c.post("/api/db/workspace/cards/Sampleton/keep", json={"field": "employment", "keep": "faculty"}).status_code == 404


def test_keeping_an_unknown_rank_is_refused_and_nothing_changes():
    a, _ = people()
    c = client()
    c.put("/api/cards/Testperson", json={"rank": "Wizard"})
    r = c.post("/api/db/workspace/cards/Testperson/keep", json={"field": "rank", "keep": "card"})
    assert r.status_code == 422 and "not a known rank" in r.json()["detail"]
    with transaction() as s:
        assert s.get(Person, a).rank == "Professor"
    assert c.get("/api/workspace").json()["cards"]["Testperson"]["faculty_check"]["rank"]["card_value"] == "Wizard"


def test_stale_field_decision_is_kept_with_who_and_when():
    c = client()
    c.put("/api/offering", json={"term_name": "x", "slot_kinds": {}, "instructors": ["Testperson"], "courses": []})
    store = c.app.state.store
    with store.lock:
        store.ws["cards"]["Testperson"] = {"notes": "", "status": "needs", "error": None, "fields": {"max_load": 2},
                                           "from": {"max_load": "approved"}, "stale": ["max_load"]}
        store.save()
    ws = c.post("/api/cards/Testperson/stale", json={"field": "max_load", "keep": False},
                headers={"X-Tessera-Client": "tab-9"}).json()
    d = ws["cards"]["Testperson"]["stale_decisions"]
    assert d[0]["field"] == "max_load" and d[0]["decision"] == "remove" and d[0]["who"] == "tab-9" and d[0]["at"]

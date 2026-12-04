"""Data foundation B2: rule scope, the rank's required load as the full-timer target. Invented data only."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.defaults import targets
from api.main import create_app
from db import reference as ref
from db import rules as R
from db.engine import transaction
from db.errors import NotFound, Refused


def client() -> TestClient:
    return TestClient(create_app(None, lambda: None))


@pytest.mark.parametrize("rule, scope", [
    ({"origin": "defaults", "type": "component_time_window"}, "permanent"),
    ({"origin": "card", "type": "instructor_days"}, "permanent"),
    ({"origin": "form", "type": "course_days"}, "permanent"),         # course format
    ({"origin": "form", "type": "clash_exception"}, "permanent"),     # sections allowed to share times
    ({"origin": "agent", "type": "course_days"}, "this_term"),        # read from this term's notes
    ({"origin": "answer", "type": "instructor_days"}, "this_term"),
    ({"origin": "card_other", "type": "no_clash_group"}, "this_term"),
    ({"origin": "plan", "type": "no_clash_group"}, "this_term"),       # cohort rules: rebuilt each term
    ({"origin": "import", "type": "no_clash_group"}, "this_term"),
    ({"origin": "form", "type": "cohort_overlap"}, "this_term"),
    ({"origin": "form", "type": "instructor_time_window"}, "this_term"),  # a one-off rule by hand
])
def test_default_scope(rule, scope):
    assert R.default_scope(rule) == scope


def test_every_rule_gets_a_scope_and_the_old_name_is_read():
    ws = {"rules": [{"id": "D1", "origin": "defaults", "type": "day_balance"},
                    {"id": "H1", "origin": "form", "type": "course_days", "scope": "term"},
                    {"id": "H2", "origin": "form", "type": "course_days", "scope": "this_term"}]}
    R.ensure_scopes(ws)
    assert [r["scope"] for r in ws["rules"]] == ["permanent", "this_term", "this_term"]
    with pytest.raises(Refused):
        R.set_scope(ws, "H1", "forever")
    with pytest.raises(NotFound):
        R.set_scope(ws, "X9", "permanent")


def test_scope_shows_on_rules_and_is_editable():
    c = client()
    r = c.post("/api/rules", json={"type": "course_days", "hard": True,
                                   "params": {"course_id": "EECE 901", "allowed_patterns": ["TR"]}})
    assert r.status_code == 422  # no such course yet: rules are still checked as before
    c.put("/api/offering", json={"term_name": "Fall", "slot_kinds": {}, "courses": [
        {"id": "EECE 901", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": [], "teacher": "section"}],
         "sections": [{"id": "EECE 901-1"}]}]})
    ws = c.post("/api/rules", json={"type": "course_days", "hard": True,
                                    "params": {"course_id": "EECE 901", "allowed_patterns": ["TR"]}}).json()
    rule = ws["rules"][-1]
    assert rule["scope"] == "permanent"
    ws = c.put(f"/api/db/rules/{rule['id']}/scope", json={"scope": "this_term"}).json()
    assert ws["rules"][-1]["scope"] == "this_term"
    assert c.put(f"/api/db/rules/{rule['id']}/scope", json={"scope": "always"}).status_code == 422
    assert c.put("/api/db/rules/H99/scope", json={"scope": "permanent"}).status_code == 404
    # the assistant's "term" is stored as this_term
    ws = c.put(f"/api/rules/{rule['id']}", json={"type": "course_days", "hard": True, "scope": "term",
                                                 "params": {"course_id": "EECE 901", "allowed_patterns": ["TR"]}}).json()
    assert ws["rules"][-1]["scope"] == "this_term"


def test_required_meetings_conversion():
    assert R.required_meetings(None) is None
    assert R.required_meetings(0) == 0
    assert R.required_meetings(3) == 3   # 3 courses = 3 taught lecture / lab-course sections
    with pytest.raises(Refused):
        R.required_meetings(-1)


def _faculty_ws() -> dict:
    return {"instructors": ["Testperson", "Sampleton", "Newcomer"],
            "people": {"Testperson": {"last": "Testperson", "first": "Alice"},
                       "Sampleton": {"last": "Sampleton", "first": "Carla"},
                       "Newcomer": {"last": "Newcomer", "first": "Bob"}},
            "faculty": [{"last": "Newcomer", "first": "Bob", "rank": "Lecturer"}],
            "cards": {"Testperson": {"employment": "Full-time"}, "Sampleton": {"employment": "Full-time",
                                                                                 "target_load": 2},
                      "Newcomer": {"employment": "Full-time"}},
            "courses": [{"id": "EECE 901", "sections": [], "last_year": {"Testperson": 4, "Newcomer": 1}}]}


def test_rank_required_load_is_the_target_card_wins_estimate_when_missing():
    R.forget_targets()
    with transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
        ref.add_person(s, "Sampleton", "Carla", "Professor", "full_time")
    ws = _faculty_ws()
    assert targets(ws) == ({"Testperson": 4, "Sampleton": 2, "Newcomer": 1}, ["Testperson", "Newcomer"])
    with transaction() as s:
        R.set_courses_required(s, "Professor", 3)
        R.set_courses_required(s, "Lecturer", 5)   # Newcomer: no person row, the entry's faculty list says Lecturer
    R.forget_targets()
    tg, estimated = targets(ws)
    assert tg == {"Testperson": 3, "Sampleton": 2, "Newcomer": 5} and estimated == []
    with transaction() as s:
        R.set_courses_required(s, "Professor", None)
    R.forget_targets()
    assert targets(ws)[0]["Testperson"] == 4  # back to last year's load (an estimate)


def test_rank_endpoints_and_checks():
    c = client()
    assert c.put("/api/db/ranks/Professor", json={"courses_required": 3}).json() == {"name": "Professor", "courses_required": 3}
    table = {r["name"]: r["courses_required"] for r in c.get("/api/db/ranks/table").json()}
    assert table["Professor"] == 3 and table["Lecturer"] is None
    assert c.put("/api/db/ranks/Professor", json={"courses_required": -2}).status_code == 422
    assert c.put("/api/db/ranks/Professor", json={"courses_required": "three"}).status_code == 422
    assert c.put("/api/db/ranks/Wizard", json={"courses_required": 2}).status_code == 404
    assert c.put("/api/db/ranks/Professor", json={"courses_required": None}).json()["courses_required"] is None
    assert isinstance(c.get("/api/db/ranks").json()[0], str)  # the old list keeps its shape
    log = [r for r in c.get("/api/db/log").json() if r["what"] == "rank"]
    assert log[0]["before"]["courses_required"] == 3 and log[0]["after"]["courses_required"] is None


def test_the_database_refuses_a_bad_number_directly():
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError), transaction() as s:
        s.execute(text("UPDATE rank SET courses_required = 99 WHERE name = 'Professor'"))

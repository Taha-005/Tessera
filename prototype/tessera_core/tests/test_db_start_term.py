"""Data foundation B3: starting a term from the previous one, course formats, proposed teachers, seat edit
history. Invented data only."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import create_app
from db import documents as docs
from db import history
from db import reference as ref
from db import start_term as st
from db.engine import transaction
from db.models import DeptCorePlan
from tests.db_helpers import make_xlsx

SOURCE, TARGET = "202620", "202720"   # Spring 2025-26 -> Spring 2026-27


def lecture(cid: str, n: int, extra: dict | None = None, lab: bool = False) -> dict:
    parts = [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_TR"], "teacher": "section"}]
    if lab:
        parts.append({"kind": "lab", "name": "lab", "slot_kinds": ["lab"], "teacher": "ta"})
    return {"id": cid, "components": parts, "sections": [{"id": f"{cid}-{i + 1}", "instructor": "Testperson"}
                                                         for i in range(n)], **(extra or {})}


def setup_source(c: TestClient) -> None:
    with transaction() as s:
        for t in (SOURCE, TARGET, "202520", "202220"):
            ref.ensure_term(s, t)
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
        ref.add_person(s, "Sampleton", "Carla", "Lecturer", "part_time")
        for code in ("EECE 901", "EECE 902"):
            ref.ensure_course(s, code)
        sec = history.add_section(s, "202520", "90001", "EECE 901")   # 2025: within 3 years
        history.add_teaching(s, sec, "Sampleton, Carla")
        old = history.add_section(s, "202220", "90002", "EECE 901")   # 2022: too old
        history.add_teaching(s, old, "Oldtimer, Dan")
        st.set_format(s, "EECE 902", {"components": lecture("EECE 902", 1)["components"], "sections": 2})
    assert c.put("/api/db/terms/current", json={"term_id": SOURCE}).status_code == 200
    c.put("/api/offering", json={"term_name": "Spring 2025-26", "slot_kinds": {}, "instructors": ["Testperson"],
                                 "courses": [lecture("EECE 901", 2, {"pool": ["Testperson"], "seats": {"lecture": 40},
                                                                     "plan_override": {"section": 3}}, lab=True),
                                             lecture("EECE 902", 1)]})
    c.post("/api/rules", json={"type": "course_days", "hard": True,
                               "params": {"course_id": "EECE 901", "allowed_patterns": ["TR"]}})          # permanent
    c.post("/api/rules", json={"type": "instructor_time_window", "hard": True,
                               "params": {"instructor_id": "Testperson", "latest": "12:00"}})           # this term
    c.put("/api/cards/Testperson", json={"notes": "mornings, at most 2", "fields": {"days": ["TR"], "max_load": 2}})
    store = c.app.state.store
    with store.lock:
        store.ws["rules"].append({"id": "D1", "type": "day_balance", "hard": False, "weight": 1,
                                  "params": {"max_share": 60}, "source": "department defaults",
                                  "status": "approved", "origin": "defaults"})
        store.ws["notes"] = "this term only"
        store.save()


def client() -> TestClient:
    return TestClient(create_app(None, lambda: None))


def test_start_from_builds_the_new_term():
    c = client()
    setup_source(c)
    r = c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["changed_structure"] == [{"course": "EECE 902", "reasons": ["sections: 1 in 202620, 2 in the course format record"]}]
    names = {p["name"]: p for p in rep["proposed"]["EECE 901"]}
    assert set(names) == {"Sampleton", "Testperson"}                     # not the 2022 teacher
    assert names["Sampleton"]["why"] == "lectured it in 202520" and names["Testperson"]["status"] == "pending"
    with transaction() as s:   # EECE 901 had no record: made from the source term
        assert st.get_format(s, "EECE 901")["sections"] == 2
    # the source term is untouched and still current; switch to the new one
    assert c.get("/api/workspace").json()["notes"] == "this term only"
    c.put("/api/db/terms/current", json={"term_id": TARGET})
    ws = c.get("/api/workspace").json()
    assert ws["term_name"] == "Spring 2026-27" and ws["notes"] == "" and ws["result"] is None
    c901 = next(x for x in ws["courses"] if x["id"] == "EECE 901")
    assert [p["kind"] for p in c901["components"]] == ["lecture", "lab"]
    assert all(not x.get("instructor") for x in c901["sections"]) and c901["pool"] == []
    assert c901["seats"] == {"lecture": 40} and not c901.get("plan_override")   # inputs kept, overrides not
    assert c901["last_year"] == {"Testperson": 2}
    rules = {r["source"]: r for r in ws["rules"]}
    assert rules["department defaults"]["status"] == "approved"
    assert rules["added by hand"]["type"] == "course_days" and rules["added by hand"]["status"] == "approved"
    assert not any(r["type"] == "instructor_time_window" and r.get("origin") == "form" for r in ws["rules"])
    card_rules = [r for r in ws["rules"] if r.get("card") == "Testperson"]
    assert {r["card_field"] for r in card_rules} == {"days", "max_load"} and all(r["status"] == "pending" for r in card_rules)
    card = ws["cards"]["Testperson"]
    assert card["from"] == {"days": "notes", "max_load": "notes"} and card["notes"] == "mornings, at most 2"  # the unread box is kept
    assert ws["start_report"]["from_term"] == SOURCE


def test_start_from_refuses_overwrite_and_unknown_source():
    c = client()
    setup_source(c)
    assert c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}").status_code == 200
    again = c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}")
    assert again.status_code == 422 and "replace=true" in again.json()["detail"]
    assert c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}?replace=true").status_code == 200
    assert c.post(f"/api/db/terms/{TARGET}/start-from/202520").status_code == 404   # no workspace there
    assert c.post(f"/api/db/terms/{SOURCE}/start-from/{SOURCE}?replace=true").status_code == 422


def test_the_terms_own_core_plan_wins_and_is_checked():
    c = client()
    setup_source(c)
    with transaction() as s:
        doc, _ = docs.upload("plan.xlsx", make_xlsx([["Projection"]], sheet="Projection"), "planning_workbook", TARGET)
        s.add(DeptCorePlan(term_id=TARGET, season="spring", cohort="E2", program="CCE", course_code="EECE 901",
                           document_id=doc.id))
    r = c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}").json()
    assert any("department's core plan for this term" in n for n in r["notes"])
    c.put("/api/db/terms/current", json={"term_id": TARGET})
    ws = c.get("/api/workspace").json()
    assert ws["planning"]["core_plan"] == {"CCE E2": ["EECE 901"]} and ws["planning"]["projections"] == {}
    check = ws["start_report"]["core_plan_check"]
    assert check and check[0]["cohort"] == "E1"   # one row per cohort and program (the catalogue is empty here)


def test_proposed_teachers_wait_for_a_person():
    c = client()
    setup_source(c)
    c.post(f"/api/db/terms/{TARGET}/start-from/{SOURCE}")
    c.put("/api/db/terms/current", json={"term_id": TARGET})
    ws = c.post("/api/db/workspace/proposed-teachers", json={"course_id": "EECE 901", "name": "Sampleton",
                                                              "approve": True}).json()
    c901 = next(x for x in ws["courses"] if x["id"] == "EECE 901")
    assert c901["pool"] == ["Sampleton"] and "Sampleton" in ws["instructors"]
    ws = c.post("/api/db/workspace/proposed-teachers", json={"course_id": "EECE 901", "name": "Testperson",
                                                              "approve": False}).json()
    st_ = {p["name"]: p["status"] for p in ws["start_report"]["proposed"]["EECE 901"]}
    assert st_ == {"Sampleton": "approved", "Testperson": "rejected"}
    assert c.post("/api/db/workspace/proposed-teachers", json={"course_id": "EECE 901", "name": "Nobody"}).status_code == 404


def test_course_format_endpoints():
    c = client()
    c.put("/api/offering", json={"term_name": "x", "slot_kinds": {}, "courses": [lecture("EECE 901", 3)]})
    r = c.put("/api/db/course-formats/EECE 901")
    assert r.status_code == 200 and r.json()["format"]["sections"] == 3
    assert c.put("/api/db/course-formats/EECE 999").status_code == 404
    assert c.put("/api/db/course-formats/EECE 999", json={"format": {"components": []}}).status_code == 422
    assert [f["course_code"] for f in c.get("/api/db/course-formats").json()] == ["EECE 901"]


def test_seat_edits_are_kept_with_who_when_before_after():
    c = client()
    base = {"term_name": "x", "slot_kinds": {}}
    c.put("/api/offering", json={**base, "courses": [lecture("EECE 901", 1, {"seats": {"lecture": 40}})]})
    ws = c.put("/api/offering", json={**base, "courses": [lecture("EECE 901", 1, {"seats": {"lecture": 45},
                                                                               "plan_override": {"section": 2}})]},
               headers={"X-Tessera-Client": "tab-7"}).json()
    edits = [h for h in ws["history"] if h.get("field")]
    assert {(e["field"], e["part"], e["before"], e["after"], e["who"]) for e in edits} == {
        ("seats", "lecture", 40, 45, "tab-7"), ("plan_override", "section", None, 2, "tab-7")}
    assert any(e["change"] == "EECE 901 seats lecture: 40 → 45" for e in edits)
    # a whole new offering (an import) is not an "edit" of seats
    ws = c.put("/api/offering", json={**base, "courses": [lecture("EECE 902", 1, {"seats": {"lecture": 30}})]}).json()
    assert not any(h.get("course") == "EECE 902" for h in ws["history"])

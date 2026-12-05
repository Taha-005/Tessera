"""Data foundation B5: every solve is saved as a draft schedule version; the workspace points to it, the API
still answers the full result. Invented data only."""

from __future__ import annotations

from sqlalchemy import select

from db import schedules
from db import workspace as dbw
from db.engine import transaction
from db.models import ChangeLog, ScheduleVersion
from db.store import POINTER, pointers
from tests.db_helpers import _template, add_term, client, db  # noqa: F401  (fixtures)
from tests.test_db_schedules import workspace
from tests.test_dept_rules import add_prof_pref


def start(client) -> str:
    tid = add_term()
    assert client.put("/api/db/terms/current", json={"term_id": tid}).status_code == 200
    ws = workspace(solved=False)
    store = client.app.state.store
    with store.lock:
        store.ws.update(ws)
        store.ws["settings"]["time_limit"] = 5
        add_prof_pref(store.ws)
        store.save()
    return tid


def stored(tid: str) -> dict:
    with transaction() as s:
        return dbw.get_entry(s, tid).data


def versions(client, tid: str) -> list[dict]:
    return client.get(f"/api/db/terms/{tid}/versions").json()


def test_compare_saves_a_and_b_as_drafts_and_the_api_answers_full_results(client):
    tid = start(client)
    ws = client.post("/api/solve/compare").json()
    assert ws["compare"]["a"]["timetable"] and ws["compare"]["b"]["timetable"]   # full objects, as before
    data = stored(tid)
    assert data["compare"]["a"] == {POINTER: data["compare"]["a"][POINTER]}         # the row holds pointers
    listed = versions(client, tid)
    assert [(v["mode"], v["status"], v["has_result"], v["note"]) for v in listed] == [
        ("A", "draft", True, "A (students first), saved automatically"),
        ("B", "draft", True, "B (professors first), saved automatically")]
    assert listed[0]["slots"] == ["compare.a"] and not listed[0]["in_use"]
    with transaction() as s:   # the time limit of the run is kept
        assert s.get(ScheduleVersion, listed[0]["id"]).time_limit == 5
    # Use B: the same draft (no new version), now in use
    ws = client.post("/api/solve/compare/use", json={"which": "b"}).json()
    live = client.app.state.store.ws
    assert live["result"] == live["compare"]["b"] and ws["result"]["timetable"]
    listed = versions(client, tid)
    assert len(listed) == 2 and listed[1]["in_use"] and listed[1]["slots"] == ["compare.b", "result"]
    # a fresh load (another process, a restart) answers the same objects
    client.app.state.store.reload()
    again = client.get("/api/workspace").json()
    assert again["result"] == ws["result"] and again["compare"]["a"] == ws["compare"]["a"]


def test_use_and_approve_a_saved_draft(client):
    tid = start(client)
    client.post("/api/solve/compare")
    a, b = versions(client, tid)
    ws = client.post(f"/api/db/versions/{a['id']}/use").json()
    live = client.app.state.store.ws
    assert live["result"] == live["compare"]["a"] and ws["compare"]["used"] == "a" and ws["compare"]["shown"] is None
    assert [v["in_use"] for v in versions(client, tid)] == [True, False]
    assert client.delete(f"/api/db/versions/{a['id']}").status_code == 422          # shown: not deleted
    assert client.post(f"/api/db/versions/{a['id']}/approve").json()["status"] == "approved"
    client.app.state.store.reload()
    assert client.get("/api/workspace").json()["result"]["timetable"]               # approved: still resolves
    # export reuses the draft on screen instead of saving another
    r = client.post(f"/api/db/terms/{tid}/export")
    assert r.status_code == 200 and int(r.headers["x-version-id"]) == a["id"]
    assert len(versions(client, tid)) == 2
    # a version saved by hand (no stored answer) cannot be used; unknown / other term: 404
    hand = client.post(f"/api/db/terms/{tid}/versions", json={"note": "by hand"}).json()
    assert client.post(f"/api/db/versions/{hand['id']}/use").status_code == 422
    assert client.post("/api/db/versions/9999/use").status_code == 404


def test_only_the_last_ten_automatic_drafts_are_kept(client):
    tid = start(client)
    client.post("/api/solve/compare")
    first = versions(client, tid)[0]["id"]
    client.post(f"/api/db/versions/{first}/use")                    # in use: never pruned
    client.post(f"/api/db/versions/{first}/approve")                # approved: never pruned
    hand = client.post(f"/api/db/terms/{tid}/versions", json={"note": "by hand"}).json()["id"]
    store = client.app.state.store
    base = store.ws["compare"]["b"]
    store.ws["compare"] = None                                       # B is no longer shown anywhere
    for i in range(12):   # twelve more solves (as the assistant's draft)
        with store.lock:
            store.ws["draft_result"] = {**base, "solved_at": f"2026-01-01T00:00:{i:02d}"}
            store.save()
    with transaction() as s:
        auto = list(s.scalars(select(ScheduleVersion).where(ScheduleVersion.term_id == tid,
                                                            ScheduleVersion.result.is_not(None),
                                                            ScheduleVersion.status == "draft")))
        assert len(auto) == schedules.KEEP_DRAFTS
        assert s.get(ScheduleVersion, first).status == "approved" and s.get(ScheduleVersion, hand) is not None
        deleted = list(s.scalars(select(ChangeLog).where(ChangeLog.what == "schedule_version",
                                                         ChangeLog.action == "delete")))
        assert len(deleted) == 3   # B of the compare and the first two assistant drafts
    ptr = pointers(stored(tid))
    assert ptr["draft_result"] in {v.id for v in auto} and ptr["result"] == first


def test_a_failed_solve_stays_in_the_entry(client):
    tid = start(client)
    store = client.app.state.store
    with store.lock:
        store.ws["result"] = {"status": "NO_SOLUTION", "conflict": [], "timetable": []}
        store.save()
    assert stored(tid)["result"]["status"] == "NO_SOLUTION" and versions(client, tid) == []


def test_a_pointer_to_a_missing_or_foreign_version_reads_as_nothing(client):
    tid = start(client)
    client.post("/api/solve/compare")
    vid = versions(client, tid)[0]["id"]
    other = add_term("spring", "2026-27")
    from db.store import DbStore
    store = DbStore()
    store.put_entry(other, {"term_name": "x", "courses": [], "rules": [], "result": {POINTER: vid}, "draft_result": {POINTER: 12345}}, replace=False)
    entry, _ = store.entry_for(other)
    assert entry["result"] is None and entry["draft_result"] is None

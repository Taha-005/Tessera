"""The user's route through the task, end to end at the real API (invented data, a fake AI).

The scheduler enters the term, pastes a professor's note, reviews what the AI proposes, approves it, solves,
checks, approves the timetable and exports it. Each step's result is checked before the next one. This test runs
on every pull request, so a change that breaks any step of the route fails CI (docs/testing.md).
"""

from __future__ import annotations

import io

from openpyxl import load_workbook

from tests.test_agent import c
from tests.test_api import setup
from tests.test_failures import client, script  # noqa: F401  (fixtures: the app with a scripted fake AI)


def p_days(result: dict) -> set[str]:
    return {row["days"] for row in result["timetable"] if row["instructor"] == "p"}


def test_the_users_route_from_notes_to_an_approved_exported_timetable(client, script):
    # 1. the term: what the department offers, with its professors
    setup(client)
    term_id = next(t["id"] for t in client.get("/api/db/terms").json() if t.get("current"))
    first = client.post("/api/solve", json={}).json()["result"]
    assert first["check"]["passed"] and p_days(first) != {"TR"}        # without the note, p is not kept to TR

    # 2. a professor's note, read by the AI: the proposal arrives pending, and solving ignores it
    client.put("/api/notes", json={"notes": "p can only come Tuesdays and Thursdays"})
    script.append({"constraints": [c("instructor_days", instructor_id="p", allowed_patterns=["TR"])]})
    ws = client.post("/api/notes/read").json()
    proposal = [r for r in ws["rules"] if r["origin"] != "form"]
    assert [(r["type"], r["status"]) for r in proposal] == [("instructor_days", "pending")]
    assert proposal[0]["id"] not in client.post("/api/solve", json={}).json()["result"]["rules_used"]

    # 3. the scheduler approves it
    assert client.patch(f"/api/rules/{proposal[0]['id']}/status", json={"status": "approved"}).status_code == 200

    # 4. solve: the approved rule is used, the independent checker passes, and the note changed the timetable
    result = client.post("/api/solve", json={}).json()["result"]
    assert result["status"].startswith("SOLVED") and result["check"]["passed"]
    assert proposal[0]["id"] in result["rules_used"]
    assert p_days(result) == {"TR"}

    # 5. the timetable is saved as a draft that passed the check, and the scheduler approves it
    draft = max(client.get(f"/api/db/terms/{term_id}/versions").json(), key=lambda v: v["number"])  # this solve's
    assert draft["status"] == "draft" and draft["check_passed"] is True and draft["in_use"]
    assert client.post(f"/api/db/versions/{draft['id']}/approve").status_code == 200
    approved = next(v for v in client.get(f"/api/db/terms/{term_id}/versions").json() if v["id"] == draft["id"])
    assert approved["status"] == "approved" and approved["is_term_approved"]

    # 6. export: an Excel file of that approved version, in the department's layout
    r = client.post(f"/api/db/terms/{term_id}/export", json={"version_id": draft["id"]})
    assert r.status_code == 200 and r.headers["X-Version-Id"] == str(draft["id"])
    sheet = load_workbook(io.BytesIO(r.content), read_only=True)["Offerings"]
    rows = [row for row in sheet.iter_rows(values_only=True) if isinstance(row[0], int)]
    header = next(row for row in sheet.iter_rows(values_only=True) if row and "Instructor" in row)
    who, days = header.index("Instructor"), header.index(None, header.index("Restriction on DCU"))  # the days column
    assert len(rows) == len(result["timetable"])                       # one exported row per meeting
    assert {row[days] for row in rows if row[who] == "p"} == {"T,R"}     # the approved note, in the export

"""Data foundation B1: the workspace in the database (current term, versions and stale saves, export /
import, the one-time import script). Invented data only."""

from __future__ import annotations

import copy
import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.workspace import empty
from db import changes
from db import reference as ref
from db import workspace as dbw
from db.engine import transaction
from db.errors import Refused
from db.store import DbStore
from db.workspace import Stale


def app_client(**kw) -> TestClient:
    return TestClient(create_app(None, lambda: None, **kw))


def headers(r, client="tab-1") -> dict:
    return {"X-Workspace-Version": r.headers["X-Workspace-Version"], "X-Workspace-Term": r.headers["X-Workspace-Term"],
            "X-Tessera-Client": client}


def old_workspace() -> dict:
    """A workspace file as the app wrote it before the database: offering, notes, cards with dated notes and
    answers, rules of every origin, questions with answers, a solved result and a comparison."""
    ws = empty()
    ws.update(term_name="Spring 2026-27 (imported)", instructors=["Testperson", "Sampleton C.", "Nobody Known"],
              notes="Testperson prefers mornings.\nEECE 901 and EECE 902 must not clash.")
    ws["courses"] = [
        {"id": "EECE 901", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_MWF"],
                                           "teacher": "section"}],
         "sections": [{"id": "EECE 901-1", "instructor": "Testperson"}], "pool": ["Testperson", "Sampleton C."]},
        {"id": "EECE 902", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_TR"],
                                           "teacher": "section"}],
         "sections": [{"id": "EECE 902-1", "instructor": "Sampleton C."}]},
    ]
    ws["people"] = {"Testperson": {"last": "Testperson", "first": "Alice"},
                    "Sampleton C.": {"last": "Sampleton", "first": "Carla"}}
    ws["rules"] = [
        {"id": "H1", "type": "no_overlap", "hard": True, "params": {"course_ids": ["EECE 901", "EECE 902"]},
         "source": "added by hand", "status": "approved", "origin": "form"},
        {"id": "N1", "type": "instructor_time_window", "hard": False, "weight": 3,
         "params": {"instructor_id": "Testperson", "latest": "12:00"}, "source": "Testperson prefers mornings.",
         "status": "pending", "origin": "agent"},
    ]
    ws["questions"] = [{"id": "Q1", "note": "Sampleton C. is away", "question": "Which days?", "answer": "Fridays",
                        "status": "answered"}]
    ws["cards"] = {
        "Testperson": {"notes": "new text not read yet", "status": "done", "error": None,
                       "fields": {"days": ["MWF"], "max_load": 2}, "from": {"days": "hand", "max_load": "notes"},
                       "history": [{"text": "mornings only", "at": "2026-11-01T10:00:00+00:00"}],
                       "answers": [{"question": "Which mornings?", "answer": "all"}]},
        "Nobody Known": {"notes": "", "status": "idle", "error": None, "fields": {}, "from": {},
                         "history": [{"text": "visiting", "at": None}]},
    }
    timetable = [{"meeting": "EECE 901-1", "course": "EECE 901", "section": "EECE 901-1", "component": "lecture",
                  "instructor": "Testperson", "days": "MWF", "start": 480, "end": 530, "time": "08:00-08:50"}]
    ws["result"] = {"status": "SOLVED", "timetable": timetable, "rules_used": ["H1"], "solved_at": "2026-11-02T09:00:00+00:00",
                    "check": {"passed": True, "problems": []}, "solve_mode": "students"}
    ws["compare"] = {"at": "2026-11-02T09:00:00+00:00", "time_limit": 30, "seed": 1, "shown": "a", "used": None,
                     "a": copy.deepcopy(ws["result"]), "b": {**copy.deepcopy(ws["result"]), "solve_mode": "professors_first"},
                     "summary": {"a": {"status": "SOLVED"}, "b": {"status": "SOLVED"}}}
    ws["assistant"] = {"messages": [{"id": "m1", "role": "user", "text": "hello", "at": "2026-11-02T09:00:00+00:00"}],
                       "log": [{"at": "2026-11-02T09:01:00+00:00", "change": "added H1", "tool": None}]}
    ws["history"] = [{"at": "2026-11-02T09:02:00+00:00", "change": "moved a section"}]
    return ws


KEPT = ("notes", "cards", "questions", "rules", "result", "compare", "courses", "instructors", "people",
        "assistant", "history", "term_name")
# Fields the data foundation ADDS to old entries (nothing else may differ): a rule's scope (B2), a card's
# person_id (B4).
ADDED = {"rules": ("scope",), "cards": ("person_id",)}


def without_added(key: str, value):
    drop = ADDED.get(key)
    if not drop:
        return value
    if isinstance(value, list):
        return [{k: v for k, v in x.items() if k not in drop} for x in value]
    return {n: {k: v for k, v in x.items() if k not in drop} for n, x in value.items()}


# ------------------------------------------------------------------ store basics


def test_term_for_day():
    assert dbw.term_for_day(date(2026, 12, 4)) == "202710"   # Fall 2026-27
    assert dbw.term_for_day(date(2027, 2, 1)) == "202720"    # Spring 2026-27
    assert dbw.term_for_day(date(2027, 7, 1)) == "202730"    # Summer 2026-27


def test_first_start_picks_todays_term_and_saves_with_versions():
    store = DbStore()
    term, version = store.current()
    assert term == dbw.term_for_day(date.today()) and version == 0
    store.ws["notes"] = "EECE 901 note"
    store.save()
    store.ws["notes"] = "EECE 901 note, longer"
    store.save()
    assert store.version == 2
    with transaction() as s:
        row = dbw.get_entry(s, term)
        assert row.version == 2 and row.data["notes"] == "EECE 901 note, longer"
        log = [r for r in changes.recent(s, term_id=term) if r["what"] == "workspace"]
        assert [r["action"] for r in log] == ["update", "create"]
        assert log[0]["after"] == {"version": 2, "changed": ["notes"]}
    again = DbStore()  # "restart the app": the entry comes back from the database
    assert again.ws["notes"] == "EECE 901 note, longer" and again.version == 2


def test_another_process_saving_meanwhile_is_refused_and_reloaded():
    a, b = DbStore(), DbStore()
    b.current()  # b loads version 0
    a.ws["notes"] = "from a"
    a.save()
    b.ws["notes"] = "from b"   # b still holds version 0
    with pytest.raises(Stale):
        b.save()
    assert b.ws["notes"] == "from a" and b.version == 1  # b's change dropped, a's copy loaded


# ------------------------------------------------------------------ stale saves over HTTP


def test_twenty_rapid_saves_from_one_tab_never_conflict():
    c = app_client()
    r = c.get("/api/workspace")
    for i in range(20):
        r = c.put("/api/notes", json={"notes": f"draft {i}"}, headers=headers(r))
        assert r.status_code == 200, r.text
    assert r.json()["notes"] == "draft 19" and r.json()["version"] == 20
    assert c.get("/api/workspace").json()["notes"] == "draft 19"


def test_a_tab_whose_saves_overtake_each_other_still_never_conflicts():
    """Even sent with the version seen BEFORE its own earlier saves (answers not read yet), a tab's saves pass."""
    c = app_client()
    first = headers(c.get("/api/workspace"))
    for i in range(20):
        assert c.put("/api/notes", json={"notes": f"draft {i}"}, headers=first).status_code == 200
    assert c.get("/api/workspace").json()["notes"] == "draft 19"


def test_second_tab_with_an_old_version_gets_409_and_nothing_changes():
    c = app_client()
    r = c.get("/api/workspace")
    tab2 = headers(r, client="tab-2")
    r1 = c.put("/api/notes", json={"notes": "tab 1 wrote this"}, headers=headers(r, client="tab-1"))
    assert r1.status_code == 200
    r2 = c.put("/api/notes", json={"notes": "tab 2 overwrites"}, headers=tab2)
    assert r2.status_code == 409 and "someone else changed this term" in r2.json()["detail"]
    assert c.get("/api/workspace").json()["notes"] == "tab 1 wrote this"
    # after a reload (new version), tab 2 can save
    r3 = c.put("/api/notes", json={"notes": "tab 2 after reload"}, headers=headers(r1, client="tab-2"))
    assert r3.status_code == 200 and r3.json()["notes"] == "tab 2 after reload"


def test_without_the_header_writes_behave_as_before():
    c = app_client()
    c.put("/api/notes", json={"notes": "one"})
    r = c.put("/api/notes", json={"notes": "two"})
    assert r.status_code == 200 and r.json()["notes"] == "two"
    assert r.headers["X-Workspace-Version"] == "2"


def test_a_page_showing_another_term_cannot_write_into_the_current_one():
    c = app_client()
    r = c.get("/api/workspace")
    old = headers(r)
    with transaction() as s:
        ref.ensure_term(s, "202810")
    assert c.put("/api/db/terms/current", json={"term_id": "202810"}).status_code == 200
    bad = c.put("/api/notes", json={"notes": "meant for the other term"}, headers=old)
    assert bad.status_code == 409 and "term changed" in bad.json()["detail"]


def test_background_saves_by_the_server_do_not_count_against_a_tab():
    c = app_client()
    r = c.get("/api/workspace")
    store = c.app.state.store
    store.ws["notes"] = "written by a background job"
    store.save()   # outside any request: a server save
    r2 = c.put("/api/notes", json={"notes": "typed in the tab"}, headers=headers(r))
    assert r2.status_code == 200


# ------------------------------------------------------------------ terms


def test_current_term_switch_keeps_each_terms_entry_apart():
    c = app_client()
    first = c.get("/api/db/settings").json()["current_term"]["id"]
    c.put("/api/notes", json={"notes": "notes of the first term"})
    c.post("/api/db/terms", json={"season": "fall", "academic_year": "2027-28"})
    r = c.put("/api/db/terms/current", json={"term_id": "202810"})
    assert r.status_code == 200 and r.json() == {"id": "202810", "version": 0}
    ws = c.get("/api/workspace")
    assert ws.json()["notes"] == "" and ws.headers["X-Workspace-Term"] == "202810"  # starts empty (B3 copies)
    c.put("/api/notes", json={"notes": "notes of the second term"})
    terms = {t["id"]: t for t in c.get("/api/db/terms").json()}
    assert terms["202810"]["current"] and not terms[first]["current"] and terms[first]["has_workspace"]
    c.put("/api/db/terms/current", json={"term_id": first})
    assert c.get("/api/workspace").json()["notes"] == "notes of the first term"
    assert c.put("/api/db/terms/current", json={"term_id": "209910"}).status_code == 404


def test_new_term_is_created_once_and_bad_input_is_refused():
    c = app_client()
    r = c.post("/api/db/terms", json={"season": "spring", "academic_year": "2027-28"})
    assert r.status_code == 200 and r.json()["id"] == "202820"
    again = c.post("/api/db/terms", json={"season": "spring", "academic_year": "2027-28"})
    assert again.status_code == 422 and "already exists" in again.json()["detail"]
    assert c.post("/api/db/terms", json={"season": "winter", "academic_year": "2027-28"}).status_code == 422
    assert c.post("/api/db/terms", json={"season": "fall", "academic_year": "27-28"}).status_code == 422
    assert [t["id"] for t in c.get("/api/db/terms").json()].count("202820") == 1


def test_term_cannot_switch_while_solving():
    c = app_client()
    c.app.state.store.current()
    c.app.state.store.progress = {"runs": {}}
    c.post("/api/db/terms", json={"season": "fall", "academic_year": "2027-28"})
    r = c.put("/api/db/terms/current", json={"term_id": "202810"})
    assert r.status_code == 422 and "solve is running" in r.json()["detail"]


# ------------------------------------------------------------------ export / import a term


def test_export_and_import_file_round_trip():
    c = app_client()
    term = c.get("/api/db/settings").json()["current_term"]["id"]
    c.put("/api/notes", json={"notes": "EECE 901 must be in the morning"})
    exp = c.get(f"/api/db/terms/{term}/export-file")
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"]
    data = exp.json()
    assert data["notes"] == "EECE 901 must be in the morning"
    c.post("/api/db/terms", json={"season": "fall", "academic_year": "2027-28"})
    up = c.post("/api/db/terms/202810/import-file", files={"file": ("w.json", io.BytesIO(exp.content))})
    assert up.status_code == 200 and up.json()["version"] == 1
    again = c.post("/api/db/terms/202810/import-file", files={"file": ("w.json", io.BytesIO(exp.content))})
    assert again.status_code == 422 and "replace=true" in again.json()["detail"]
    ok = c.post("/api/db/terms/202810/import-file?replace=true", files={"file": ("w.json", io.BytesIO(exp.content))})
    assert ok.status_code == 200 and ok.json()["version"] == 2
    assert c.get("/api/db/terms/202810/export-file").json()["notes"] == data["notes"]
    bad = c.post("/api/db/terms/202810/import-file?replace=true", files={"file": ("w.json", io.BytesIO(b"[1, 2]"))})
    assert bad.status_code == 422
    assert c.get("/api/db/terms/209910/export-file").status_code == 404


def test_importing_into_the_current_term_reloads_it():
    c = app_client()
    term = c.get("/api/db/settings").json()["current_term"]["id"]
    c.put("/api/notes", json={"notes": "before"})
    body = json.dumps({**empty(), "notes": "from the file"}).encode()
    r = c.post(f"/api/db/terms/{term}/import-file?replace=true", files={"file": ("w.json", io.BytesIO(body))})
    assert r.status_code == 200
    assert c.get("/api/workspace").json()["notes"] == "from the file"


def test_cloud_mode_needs_confirmation_and_shows_in_settings(monkeypatch):
    monkeypatch.setenv("TESSERA_MODE", "cloud")
    c = app_client()
    assert c.get("/api/db/settings").json()["mode"] == "cloud"
    c.post("/api/db/terms", json={"season": "fall", "academic_year": "2027-28"})
    body = json.dumps(empty()).encode()
    r = c.post("/api/db/terms/202810/import-file", files={"file": ("w.json", io.BytesIO(body))})
    assert r.status_code == 422 and "fake data only" in r.json()["detail"]
    r = c.post("/api/db/terms/202810/import-file?confirm_no_real_data=true", files={"file": ("w.json", io.BytesIO(body))})
    assert r.status_code == 200


def test_unknown_mode_stops_the_app(monkeypatch):
    monkeypatch.setenv("TESSERA_MODE", "public")
    with pytest.raises(ValueError):
        create_app(None, lambda: None)


# ------------------------------------------------------------------ the one-time import script (migration safety)


def test_import_script_keeps_everything_and_never_touches_the_source(tmp_path, capsys):
    from scripts.import_workspace import main
    with transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
        ref.add_person(s, "Sampleton", "Carla", "Lecturer", "part_time")
    src = tmp_path / "workspace_old.json"
    src.write_text(json.dumps(old_workspace(), indent=1), encoding="utf-8")
    before, mtime = src.read_bytes(), src.stat().st_mtime_ns
    assert main(["--term", "202720", str(src)]) == 0
    out = capsys.readouterr().out
    assert "1 instructors match no person" in out and "Nobody Known" in out
    assert src.read_bytes() == before and src.stat().st_mtime_ns == mtime
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("workspace")) == ["workspace_old.json"]
    # export it again: every card, note, Q&A answer, rule and result is still there, unchanged
    store = DbStore()
    exported, version = store.entry_for("202720")
    assert version == 1
    old = old_workspace()
    for k in KEPT:
        assert without_added(k, exported[k]) == old[k], k
    assert {r["id"]: r["scope"] for r in exported["rules"]} == {"H1": "this_term", "N1": "this_term"}
    with transaction() as s:
        alice = ref.find_person(s, "Testperson", "Alice").id
    assert {n: c["person_id"] for n, c in exported["cards"].items()} == {"Testperson": alice, "Nobody Known": None}
    # importing again without --replace is refused (nothing overwritten)
    assert main(["--term", "202720", str(src)]) == 1
    assert main(["--term", "202720", "--replace", str(src)]) == 0


def test_import_script_refuses_a_file_that_is_not_a_workspace(tmp_path):
    from scripts.import_workspace import main
    src = tmp_path / "x.json"
    src.write_text('{"hello": 1}', encoding="utf-8")
    assert main(["--term", "202720", str(src)]) == 1
    with pytest.raises(Refused):
        dbw.check_file({"courses": []})

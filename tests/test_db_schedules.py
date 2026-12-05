"""Stage 8: saved schedules (versions, approval freeze, department version, compare, export). Invented data."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from api.workspace import core_rule, empty, term_raw
from core.solve import solve
from db import documents, imports, schedules
from db import reference as ref
from db.engine import transaction
from db.errors import Refused
from db.models import ScheduleVersion, Term
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)
from tests.test_db_schedule import FALL


def workspace(solved: bool = True) -> dict:
    ws = empty()
    ws.update(term_name="Fall 2026-27", instructors=["Testperson A.", "Sampleton"],
              people={"Testperson A.": {"last": "Testperson", "first": "Alice"},
                      "Sampleton": {"last": "Sampleton", "first": "Carla"}})
    ws["courses"] = [
        {"id": "EECE 901", "title": "Invented Circuits", "component": "lecture",
         "slot_kinds": ["lecture_MWF", "lecture_TR"],
         "sections": [{"id": "EECE 901-1", "instructor": "Testperson A."}, {"id": "EECE 901-2", "instructor": "Sampleton"}]},
        {"id": "EECE 902", "title": "Invented Signals", "component": "lecture", "slot_kinds": ["lecture_TR"],
         "sections": [{"id": "EECE 902-1", "instructor": "Sampleton"}]}]
    ws["rules"] = [{"id": "C1", "type": "instructor_days", "hard": True, "params": {"instructor_id": "Sampleton",
                                                                                   "allowed_patterns": ["TR"]},
                    "source": "invented note", "status": "approved", "origin": "form"},
                   {"id": "C2", "type": "instructor_days", "hard": True, "params": {"instructor_id": "Testperson A.",
                                                                                   "allowed_patterns": ["MWF"]},
                    "source": "never approved", "status": "pending", "origin": "form"}]
    ws["planning"] = {"core_plan": {"CCE E1": ["901", "902"]}}
    if solved:
        rules = [core_rule(r) for r in ws["rules"] if r["status"] == "approved"]
        res = solve(term_raw(ws), rules, time_limit=10, mode="students")   # A: the shape core/solve.py returns
        assert res["status"] in ("SOLVED", "SOLVED_TIME_LIMIT"), res
        res.pop("_start", None)                                              # as api/routes does
        res.update(rules_used=[r["id"] for r in rules])
        ws["result"] = res
    return ws


def people():
    with transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
        ref.add_person(s, "Sampleton", "Carla", "Lecturer", "full_time")


def test_save_from_solver_result(db):
    add_term()
    people()
    ws = workspace()
    with transaction() as s:
        v = schedules.save_from_result(s, "202710", ws, note="first try")
        assert (v.number, v.origin, v.mode, v.status, v.seed) == (1, "tessera", "A", "draft", 1)
        assert v.check == ws["result"]["check"] and v.inputs["rules"][0]["id"] == "C1"
        assert [r["id"] for r in v.inputs["rules"]] == ["C1"]           # only what was solved
        rows = schedules.version_rows(s, v.id)
    assert len(rows) == 3 and all(r["crn"] is None and r["room"] is None for r in rows)
    r902 = next(r for r in rows if r["base_course"] == "EECE 902")
    assert r902["days"] == "TR" and r902["instructor_name"] == "Sampleton, Carla" and r902["instructor"] is not None
    assert r902["course"] == "EECE 902" and r902["part"] == "lecture" and r902["section"] == "1"


def test_mode_and_the_result_on_screen(db):
    """The version saved is the result the app shows (A/B switch), with A/B named as the Solve tab does."""
    add_term()
    ws = workspace()
    rules = [core_rule(r) for r in ws["rules"] if r["status"] == "approved"]
    b = solve(term_raw(ws), rules, time_limit=10, mode="students")
    b.pop("_start", None)
    b.update(rules_used=["C1"], solve_mode="professors_first", mode="preferences_first")  # as routes._solve_b
    one = solve(term_raw(ws), rules, time_limit=10)                                       # default: students_profs
    assert one["solve_mode"] == "students_profs"
    ws["compare"] = {"time_limit": 45, "seed": 1, "a": ws["result"], "b": b, "shown": "b", "used": None}
    with transaction() as s:
        vb = schedules.save_from_result(s, "202710", ws)
        assert (vb.mode, vb.time_limit, vb.inputs["solve_mode"]) == ("B", 45, "professors_first")
        ws["compare"]["shown"] = "a"
        assert schedules.save_from_result(s, "202710", ws).mode == "A"
        ws["compare"]["shown"] = None                                          # "before": the timetable in use
        ws["result"] = {**one, "rules_used": ["C1"]}
        v = schedules.save_from_result(s, "202710", ws)
        assert (v.mode, v.time_limit) == (None, ws["settings"]["time_limit"])
        assert v.check["passed"] is True and len(schedules.version_rows(s, v.id)) == 3


def test_nothing_solved_refused(db):
    add_term()
    with pytest.raises(Refused, match="solve first"), transaction() as s:
        schedules.save_from_result(s, "202710", workspace(solved=False))


def test_approve_freezes_and_keeps_old_approved(db):
    add_term()
    ws = workspace()
    with transaction() as s:
        v1 = schedules.save_from_result(s, "202710", ws).id
        v2 = schedules.save_from_result(s, "202710", ws).id
    with transaction() as s:
        schedules.approve(s, v1)
        t = s.get(Term, "202710")
        assert (t.approved_version_id, t.status) == (v1, "approved")
    for sql in [f"UPDATE schedule_version SET note = 'x' WHERE id = {v1}",
                f"DELETE FROM schedule_version WHERE id = {v1}",
                f"UPDATE schedule_row SET room = 'x' WHERE version_id = {v1}",
                f"DELETE FROM schedule_row WHERE version_id = {v1}",
                f"INSERT INTO schedule_row (version_id, course, base_course, part) VALUES ({v1}, 'EECE 1', 'EECE 1', 'lab')",
                f"UPDATE schedule_row SET version_id = {v1} WHERE version_id = {v2}",
                "INSERT INTO schedule_version (term_id, number, origin, status, created_at, approved_at) "
                "VALUES ('202710', 9, 'tessera', 'approved', 'x', 'x')",
                f"UPDATE term SET approved_version_id = {v2} WHERE id = '202710'"]:     # v2 is a draft
        with pytest.raises(IntegrityError), transaction() as s:
            s.execute(text(sql))
    with pytest.raises(Refused), transaction() as s:
        schedules.delete_draft(s, v1)
    with pytest.raises(Refused), transaction() as s:
        schedules.approve(s, v1)
    with transaction() as s:
        schedules.approve(s, v2)
    with transaction() as s:
        assert s.get(Term, "202710").approved_version_id == v2
        assert [x["status"] for x in schedules.list_versions(s, "202710")] == ["approved", "approved"]
        assert len(schedules.version_rows(s, v1)) == 3


def test_delete_draft(db):
    add_term()
    with transaction() as s:
        v = schedules.save_from_result(s, "202710", workspace()).id
    with transaction() as s:
        schedules.delete_draft(s, v)
    with transaction() as s:
        assert s.get(ScheduleVersion, v) is None
        assert s.execute(text("select count(*) from schedule_row")).scalar() == 0
        assert schedules.save_from_result(s, "202710", workspace()).number == 1


def test_department_version_from_history(db):
    add_term()
    imports.save(documents.upload("s.xlsx", make_xlsx(FALL), "dept_schedule", "202710")[0].id)
    with transaction() as s:
        v = schedules.build_department_version(s, "202710")
        rows = schedules.version_rows(s, v.id)
    assert v.origin == "department"
    by = {(r["crn"], r["course"]): r for r in rows}
    assert by[("90101", "EECE 910")]["days"] == "MWF" and by[("90101", "EECE 910")]["instructor_name"] == "Testperson, Alice"
    assert by[("90101", "EECE 910r")]["part"] == "recitation" and by[("90101", "EECE 910r")]["instructor_name"] is None
    assert by[("90110", "EECE 920 lab")]["part"] == "lab" and by[("90110", "EECE 920 lab")]["room"] == "Lab 1"
    assert by[("90120", "EECE 920L")]["instructor_name"] == "Testperson, Bob"
    add_term("fall", "2030-31")
    with pytest.raises(Refused, match="no history"), transaction() as s:
        schedules.build_department_version(s, "203110")


def row(course, sec, days, start, end, who=None, part="lecture", shown=None):
    return {"course": shown or course, "base_course": course, "part": part, "section": sec, "days": days,
            "start": start, "end": end, "instructor_name": who}


def test_compare(db):
    add_term()
    a = [row("EECE 901", "1", "MWF", "08:00", "08:50", "Testperson, Alice"),
         row("EECE 901", "2", "TR", "08:00", "09:15", "Sampleton, Carla"),
         row("EECE 902", "1", "MWF", "08:00", "08:50", "Sampleton, Carla"),
         row("EECE 903", "1", "TR", "17:00", "18:15", "Testperson, Alice"),
         row("EECE 901L", "1", "M", "14:00", "16:45", "Testperson, Bob", part="lab")]
    b = [row("EECE 901", "1", "MWF", "08:00", "08:50", "Sampleton, Carla"),
         row("EECE 901", "2", "MWF", "09:00", "09:50", "Sampleton, Carla"),
         row("EECE 902", "1", "MWF", "08:00", "08:50", "Sampleton, Carla"),
         row("EECE 903", "1", "TR", "09:30", "10:45", "Testperson, Alice")]
    with transaction() as s:
        va = schedules.save_version(s, "202710", a, "department").id
        vb = schedules.save_version(s, "202710", b, "tessera", inputs={"core_plan": {"CCE E1": ["901", "902", "901L"]}}).id
        out = schedules.compare(s, va, vb)
    e1 = out["cohorts"]["CCE E1"]
    assert (e1["a"]["clashing_section_pairs"], e1["a"]["clash_free_combination"]) == (1, True)
    assert (e1["b"]["clashing_section_pairs"], e1["b"]["clash_free_combination"]) == (1, True)
    assert e1["b"]["not_scheduled"] == ["EECE 901L"]
    loads = {x["name"]: (x["a"], x["b"]) for x in out["instructor_loads"]}
    assert loads == {"Sampleton, Carla": (2, 3), "Testperson, Alice": (2, 1), "Testperson, Bob": (1, 0)}
    assert out["mwf_tr_split"] == {"a": {"MWF": 2, "TR": 2, "other": 0}, "b": {"MWF": 3, "TR": 1, "other": 0}}
    assert out["lectures_after_17"] == {"a": 1, "b": 0}
    assert [m["section"] for m in out["moved"]] == ["EECE 901-2 lecture", "EECE 903-1 lecture"]
    assert out["changed_teacher"] == [{"section": "EECE 901-1 lecture", "a": "Testperson, Alice",
                                       "b": "Sampleton, Carla"}]
    assert out["only_in_a"] == ["EECE 901L-1 lab"]


def test_compare_finds_no_clash_free_combination(db):
    add_term()
    a = [row("EECE 901", "1", "MWF", "08:00", "08:50"), row("EECE 902", "1", "MWF", "08:00", "08:50"),
         row("EECE 902", "2", "M", "08:00", "09:15"), row("EECE 904", "1", "TR", None, None)]
    with transaction() as s:
        v = schedules.save_version(s, "202710", a, "tessera", inputs={"core_plan": {"CSE E1": ["901", "902"]}}).id
        out = schedules.compare(s, v, v)
    assert out["cohorts"]["CSE E1"]["a"] == {"courses": ["EECE 901", "EECE 902"], "not_scheduled": [],
                                             "clashing_section_pairs": 2, "clash_free_combination": False}


def test_endpoints_and_export_saves_first(client):
    add_term()
    client.app.state.store.ws.update(workspace())
    r = client.post("/api/db/terms/202710/export")
    assert r.status_code == 200, r.text
    assert "Fall%202026-27%20v1.xlsx" in r.headers["content-disposition"]
    vid = int(r.headers["x-version-id"])
    wb = load_workbook(io.BytesIO(r.content))
    sh = wb["Offerings"]
    assert [sh.cell(4, c).value for c in range(1, 17)] == [None, "CRNs", "Level", "Course #", "Title", "Cr.", "Sec.",
                                                           "Major", "Restriction on DCU", None, "Time", "Room",
                                                           "Minimum Cap", "Requested Room Cap", "Actual room",
                                                           "Instructor"]
    assert sorted(sh.cell(i, 4).value for i in range(5, 8)) == ["EECE 901", "EECE 901", "EECE 902"]
    listed = client.get("/api/db/terms/202710/versions").json()
    assert [(v["id"], v["number"], v["status"], v["mode"], v["check_passed"]) for v in listed] == \
        [(vid, 1, "draft", "A", True)]
    again = client.post("/api/db/terms/202710/export", json={"version_id": vid})
    assert again.status_code == 200 and len(client.get("/api/db/terms/202710/versions").json()) == 1
    v2 = client.post("/api/db/terms/202710/versions", json={"note": "second"}).json()
    assert v2["number"] == 2
    assert client.get(f"/api/db/versions/compare?a={vid}&b={v2['id']}").status_code == 200
    assert client.post(f"/api/db/versions/{vid}/approve").json()["status"] == "approved"
    assert client.delete(f"/api/db/versions/{vid}").status_code == 422
    assert client.delete(f"/api/db/versions/{v2['id']}").status_code == 200
    assert client.post("/api/db/terms/202710/export", json={"version_id": 999}).status_code == 404
    assert len(client.get(f"/api/db/versions/{vid}").json()) == 3

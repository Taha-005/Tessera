"""Data foundation B7: 12-hour times and the Level column in department files; AI usage from llm_call.
Invented data only."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from db import documents, imports, llm_log, schedules
from db import workspace as dbw
from db.engine import transaction
from db.errors import Refused
from db.models import Section
from db.readers.dept_schedule import read_time
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)
from tests.test_db_schedule import FALL_HEAD, fall_row


@pytest.mark.parametrize("cell,start,end,converted", [
    ("8:00-9:15", "08:00", "09:15", False),
    ("14:00-15:15", "14:00", "15:15", False),
    ("1:00-2:15", "13:00", "14:15", True),
    ("12:30-1:45", "12:30", "13:45", True),
    ("5-6:15", "17:00", "18:15", True),
    ("11:00-12:15", "11:00", "12:15", False),
])
def test_twelve_hour_times(cell, start, end, converted):
    assert read_time(cell) == (start, end, converted)


def test_a_converted_time_that_makes_no_sense_is_refused():
    with pytest.raises(Refused):
        read_time("7:30-8:45")   # 19:30-08:45: reported, never guessed


FILE = [FALL_HEAD,
        fall_row("90301", "EECE 930", "Invented Afternoon", 3, 1, "TR", "2:00-3:15", "", 30, 35, "Testperson, Alice"),
        fall_row("90302", "EECE 931", "Invented Morning", 3, 1, "MWF", "9:00-9:50", "", 30, 35, "Sampleton, Carla")]
FILE[1][2], FILE[2][2] = "Sophomore", "Graduate"


def test_preview_lists_converted_times_and_level_is_kept(db):
    add_term()
    doc = documents.upload("s.xlsx", make_xlsx(FILE), "dept_schedule", "202710")[0].id
    pre = imports.preview(doc)
    assert [(c["row"], c["time"], c["read_as"], c["note"]) for c in pre["converted"]] == [
        (2, "2:00-3:15", "14:00-15:15", "converted, please check")]
    assert {r["crn"]: r["level"] for r in pre["rows"]} == {"90301": "Sophomore", "90302": "Graduate"}
    imports.save(doc)
    with transaction() as s:
        assert {x.crn: x.level for x in s.scalars(select(Section))} == {"90301": "Sophomore", "90302": "Graduate"}
        v = schedules.build_department_version(s, "202710")
        rows = {r["crn"]: r for r in schedules.version_rows(s, v.id)}
        assert rows["90301"]["level"] == "Sophomore" and rows["90301"]["start"] == "14:00"
        data = schedules.export_xlsx(s, v.id)
    sh = load_workbook(io.BytesIO(data))["Offerings"]
    levels = {str(sh.cell(i, 2).value): sh.cell(i, 3).value for i in range(5, sh.max_row + 1) if sh.cell(i, 2).value}
    assert levels == {"90301": "Sophomore", "90302": "Graduate"}


def test_usage_comes_from_llm_call_and_new_entries_drop_the_old_keys(client):
    tid = add_term()
    client.put("/api/db/terms/current", json={"term_id": tid})
    client.put("/api/notes", json={"notes": "x"})
    with transaction() as s:
        data = dbw.get_entry(s, tid).data
        assert not {"usage", "llm_log", "llm_sent"} & set(data)
        llm_log.add_call(s, {"step": "notes", "ok": True, "seconds": 1.5, "prompt_tokens": 100,
                             "completion_tokens": 20, "cost_usd": 0.004}, tid)
        llm_log.add_call(s, {"step": "notes", "ok": False, "error": "x", "seconds": 9.0}, tid)
        llm_log.add_call(s, {"step": "notes", "ok": True, "seconds": 2.0, "cost_usd": 1.0}, None)   # other term
    u = client.get("/api/workspace").json()["usage"]
    assert u == {"calls": 1, "prompt_tokens": 100, "completion_tokens": 20, "cost_usd": 0.004, "seconds": 1.5}


def test_an_old_entry_keeps_its_usage_keys_and_still_counts_them(client):
    tid = add_term()
    old = {"term_name": "x", "courses": [], "rules": [],
           "usage": {"calls": 3, "prompt_tokens": 300, "completion_tokens": 30, "cost_usd": 0.01, "seconds": 4.0},
           "llm_log": [{"step": "extract", "at": "2026-01-01T00:00:00"}], "llm_sent": [{"at": "x", "text": "P01 ..."}]}
    store = client.app.state.store
    store.put_entry(tid, old, replace=False)
    client.put("/api/db/terms/current", json={"term_id": tid})
    with transaction() as s:
        llm_log.add_call(s, {"step": "notes", "ok": True, "seconds": 1.0, "prompt_tokens": 10, "cost_usd": 0.002}, tid)
    assert client.get("/api/workspace").json()["usage"] == {"calls": 4, "prompt_tokens": 310, "completion_tokens": 30,
                                                            "cost_usd": 0.012, "seconds": 5.0}
    client.put("/api/notes", json={"notes": "changed"})   # saved again: the old keys stay exactly as stored
    with transaction() as s:
        data = dbw.get_entry(s, tid).data
    assert data["usage"] == old["usage"] and data["llm_log"] == old["llm_log"] and data["llm_sent"] == old["llm_sent"]

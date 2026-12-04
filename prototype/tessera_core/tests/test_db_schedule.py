"""Stage 5: department schedule files -> history; registrar export -> seat caps. Invented sheets only."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from db import documents, history, imports
from db import reference as ref
from db.engine import transaction
from db.errors import Refused
from db.models import Document, Meeting, Section, Teaching
from db.readers.dept_schedule import parse_course
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)

FALL_HEAD = [None, "CRNs", "Level", "Course #", "Title", "Cr.", "Sec.", "Major", "Restriction on DCU", None, "Time",
             "Room", "Minimum Cap", "Requested Room Cap", "Actual room", "Instructor"]


def fall_row(crn, code, title="", cr="", sec="", days="", time="", room="", mn="", mx="", who="", major="",
             restr=""):
    return [None, crn, "Invented Level", code, title, cr, sec, major, restr, days, time, room, mn, mx, None, who]


FALL = [[None, None, None, "Department of Invented Engineering"],
        [None, None, None, "Course Offerings for Spring 2099"],   # wrong title: the upload's term wins
        [],
        FALL_HEAD,
        fall_row("90101", "EECE 910", "Invented Circuits", 3, 1, "W,F", "8:00-8:50", "RGB 101", 40, 45,
                 "Testperson, Alice", "CCE-ECE", "E2-CCE"),
        fall_row("", "EECE AL", "", "", 1, "M", "8:00-8:50", "RGB 999", "", "", "Someone Else"),
        fall_row("90101", "EECE 910r", "", "", 1, "T", "17:00-18:45", "RGB 102", "", "", "Recitation Person"),
        fall_row("90110", "EECE 920", "Invented Signals", 3, 1, "TR", " 9:30-10:45", "Bldg 2", 30, 35,
                 "Sampleton, Carla"),
        fall_row("", "EECE 920 Lab", "", "", 1, "R", "14:00-16:45", "Lab 1", "", "", "Lab Person"),
        fall_row("90120", "EECE 920L", "Invented Signals Lab", 1, 1, "M", "14:00-16:45", "Lab 2", 15, 16,
                 "Testperson, Bob"),
        fall_row("90130", "EECE 955/932", "Invented Grad Topic", 3, 1, "TR", "17:00-18:15", "", "", "",
                 "Testperson, Alice"),
        fall_row("90131", "EECE 932/955", "Invented Grad Topic", 3, 1, "TR", "17:00-18:15", "", "", "",
                 "Testperson, Alice"),
        fall_row("90140", "EECE 933/CMPS 944", "Invented Shared", 3, 1, "MWF", "10:00-10:50", "", "", "",
                 "Sampleton"),
        fall_row("90150", "EECE 980L (by license only 20)", "Invented License Lab", 1, 1, "T", "14:00-16:45"),
        fall_row("9015", "EECE 911", "Bad CRN Course", 3, 1, "MWF", "9:00-9:50"),
        fall_row("90160", "EECE 912", "Bad Credits Course", "x", 1, "M,W,F", "11:00-11:50", "", "", "",
                 "Testperson, Alice / Sampleton, Carla / Testperson,  Alice"),
        fall_row("90170", "EECE 913", "Invented AL Course", 3, 2, "TR", "11:00-12:15"),
        fall_row("", "EECE 913 EL", "", "", 2, "F", "11:00-12:15"),
        fall_row("90180", "EECE 914P", "Invented Project", 3, 1)]

SPRING_HEAD = [None, "Level", "Course #", "CRN", "Title", "Designation", "Notes EL", "Cr.", "Sec.", "Major",
               "Restriction on DCU", "Day", "Time", "Min Cap", "Max Cap", "Room ", "Instructor "]
SPRING = [[None, "Invented Department"], SPRING_HEAD,
          [None, "First", "EECE 910", 90201, "Invented Circuits", None, None, 3, 1, "ALL", None, "W,F", "8:00-8:50",
           40, 45, "RGB 101", "Testperson, Alice"],
          [None, "First", "EL", None, None, None, None, None, 1, None, None, "M", "8:00-8:50", None, None, "X", None],
          [None, "First", "EECE 910 lab", 90201, None, None, None, None, 1, None, None, "T", "14:00-16:45", None,
           None, "Lab", None],
          [None, "Second", "EECE 921L", 90202, "Invented Lab", None, None, 1, 1, None, None, "R", "14:00-16:45",
           12, 14, "Lab", "Sampleton, Carla"]]


def upload(rows, term="202710", name="schedule.xlsx") -> int:
    return documents.upload(name, make_xlsx(rows), "dept_schedule", term)[0].id


def sections(term="202710") -> dict[str, Section]:
    with transaction() as s:
        return {x.crn: x for x in s.scalars(select(Section).where(Section.term_id == term))}


def meetings(crn, term="202710") -> list[tuple]:
    with transaction() as s:
        q = (select(Meeting.kind, Meeting.days, Meeting.start, Meeting.end).join(Section)
             .where(Section.crn == crn, Section.term_id == term).order_by(Meeting.id))
        return [tuple(r) for r in s.execute(q)]


def teachers(crn, term="202710") -> list[str]:
    with transaction() as s:
        q = select(Teaching.name_as_written).join(Section).where(Section.crn == crn, Section.term_id == term)
        return sorted(s.scalars(q))


@pytest.mark.parametrize("cell,kind,course,also,note", [
    ("EECE 210", "section", "EECE 210", [], None),
    ("EECE 210r", "recitation", "EECE 210", [], None),
    ("EECE 230 lab", "lab_meeting", "EECE 230", [], None),
    ("EECE 330 Lab", "lab_meeting", "EECE 330", [], None),
    ("EECE 321L", "section", "EECE 321L", [], None),
    ("EL", "active", None, [], None), ("AL", "active", None, [], None), ("EECE AL", "active", None, [], None),
    ("EECE 210 EL", "active", "EECE 210", [], None),
    ("EECE 455/632", "section", "EECE 455", ["EECE 632"], None),
    ("EECE 632/455", "section", "EECE 632", ["EECE 455"], None),
    ("EECE 433/CMPS 244", "section", "EECE 433", ["CMPS 244"], None),
    ("EECE 503P/798S", "section", "EECE 503P", ["EECE 798S"], None),
    ("EECE 480L (by license only 20)", "section", "EECE 480L", [], "by license only 20"),
    ("Total", "bad", None, [], None),
])
def test_course_cells(cell, kind, course, also, note):
    got = parse_course(cell)
    assert (got["kind"], got["course"], got["also"], got["note"]) == (kind, course, also, note)


def test_preview_writes_nothing_and_reports(db):
    add_term()
    pre = imports.preview(upload(FALL))
    assert pre["term"] == "202710" and pre["read_from"][0]["header_row"] == 4
    assert pre["read_from"][0]["columns"]["days"] == "(no header)"
    probs = " | ".join(p["problem"] for p in pre["problems"])
    assert "CRN '9015' is not 5 digits" in probs and "credits is not a whole number: 'x'" in probs
    assert ["EECE 932", "EECE 955"] in pre["cross_lists"] and ["CMPS 944", "EECE 933"] in pre["cross_lists"]
    assert sections() == {}


def test_fall_layout_saved(db):
    add_term()
    out = imports.save(upload(FALL))
    secs = sections()
    assert "9015" not in secs and len(secs) == 10
    # AL row: its day joins the lecture days, its room and instructor are ignored
    assert meetings("90101") == [("lecture", "MWF", "08:00", "08:50"), ("recitation", "T", "17:00", "18:45")]
    assert teachers("90101") == ["Testperson, Alice"]           # recitation teacher not stored
    assert meetings("90110") == [("lecture", "TR", "09:30", "10:45"), ("lab", "R", "14:00", "16:45")]
    assert teachers("90110") == ["Sampleton, Carla"]            # lab-session teacher not stored
    assert meetings("90120") == [("lab", "M", "14:00", "16:45")] and teachers("90120") == ["Testperson, Bob"]
    assert meetings("90170") == [("lecture", "TRF", "11:00", "12:15")]
    assert meetings("90180") == [("lecture", None, None, None)]
    assert teachers("90160") == ["Sampleton, Carla", "Testperson, Alice"]
    assert secs["90150"].note == "by license only 20" and secs["90150"].course_code == "EECE 980L"
    assert (secs["90101"].min_cap, secs["90101"].max_cap, secs["90101"].reserved_for, secs["90101"].restriction) \
        == (40, 45, "CCE-ECE", "E2-CCE")
    assert secs["90130"].course_code == "EECE 955" and secs["90131"].course_code == "EECE 932"
    with transaction() as s:
        assert ref.cross_lists(s, "202710") == [("CMPS 944", "EECE 933"), ("EECE 932", "EECE 955")]
        assert ref.course_info(s, "EECE 920L")["kind"] == "lab" and ref.course_info(s, "EECE 920")["kind"] == "lecture"
        assert ref.find_lab(s, 920) == ["EECE 920L"] and ref.find_lecture(s, 920) == ["EECE 920"]
        assert ref.course_info(s, "EECE 912")["credits"] is None                     # 'x' never guessed
        assert ref.course_info(s, "EECE 910") == {"code": "EECE 910", "kind": "lecture", "prefix": "EECE",
                                                  "number": 910, "title": "Invented Circuits", "credits": 3,
                                                  "department": "EECE"}
        assert s.get(Document, out["document_id"]).status == "read"
    assert out["sections"] == 10 and "EECE 920L" in out["courses_created"]


def test_spring_layout_saved(db):
    add_term("spring", "2026-27")
    imports.save(upload(SPRING, "202720"))
    assert meetings("90201", "202720") == [("lecture", "MWF", "08:00", "08:50"), ("lab", "T", "14:00", "16:45")]
    assert teachers("90202", "202720") == ["Sampleton, Carla"]
    assert sections("202720")["90202"].max_cap == 14


def test_reread_replaces_only_this_documents_rows(db):
    add_term()
    first = upload(FALL)
    imports.save(first)
    other = upload([FALL_HEAD, fall_row("90901", "EECE 990", "Other File", 3, 1, "TR", "8:00-9:15", who="Someone")],
                   name="other.xlsx")
    imports.save(other)
    before = {c: x.id for c, x in sections().items()}
    imports.save(first)
    after = sections()
    assert set(after) == set(before)
    assert after["90901"].id == before["90901"] and after["90101"].id != before["90101"]
    clash = upload([FALL_HEAD, fall_row("90101", "EECE 990", "Same CRN", 3, 1, "TR", "8:00-9:15")], name="c.xlsx")
    pre = imports.preview(clash)
    assert pre["sections"] == 0 and "already stored" in pre["problems"][0]["problem"]


def test_remove_document_drops_its_rows(db):
    add_term()
    d = upload(FALL)
    imports.save(d)
    with transaction() as s:
        documents.remove(s, d)
    assert sections() == {}
    with transaction() as s:
        assert s.get(Document, d).status == "removed"
    with pytest.raises(Refused):
        imports.save(d)


def test_summer_refused(db):
    add_term("summer", "2026-27")
    d = upload(FALL, "202730")
    with pytest.raises(Refused, match="summer"):
        imports.preview(d)


def test_no_header_refused(db):
    add_term()
    with pytest.raises(Refused):
        imports.preview(upload([["just", "a", "table"]]))


def test_teaching_linked_to_people(db):
    add_term()
    with transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
    out = imports.save(upload(FALL))
    assert out["teaching_linked"] == 4  # Alice on 90101, 90130, 90131, 90160
    with transaction() as s:
        alice = ref.find_person(s, "Testperson", "Alice")
        assert [c["course"] for c in history.courses_taught(s, alice.id, "202710")] == \
            ["EECE 910", "EECE 912", "EECE 932", "EECE 955"]


def registrar_csv(rows: list[str]) -> bytes:
    return ("term,crn,course,section,credits,title,schedule_type,seat_cap,seats_left,primary_instructor\n"
            + "\n".join(rows) + "\n").encode()


def test_registrar_export_fills_seat_cap_only(db):
    add_term()
    imports.save(upload(FALL))
    csv = registrar_csv(["202710,90101,EECE 910,1,3,Invented Circuits,Lecture,44,2,Someone New",
                         "202710,90101,EECE 910,1,3,Invented Circuits,Lecture,44,2,Someone New",
                         "202710,90120,EECE 920L,1,1,Invented Lab,Lab,16,0,",
                         "202710,99999,EECE 999,1,3,Unknown,Lecture,30,1,",
                         "202710,9012,EECE 999,1,3,Bad,Lecture,30,1,",
                         "202710,90110,EECE 920,1,3,Invented Signals,Lecture,lots,1,",
                         "202620,90130,EECE 955,1,3,Other Term,Lecture,10,1,"])
    d = documents.upload("export.csv", csv, "registrar_export", "202710")[0].id
    pre = imports.preview(d)
    assert pre["unmatched_crns"] == ["99999"] and pre["seat_caps"]["90101"] == {"was": None, "now": 44}
    assert len(pre["problems"]) == 3
    t_before, m_before = teachers("90101"), meetings("90101")
    out = imports.save(d)
    assert out["seat_caps_changed"] == 2
    secs = sections()
    assert (secs["90101"].seat_cap, secs["90120"].seat_cap, secs["90110"].seat_cap) == (44, 16, None)
    assert teachers("90101") == t_before and meetings("90101") == m_before


def test_schedule_import_endpoint(client):
    add_term()
    d = upload(FALL)
    assert client.post(f"/api/db/documents/{d}/preview").json()["sections"] == 10
    assert client.post(f"/api/db/documents/{d}/import").json()["sections"] == 10

"""Stage 4: faculty list -> people, and teaching questions. Invented names only."""

from __future__ import annotations

import pytest

from db import documents, history, imports
from db import reference as ref
from db.engine import transaction
from db.errors import Refused
from db.models import Document, Person
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)

HEAD = ["Last Name", "First Name", "Rank", "Full/Part Time"]
FIRST = [["Department of Invented Studies"], [], HEAD,
         ["Testperson", "Alice", "Professor", "Full Time"],
         ["Testperson", "Bob", "lecturer", "PT"],
         ["Sampleton", "Carla", "Associate Professor", "full-time"],
         ["Nobody", "Dan", "Wizard", "Full Time"],
         ["Blankrank", "Eve", "", "Part Time"],
         ["Oddkind", "Fay", "Instructor", "sometimes"]]


def upload(rows, name="faculty.xlsx") -> int:
    doc, _ = documents.upload(name, make_xlsx(rows), "faculty_list")
    return doc.id


def people() -> dict[str, tuple]:
    with transaction() as s:
        return {p.display_name: (p.rank, p.kind, p.active) for p in ref.list_people(s)}


def test_preview_then_save(db):
    d = upload(FIRST)
    pre = imports.preview(d)
    assert len(pre["add"]) == 3 and pre["deactivate"] == []
    assert pre["read_from"]["header_row"] == 3
    assert {p["row"] for p in pre["problems"]} == {7, 8, 9}
    assert people() == {}  # preview writes nothing
    out = imports.save(d)
    assert (out["added"], out["rows_not_saved"]) == (3, 3)
    assert people() == {"Testperson A.": ("Professor", "full_time", True),
                        "Testperson B.": ("Lecturer", "part_time", True),
                        "Sampleton": ("Associate Professor", "full_time", True)}
    with transaction() as s:
        assert s.get(Document, d).status == "read"


@pytest.mark.parametrize("drop", ["Rank", "Full/Part Time", "First Name"])
def test_missing_column_refuses_the_file(db, drop):
    head = [h for h in HEAD if h != drop]
    d = upload([head, ["Testperson", "Alice", "Professor"]])
    with pytest.raises(Refused):
        imports.preview(d)
    with pytest.raises(Refused):
        imports.save(d)
    with transaction() as s:
        doc = s.get(Document, d)
        assert doc.status == "failed" and doc.error
    assert people() == {}


def test_later_list_updates_adds_and_deactivates(db):
    imports.save(upload(FIRST))
    second = [HEAD,
              ["Testperson", "Alice", "Professor", "FT"],              # unchanged
              ["Testperson", "Bob", "Senior Lecturer", "Full Time"],   # rank and kind change
              ["Newperson", "Gail", "Assistant Professor", "Part Time"]]  # new; Sampleton missing
    pre = imports.preview(upload(second, "faculty2.xlsx"))
    assert [x["name"] for x in pre["deactivate"]] == ["Sampleton, Carla"]
    with transaction() as s:
        n_before = s.query(Person).count()
    imports.save(pre["document_id"])
    assert people() == {"Testperson A.": ("Professor", "full_time", True),
                        "Testperson B.": ("Senior Lecturer", "full_time", True),
                        "Sampleton": ("Associate Professor", "full_time", False),
                        "Newperson": ("Assistant Professor", "part_time", True)}
    with transaction() as s:
        assert s.query(Person).count() == n_before + 1  # nobody deleted


def test_failed_save_keeps_nothing(db, monkeypatch):
    d = upload(FIRST)

    def boom(*a, **k):
        raise RuntimeError("disk full (simulated)")
    monkeypatch.setattr(history, "link_teaching", boom)
    with pytest.raises(RuntimeError):
        imports.save(d)
    assert people() == {}
    with transaction() as s:
        assert s.get(Document, d).status == "failed"


def _history():
    """Two invented terms with teaching rows written by name only."""
    add_term("fall", "2025-26")
    add_term("fall", "2026-27")
    with transaction() as s:
        for c in ("EECE 901", "EECE 902", "EECE 901L"):
            ref.ensure_course(s, c)
        rows = [("202610", "90001", "EECE 901", "1", "Testperson, Alice"),
                ("202610", "90002", "EECE 901", "2", "Testperson, Alice"),
                ("202610", "90003", "EECE 901L", "1", "Sampleton"),
                ("202710", "90011", "EECE 901", "1", "Sampleton, Carla"),
                ("202710", "90012", "EECE 902", "1", "A. Testperson")]
        for term, crn, code, num, who in rows:
            sec = history.add_section(s, term, crn, code, number=num)
            history.add_meeting(s, sec, "lecture", "M,W,F", "08:00", "08:50")
            history.add_teaching(s, sec, who)


def test_teaching_linked_after_faculty_import(db):
    _history()
    with transaction() as s:
        assert {t.person_id for t in s.query(history.Teaching)} == {None}
    out = imports.save(upload(FIRST))
    assert out["teaching_linked"] == 4  # "A. Testperson" (initial only) is never guessed: stays unlinked
    with transaction() as s:
        alice = ref.find_person(s, "Testperson", "Alice")
        carla = ref.find_person(s, "Sampleton", "Carla")
        assert history.courses_taught(s, alice.id, "202610") == [
            {"course": "EECE 901", "section": "1", "crn": "90001"},
            {"course": "EECE 901", "section": "2", "crn": "90002"}]
        assert history.teaching_history(s, carla.id) == [
            {"term_id": "202610", "term": "Fall 2025-26", "courses": {"EECE 901L": 1}},
            {"term_id": "202710", "term": "Fall 2026-27", "courses": {"EECE 901": 1}}]
        assert history.who_taught(s, "EECE 901") == [
            {"term_id": "202610", "term": "Fall 2025-26", "person_id": alice.id, "name": "Testperson A.",
             "sections": 2},
            {"term_id": "202710", "term": "Fall 2026-27", "person_id": carla.id, "name": "Sampleton",
             "sections": 1}]
        assert history.who_taught(s, "EECE 902")[0]["name"] == "A. Testperson"


def test_history_endpoints(client):
    _history()
    imports.save(upload(FIRST))
    with transaction() as s:
        alice = ref.find_person(s, "Testperson", "Alice").id
    assert client.get(f"/api/db/people/{alice}/history").json()[0]["courses"] == {"EECE 901": 2}
    assert len(client.get(f"/api/db/people/{alice}/terms/202610").json()) == 2
    assert client.get("/api/db/courses/EECE 901L/taught").json()[0]["name"] == "Sampleton"
    assert client.get("/api/db/people/999/history").status_code == 404


def test_import_endpoints(client):
    d = upload(FIRST)
    pre = client.post(f"/api/db/documents/{d}/preview")
    assert pre.status_code == 200 and len(pre.json()["problems"]) == 3
    r = client.post(f"/api/db/documents/{d}/import")
    assert r.status_code == 200 and r.json()["added"] == 3
    assert len(client.get("/api/db/people").json()) == 3
    bad = upload([["Last Name", "First Name"], ["Testperson", "Alice"]], "bad.xlsx")
    assert client.post(f"/api/db/documents/{bad}/import").status_code == 422

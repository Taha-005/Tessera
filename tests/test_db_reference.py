"""Stage 2: reference tables. Invented people and courses only."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from db import reference as ref
from db.engine import transaction
from db.errors import Refused
from db.models import Course, CrossList, LectureCourse, Person, Term, User
from tests.db_helpers import _template, db  # noqa: F401  (fixtures)


def test_banner_codes():
    assert ref.term_id_for("fall", "2026-27") == "202710"
    assert ref.term_id_for("Spring", "2026-27") == "202720"
    assert ref.term_id_for("summer", "2026-27") == "202730"
    assert ref.term_from_id("202720") == ("spring", "2026-27")
    for bad in [("winter", "2026-27"), ("fall", "2026-28"), ("fall", "26-27")]:
        with pytest.raises(Refused):
            ref.term_id_for(*bad)


def test_add_term(db):
    with transaction() as s:
        t = ref.add_term(s, "fall", "2026-27")
        assert (t.id, t.name, t.status) == ("202710", "Fall 2026-27", "planning")
    with pytest.raises(Refused), transaction() as s:
        ref.add_term(s, "fall", "2026-27")


@pytest.mark.parametrize("fields", [
    dict(id="202710", name="x", season="autumn", academic_year="2026-27"),
    dict(id="202710", name="x", season="fall", academic_year="2026-28"),
    dict(id="202720", name="x", season="fall", academic_year="2026-27"),   # code says spring
    dict(id="202610", name="x", season="fall", academic_year="2026-27"),   # wrong year in code
    dict(id="202710", name="x", season="fall", academic_year="2026-27", status="done"),
])
def test_bad_term_values_refused_by_table(db, fields):
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Term(**fields))


def test_seeded_ranks(db):
    with transaction() as s:
        assert set(ref.list_ranks(s)) == {"Professor", "Associate Professor", "Assistant Professor",
                                          "Senior Lecturer", "Lecturer", "Instructor"}
        ref.add_rank(s, "Visiting Professor")
        assert "Visiting Professor" in ref.list_ranks(s)


def test_people_and_display_names(db):
    with transaction() as s:
        a = ref.add_person(s, "Testperson", "Alice", "professor", "full_time")
        assert a.display_name == "Testperson" and a.rank == "Professor"
        b = ref.add_person(s, "Testperson", "Bob", "Lecturer", "part_time")
        c = ref.add_person(s, "Otherperson", "Carl", "Instructor", "full_time")
        assert (a.display_name, b.display_name, c.display_name) == ("Testperson A.", "Testperson B.", "Otherperson")
        assert ref.match_person(s, "Testperson, Alice").id == a.id
        assert ref.match_person(s, "Dr. Bob Testperson").id == b.id
        assert ref.match_person(s, "Testperson B.").id == b.id
        assert ref.match_person(s, "Testperson") is None  # two people: unclear
        assert ref.match_person(s, "otherperson").id == c.id


@pytest.mark.parametrize("rank,kind", [("Wizard", "full_time"), ("Professor", "half_time")])
def test_bad_person_values_refused(db, rank, kind):
    with pytest.raises(Refused), transaction() as s:
        ref.add_person(s, "Testperson", "Alice", rank, kind)


def test_person_table_checks(db):
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Person(last="Testperson", first="A", key="k", display_name="T", rank="Wizard", kind="full_time"))
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Person(last="Testperson", first="A", key="k", display_name="T", rank="Professor", kind="sometimes"))
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Person(last="Testperson", first="A", key="k", display_name="T", rank=None, kind="full_time"))


def test_same_person_twice_refused(db):
    with transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
    with pytest.raises(Refused), transaction() as s:
        ref.add_person(s, "TESTPERSON", "alice m", "Professor", "full_time")


def test_lecture_and_lab_coexist_unlinked(db):
    with transaction() as s:
        ref.add_course(s, "EECE 935", "Invented Lecture", 3)
        ref.add_course(s, "eece-935l", "Invented Lab", 1)
        ref.add_course(s, "EECE 936P", "Invented Project", 3)
        assert ref.course_info(s, "EECE 935")["kind"] == "lecture"
        lab = ref.course_info(s, "EECE 935L")
        assert (lab["kind"], lab["number"], lab["credits"]) == ("lab", 935, 1)
        assert ref.find_lab(s, 935) == ["EECE 935L"]
        assert ref.find_lecture(s, 935) == ["EECE 935"]
        assert ref.find_lab(s, 936) == []
        assert ref.find_lecture(s, 936) == ["EECE 936P"]


@pytest.mark.parametrize("code", ["EECE", "93", "EECE 9351", "EECE 935LL", "hello world"])
def test_bad_course_codes_refused(db, code):
    with pytest.raises(Refused), transaction() as s:
        ref.add_course(s, code)


def test_course_table_checks(db):
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Course(code="EECE 935L", kind="lecture"))      # a code ending in L is a lab
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Course(code="eece 935", kind="lecture"))       # not normalised
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Course(code="EECE 935", kind="seminar"))
    with pytest.raises(IntegrityError), transaction() as s:   # lecture details for a lab course
        s.add(Course(code="EECE 935L", kind="lab"))
        s.flush()
        s.add(LectureCourse(code="EECE 935L", kind="lecture", prefix="EECE", number=935))
    with pytest.raises(IntegrityError), transaction() as s:   # number does not match the code
        s.add(Course(code="EECE 935", kind="lecture"))
        s.flush()
        s.add(LectureCourse(code="EECE 935", prefix="EECE", number=936))


def test_cross_lists(db):
    with transaction() as s:
        ref.add_term(s, "fall", "2026-27")
        for c in ("EECE 955", "EECE 932", "CMPS 944"):
            ref.add_course(s, c)
        cl = ref.add_cross_list(s, "202710", "EECE 955", "EECE 932")
        assert (cl.course_code, cl.also_code) == ("EECE 932", "EECE 955")
        ref.add_cross_list(s, "202710", "EECE 955", "CMPS 944")
    with pytest.raises(Refused), transaction() as s:       # same pair, other order
        ref.add_cross_list(s, "202710", "EECE 932", "EECE 955")
    with pytest.raises(Refused), transaction() as s:       # a code with itself
        ref.add_cross_list(s, "202710", "EECE 955", "eece 955")
    with pytest.raises(Refused), transaction() as s:       # unknown term
        ref.add_cross_list(s, "202810", "EECE 955", "EECE 932")
    with pytest.raises(IntegrityError), transaction() as s:   # the table refuses too
        s.add(CrossList(term_id="202710", course_code="EECE 955", also_code="EECE 955"))
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(CrossList(term_id="202710", course_code="EECE 955", also_code="EECE 932"))  # wrong order
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(CrossList(term_id="202710", course_code="EECE 932", also_code="EECE 955"))  # duplicate
    with transaction() as s:
        assert ref.cross_lists(s, "202710") == [("CMPS 944", "EECE 955"), ("EECE 932", "EECE 955")]


def test_users(db):
    with transaction() as s:
        assert ref.add_user(s, "Testuser", "scheduler").role == "scheduler"
    with pytest.raises(Refused), transaction() as s:
        ref.add_user(s, "Other", "owner")
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(User(name="Other", role="owner"))


def test_failed_transaction_keeps_nothing(db):
    with pytest.raises(Refused), transaction() as s:
        ref.add_course(s, "EECE 977")
        ref.add_course(s, "EECE 977")
    with transaction() as s:
        assert ref.course_info(s, "EECE 977") is None

"""Stage 6: catalogue plans and what a cohort is expected to take. Invented plans only."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from db import catalogue as cat
from db import documents, imports
from db.engine import transaction
from db.errors import Refused
from db.models import CataloguePlan
from tests.db_helpers import _template, add_term, client, db  # noqa: F401  (fixtures)

HEAD = "program,term_no,season,course_code,placeholder,credits"


def upload(lines: list[str], year: str, name="plan.csv") -> int:
    return documents.upload(name, ("\n".join([HEAD, *lines]) + "\n").encode(), "catalogue_plan",
                            catalogue_year=year)[0].id


E1_2026 = ["CCE,I,fall,EECE 901,,3", "CCE,I,fall,FEAA 900,,3", "CCE,I,fall,,Invented Humanities Elective,3",
           "CCE,II,spring,EECE 902,,3", "CCE,II,spring,inde 901,,3", "CCE,III,summer,EECE 903,,1",
           "CSE,1,fall,EECE 901,,3"]


def test_cohort_catalogue_years():
    assert [cat.catalogue_year_for(c, "2026-27") for c in ("E1", "E2", "E3", "E4")] == \
        ["2026-27", "2025-26", "2024-25", "2023-24"]
    assert [cat.term_no_for("E1", x) for x in ("fall", "spring", "summer")] == [1, 2, 3]
    assert [cat.term_no_for("E3", x) for x in ("fall", "spring", "summer")] == [7, 8, 9]
    assert [cat.term_no_for("E4", x) for x in ("fall", "spring", "summer")] == [10, 11, None]
    assert [cat.season_of(n) for n in (1, 4, 7, 10, 2, 5, 8, 11, 3, 6, 9)] == ["fall"] * 4 + ["spring"] * 4 + ["summer"] * 3


def test_load_and_expected(db):
    add_term("fall", "2026-27")
    add_term("spring", "2026-27")
    d = upload(E1_2026, "2026-27")
    pre = imports.preview(d)
    assert pre["programs"] == {"CCE": {"rows": 6, "replaces_loaded": False}, "CSE": {"rows": 1, "replaces_loaded": False}}
    imports.save(d)
    with transaction() as s:
        e = cat.expected_courses(s, "cce", "E1", "202710")
        assert (e["catalogue_year"], e["term_no"], e["courses"], e["placeholders"]) == \
            ("2026-27", 1, ["EECE 901", "FEAA 900"], ["Invented Humanities Elective"])
        assert cat.expected_courses(s, "CCE", "E1", "202720")["courses"] == ["EECE 902", "INDE 901"]
        e2 = cat.expected_courses(s, "CCE", "E2", "202710")
        assert e2["error"] == "catalogue 2025-26 not loaded for CCE" and e2["courses"] == []
        assert cat.expected_courses(s, "ECE", "E1", "202710")["error"] == "catalogue 2026-27 not loaded for ECE"


def test_older_catalogue_for_older_cohort(db):
    add_term("fall", "2026-27")
    imports.save(upload(["ECE,VII,fall,EECE 971,,3", "ECE,VIII,spring,EECE 972,,3"], "2024-25"))
    with transaction() as s:
        assert cat.expected_courses(s, "ECE", "E3", "202710")["courses"] == ["EECE 971"]
        assert cat.catalogue_for(s, "ECE", "E3", "202710")["loaded"] is True


def test_reload_replaces_year_and_program_only(db):
    imports.save(upload(E1_2026, "2026-27"))
    imports.save(upload(["CCE,I,fall,EECE 911,,3"], "2026-27", "plan2.csv"))
    with transaction() as s:
        rows = s.query(CataloguePlan).all()
        assert sorted((r.program, r.course_code) for r in rows) == [("CCE", "EECE 911"), ("CSE", "EECE 901")]


def test_bad_rows_reported(db):
    d = upload(["CCE,XII,fall,EECE 901,,3", "CCE,I,spring,EECE 901,,3", "CCE,I,fall,EECE 901,An elective,3",
                "CCE,I,fall,,,3", "MECH,I,fall,EECE 901,,3", "CCE,I,fall,EECE 901,,x", "CCE,I,fall,EECE 9X,,3",
                "CCE,I,fall,EECE 905,,3", "CCE,I,fall,EECE 905,,3"], "2026-27")
    pre = imports.preview(d)
    assert [p["row"] for p in pre["problems"]] == [2, 3, 4, 5, 6, 7, 8, 10]
    assert pre["programs"]["CCE"]["rows"] == 1


def test_wrong_columns_refused(db):
    d = documents.upload("p.csv", b"a,b\n1,2\n", "catalogue_plan", catalogue_year="2026-27")[0].id
    with pytest.raises(Refused):
        imports.preview(d)


def test_table_checks(db):
    d = upload(["CCE,I,fall,EECE 901,,3"], "2026-27")
    bad = [dict(term_no=1, season="spring", course_code="EECE 901"),          # I is fall
           dict(term_no=12, season="fall", course_code="EECE 901"),
           dict(term_no=1, season="fall"),                                      # neither
           dict(term_no=1, season="fall", course_code="EECE 901", placeholder="Elective"),  # both
           dict(term_no=1, season="fall", course_code="EECE 901", program="MECH")]
    for fields in bad:
        with pytest.raises(IntegrityError), transaction() as s:
            s.add(CataloguePlan(**{"catalogue_year": "2026-27", "program": "CCE", "document_id": d, **fields}))


def test_expected_endpoint(client):
    add_term()
    imports.save(upload(E1_2026, "2026-27"))
    r = client.get("/api/db/catalogue/expected", params={"program": "CCE", "cohort": "E1", "term_id": "202710"})
    assert r.json()["courses"] == ["EECE 901", "FEAA 900"]
    r = client.get("/api/db/catalogue/expected", params={"program": "XYZ", "cohort": "E1", "term_id": "202710"})
    assert r.status_code == 422

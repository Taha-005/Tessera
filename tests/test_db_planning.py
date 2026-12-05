"""Stage 7: planning workbook -> projections, core plan, other-department demand, lab lists. Invented data."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from db import documents, imports, planning
from db.engine import transaction
from db.errors import Refused
from db.models import DeptCorePlan, LabCategory, OtherDemand, Projection
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)


def grid(cells: dict[str, object]) -> list[list]:
    """{'B4': 'CSE', ...} -> rows."""
    from openpyxl.utils.cell import column_index_from_string, coordinate_from_string

    rows: list[list] = []
    for ref_, v in cells.items():
        col, row = coordinate_from_string(ref_)
        c = column_index_from_string(col) - 1
        while len(rows) < row:
            rows.append([])
        while len(rows[row - 1]) <= c:
            rows[row - 1].append(None)
        rows[row - 1][c] = v
    return rows


CELLS = {
    "A1": "Invented Planning 2026-27",
    "A3": "Fall Projection", "H3": "Fall regis so far",
    "B4": "CSE", "C4": "CCE", "D4": "ECE", "E4": "Total", "I4": "CSE", "J4": "CCE", "K4": "ECE", "L4": "Total",
    "A5": "E1", "B5": 50, "C5": 40, "D5": 30, "E5": 120, "H5": "E1", "I5": 145, "J5": 139, "K5": 128, "L5": 412,
    "A6": "E2", "B6": 48, "C6": 41, "D6": 29, "E6": 118, "H6": "E2", "I6": 144,
    "A7": "E3", "B7": 47, "C7": 39, "D7": 31, "E7": 117,
    "A8": "E4", "B8": 46, "C8": 38, "D8": 32, "E8": 116,
    "A9": "Total", "B9": 191, "E9": 471,
    "B12": "Fall", "E12": "Spring",
    "B13": "CCE", "C13": "CSE", "D13": "ECE", "E13": "CCE", "F13": "CSE", "G13": "ECE",
    "A14": "E1", "B14": "901 , 901L , feaa 900", "C14": "901, 902", "D14": "901", "E14": "902", "F14": "902",
    "G14": "902, 9X9",
    "A15": "E2", "B15": "921", "C15": "921, 922", "D15": "923",
    "A18": "Other Dep Proj", "F18": "Courses ONLY to other Dep",
    "A19": "E1", "B19": 910, "C19": "INDE", "D19": "100+20", "F19": "911, 912",
    "A20": "E2", "B20": "931", "C20": "mech", "D20": 35, "F20": "913",
    "A21": "E9", "B21": "932", "C21": "MECH", "D21": 5,
    "A23": "Core Lab", "C23": "CCE Restricted Lab", "E23": "Elective Lab",
    "A24": "901L, 902L", "C24": "921L", "E24": "901L",
    "A25": "903L",
    "A27": "Ask about room sizes",
}


def upload(cells=CELLS, sheet="Projection", term="202710", name="planning.xlsx") -> int:
    return documents.upload(name, make_xlsx(grid(cells), sheet=sheet), "planning_workbook", term)[0].id


def test_split_courses():
    assert planning.split_courses("310 , 310L , 320") == (["EECE 310", "EECE 310L", "EECE 320"], [])
    assert planning.split_courses("230, feaa 200") == (["EECE 230", "FEAA 200"], [])
    assert planning.split_courses("230, hello") == (["EECE 230"], ["hello"])


def test_preview_reads_blocks_by_label(db):
    add_term()
    pre = imports.preview(upload())
    assert len(pre["projection"]) == 12
    assert {"cohort": "E1", "program": "CSE", "students": 50} in pre["projection"]
    assert not any(p["students"] > 100 for p in pre["projection"])   # "regis so far" not stored
    assert [x["value"] for x in pre["not_placed"]] == ["Invented Planning 2026-27", "Ask about room sizes"]
    probs = " | ".join(p["problem"] for p in pre["problems"])
    assert "'9X9' is not a course code" in probs and "'E9' is not E1-E4" in probs
    with transaction() as s:
        assert s.scalar(select(Projection.id)) is None  # preview writes nothing


def test_save(db):
    add_term()
    out = imports.save(upload())
    assert out["saved"] == {"projection": 12, "core_plan": 13, "other_demand": 5, "lab_category": 5}
    with transaction() as s:
        assert planning.projections(s, "202710")["E2"] == {"CSE": 48, "CCE": 41, "ECE": 29}
        fall = planning.core_plan(s, "202710", "fall")
        assert fall[("E1", "CCE")] == ["EECE 901", "EECE 901L", "FEAA 900"]
        assert fall[("E2", "CSE")] == ["EECE 921", "EECE 922"]
        assert planning.core_plan(s, "202710", "spring")[("E1", "ECE")] == ["EECE 902"]
        other = sorted((o.course_code, o.department, o.cohort, o.students, o.note, o.only_other_dept)
                       for o in s.scalars(select(OtherDemand)))
        assert other == [("EECE 910", "INDE", "E1", 120, "100+20", False),
                         ("EECE 911", None, None, None, "offered only to other departments", True),
                         ("EECE 912", None, None, None, "offered only to other departments", True),
                         ("EECE 913", None, None, None, "offered only to other departments", True),
                         ("EECE 931", "MECH", "E2", 35, None, False)]
        labs = sorted((x.course_code, x.category) for x in s.scalars(select(LabCategory)))
        assert labs == [("EECE 901L", "core"), ("EECE 901L", "elective"), ("EECE 902L", "core"),
                        ("EECE 903L", "core"), ("EECE 921L", "restricted_CCE")]


def test_saving_again_replaces_the_terms_inputs(db):
    add_term()
    imports.save(upload())
    small = {"A1": "Fall Projection", "B2": "CSE", "C2": "CCE", "A3": "E1", "B3": 10, "C3": 20}
    imports.save(upload(small, name="planning2.xlsx"))
    with transaction() as s:
        assert planning.projections(s, "202710") == {"E1": {"CSE": 10, "CCE": 20}}
        assert s.scalar(select(DeptCorePlan.id)) is None


def test_core_plan_vs_catalogue(db):
    add_term()
    cat = documents.upload("cat.csv", b"program,term_no,course_code,placeholder,credits\n"
                           b"CCE,I,EECE 901,,3\nCCE,I,EECE 905,,3\nCCE,I,,Invented Elective,3\nCCE,II,EECE 902,,3\n",
                           "catalogue_plan", catalogue_year="2026-27")[0].id
    imports.save(cat)
    out = imports.save(upload())
    check = {(c["season"], c["cohort"], c["program"]): c for c in out["core_plan_check"]}
    e1 = check[("fall", "E1", "CCE")]
    assert e1["only_department"] == ["EECE 901L", "FEAA 900"] and e1["only_catalogue"] == ["EECE 905"]
    assert e1["catalogue_placeholders"] == ["Invented Elective"]
    spring = check[("spring", "E1", "CCE")]
    assert (spring["only_department"], spring["only_catalogue"]) == ([], [])
    assert check[("fall", "E2", "CCE")]["error"] == "catalogue 2025-26 not loaded for CCE"
    assert check[("fall", "E1", "CSE")]["error"] == "catalogue 2026-27 not loaded for CSE"


def test_no_projection_sheet_refused(db):
    add_term()
    with pytest.raises(Refused, match="Projection"):
        imports.preview(upload(sheet="Other"))


def test_table_checks(db):
    add_term()
    d = upload()
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(Projection(term_id="202710", cohort="E5", program="CSE", students=1, document_id=d))
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(LabCategory(term_id="202710", course_code="EECE 901L", category="optional", document_id=d))
    with pytest.raises(IntegrityError), transaction() as s:
        s.add(OtherDemand(term_id="202710", course_code="EECE 901", document_id=d))  # demand needs dept + students


def test_planning_endpoint(client):
    add_term()
    d = upload()
    assert client.post(f"/api/db/documents/{d}/import").json()["saved"]["projection"] == 12
    r = client.get("/api/db/terms/202710/core-plan-check")
    assert r.status_code == 200 and len(r.json()) == 24

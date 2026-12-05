"""The planning workbook in the department's REAL layout (as in the 202720 workbook), with invented numbers.

Found while building the evaluation: the reader had only been tested on an invented layout and, on the real
workbook, read the projections but no core plan and no lab lists. In the real layout "Fall" and "Spring" each
head their own block (one above the other), lab labels are stacked in one column with each list to the right,
and "Courses ONLY to other Dep" leaves E1 empty and names departments next to the courses."""

from __future__ import annotations

from collections import defaultdict

from db.readers.planning_workbook import read
from tests.db_helpers import make_xlsx
from tests.test_db_planning import grid

REAL_LAYOUT = {
    "A1": "Invented 2027 Projection", "I2": "Core courses + Labs",
    "B4": "Fall Projection", "I4": "Fall",
    "C5": "CSE", "D5": "CCE", "E5": "ECE", "F5": "Total",
    "I5": "CCE", "J5": "CSE", "K5": "ECE", "L5": "Same CR offered to other Dep", "M5": "Courses ONLY to other Dep",
    "B6": "E1", "C6": 10, "D6": 20, "E6": 30, "F6": 60, "H6": "E1", "I6": "901", "J6": "902, feaa 900", "K6": "901",
    "L6": "901 Chem",
    "B7": "E2", "C7": 11, "D7": 21, "E7": 31, "F7": 63, "H7": "E2", "I7": "921 , 921L , 922", "J7": "923", "K7": "921",
    "M7": "931 Chem& Civil / 932 Mech / 932L Mech",
    "B8": "E3", "C8": 12, "D8": 22, "E8": 32, "H8": "E3", "I8": "941, INDE 951", "J8": "942", "K8": "INDE 951",
    "B9": "E4", "C9": 13, "D9": 23, "E9": 33, "H9": "E4", "I9": "961", "J9": "961L , 961", "K9": "961",
    "B13": "Fall regis so far", "I13": "Spring",
    "C14": "CSE", "D14": "CCE", "E14": "ECE", "I14": "CCE", "J14": "CSE", "K14": "ECE",
    "B15": "E1", "C15": 9, "H15": "E1", "I15": "903, 904", "J15": "903", "K15": "903 , 904",
    "B16": "E2", "C16": 8, "H16": "E2", "I16": "924, 924L", "J16": "925", "K16": "924",
    "D29": "Core Lab", "G29": "EECE 921L, 924L",
    "D30": "CCE Restricted Lab", "G30": "EECE 971L, 972L",
    "D31": "Elective Lab", "G31": "EECE 971L, 973L",
}


def test_the_real_layout_reads_every_block():
    p = read(make_xlsx(grid(REAL_LAYOUT), sheet="Projection"), "spring")
    plan = defaultdict(list)
    for x in p["core_plan"]:
        plan[(x["season"], x["cohort"], x["program"])].append(x["course_code"])
    # both season blocks, one above the other
    assert plan[("fall", "E2", "CCE")] == ["EECE 921", "EECE 921L", "EECE 922"]
    assert plan[("fall", "E1", "CSE")] == ["EECE 902", "FEAA 900"]
    assert plan[("spring", "E1", "ECE")] == ["EECE 903", "EECE 904"]
    assert plan[("spring", "E2", "CCE")] == ["EECE 924", "EECE 924L"]
    assert len(plan) == 18                                   # 4 fall cohorts + 2 spring cohorts, x 3 programs
    # lab lists beside stacked labels
    labs = defaultdict(list)
    for x in p["lab_category"]:
        labs[x["category"]].append(x["course_code"])
    assert labs == {"core": ["EECE 921L", "EECE 924L"], "restricted_CCE": ["EECE 971L", "EECE 972L"],
                    "elective": ["EECE 971L", "EECE 973L"]}
    # courses only for other departments: E1 empty, departments kept as a note
    only = {o["course_code"]: o["note"] for o in p["other_demand"] if o.get("only_other_dept")}
    assert only == {"EECE 931": "offered only to other departments (Chem& Civil)",
                    "EECE 932": "offered only to other departments (Mech)",
                    "EECE 932L": "offered only to other departments (Mech)"}
    assert p["problems"] == [] and len(p["projection"]) == 12

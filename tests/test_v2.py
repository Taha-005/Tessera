"""Release 2 core: multi-meeting sections, shared lectures, TA parts, cross-listing, importer.
Each concept: one test where it holds, one broken on purpose. Run: python -m pytest -q tests"""

import copy
from pathlib import Path

import pytest

from agent.explain import change_options, facts
from core.checker import check
from core.input_check import check_term
from core.registrar import display_names, import_registrar
from core.solve import solve
from core.term import TimeOption, load_term
from tests.test_core import con

LAB = {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165, "starts": ["11:00", "14:00"]}
TERM2 = {
    "term": "v2 test term",
    "slot_kinds": {
        "MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00", "10:00"]},
        "TR": {"day_patterns": ["TR"], "minutes": 75, "starts": ["08:00", "09:30"]},
        "LAB": LAB,
    },
    "instructors": ["p", "q", "r", "s"],
    "courses": [
        {"id": "L", "components": [
            {"kind": "lecture", "slot_kinds": ["MWF", "TR"], "groups": [["L-1", "L-2"], ["L-3"]]},
            {"kind": "lab", "slot_kinds": ["LAB"]}],
         "sections": [{"id": "L-1", "instructor": "p"}, {"id": "L-2", "instructor": "p"},
                      {"id": "L-3", "instructor": "q"}]},
        {"id": "M", "components": [{"kind": "lecture", "slot_kinds": ["MWF", "TR"]}],
         "sections": [{"id": "M-1", "instructor": "r"}]},
        {"id": "X4", "also": ["X6"], "components": [{"kind": "lecture", "slot_kinds": ["MWF", "TR"]}],
         "sections": [{"id": "X4-1", "instructor": "s"}]},
    ],
}


def t2(**changes):
    t = copy.deepcopy(TERM2)
    for k, v in changes.items():
        t[k] = v
    return t


def run2(cs, term=None):
    return solve(copy.deepcopy(term or TERM2), cs, time_limit=10)


def rows(res):
    return {r["meeting"]: r for r in res["timetable"]}


# ------------------------------------------------------------- structure and input check

def test_v2_term_builds_meetings():
    term = load_term(copy.deepcopy(TERM2))
    lect = [m for m in term.meetings if m.component == "lecture" and m.course == "L"]
    assert [m.sections for m in lect] == [["L-1", "L-2"], ["L-3"]]  # one shared lecture for 1-2
    labs = [m for m in term.meetings if m.component == "lab"]
    assert len(labs) == 3 and all(m.instructor is None for m in labs)  # labs are TA parts
    assert len(term.section("L-1").meetings) == 2 and check_term(copy.deepcopy(TERM2)) == []


@pytest.mark.parametrize("mutate, expected", [
    (lambda t: t["courses"][0]["components"][0].update(groups=[["L-1"], ["L-3"]]), "exactly one group"),
    (lambda t: t["courses"][0]["sections"][1].update(instructor="q"), "different instructors"),
    (lambda t: t["courses"][0]["sections"][0].update(parts=["seminar"]), "unknown part"),
    (lambda t: t["courses"][0]["sections"][0].update(teachers={"lab": "nobody"}), "not in instructor list"),
    (lambda t: t["courses"][1].update(also=["X4"]), "listed twice"),
    (lambda t: t["courses"][0]["components"][1].update(slot_kinds=["NOPE"]), "unknown slot kind"),
])
def test_v2_bad_structure_is_rejected(mutate, expected):
    t = copy.deepcopy(TERM2)
    mutate(t)
    assert any(expected in e for e in check_term(t)), check_term(t)


# ------------------------------------------------------------- multi-meeting sections

def test_multi_meeting_section_holds():
    res = run2([])
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    assert len(res["timetable"]) == 2 + 3 + 1 + 1  # 2 L lectures, 3 L labs, M, X4


def test_section_parts_that_must_overlap_are_impossible():
    t = t2(slot_kinds={"A": {"day_patterns": ["M"], "minutes": 50, "starts": ["11:00"]},
                       "B": {"day_patterns": ["M"], "minutes": 165, "starts": ["11:00"]}})
    t["courses"] = [{"id": "Z", "components": [{"kind": "lecture", "slot_kinds": ["A"]},
                                               {"kind": "lab", "slot_kinds": ["B"]}],
                     "sections": [{"id": "Z-1", "instructor": "p"}]}]
    res = run2([], t)
    assert res["status"] == "NO_SOLUTION" and "built-in" in res["conflict_note"]


def test_checker_catches_overlapping_parts_of_one_section():
    term = load_term(copy.deepcopy(TERM2))
    tt = {m.id: TimeOption("M" if m.component == "lab" else "MWF", 660, 825) for m in term.meetings}
    assert any("section L-1 has" in p for p in check(term, [], tt)["problems"])


# ------------------------------------------------------------- shared lecture

def test_shared_lecture_counts_once_for_the_teacher():
    # p: TR only and from 09:30 -> ONE slot. p's two sections share one lecture -> fits.
    cs = [con("D", "instructor_days", instructor_id="p", allowed_patterns=["TR"]),
          con("W", "instructor_time_window", instructor_id="p", earliest="09:30")]
    res = run2(cs)
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    shared = [r for r in res["timetable"] if r["sections"] == ["L-1", "L-2"]]
    assert len(shared) == 1 and shared[0]["time"] == "TR 09:30-10:45"


def test_without_sharing_the_same_rules_are_impossible():
    t = copy.deepcopy(TERM2)
    del t["courses"][0]["components"][0]["groups"]  # each section its own lecture
    cs = [con("D", "instructor_days", instructor_id="p", allowed_patterns=["TR"]),
          con("W", "instructor_time_window", instructor_id="p", earliest="09:30")]
    res = run2(cs, t)
    assert res["status"] == "NO_SOLUTION" and {c["id"] for c in res["conflict"]} == {"D", "W"}


# ------------------------------------------------------------- TA parts and stated teachers

def _one_lab_slot(t):
    t["slot_kinds"]["LAB"] = {"day_patterns": ["M"], "minutes": 165, "starts": ["11:00"]}
    return t


def test_ta_labs_may_run_in_parallel():
    res = run2([], _one_lab_slot(copy.deepcopy(TERM2)))  # all 3 labs at Monday 11:00
    assert res["status"] == "SOLVED" and res["check"]["passed"]


def test_stated_lab_teacher_cannot_be_in_two_labs():
    t = _one_lab_slot(copy.deepcopy(TERM2))
    for s in t["courses"][0]["sections"][:2]:
        s["teachers"] = {"lab": "r"}
    res = run2([], t)
    assert res["status"] == "NO_SOLUTION" and "built-in" in res["conflict_note"]


def test_instructor_rules_do_not_touch_ta_parts():
    cs = [con("D", "instructor_days", instructor_id="q", allowed_patterns=["MWF"])]
    res = run2(cs, _one_lab_slot(copy.deepcopy(TERM2)))  # q's section L-3 has its lab on M only: fine
    assert res["status"] == "SOLVED" and rows(res)["L-3 lab"]["days"] == "M"


# ------------------------------------------------------------- course_days: lecture by default

def test_course_days_applies_to_the_lecture_by_default():
    res = run2([con("K", "course_days", course_id="L", allowed_patterns=["TR"])])
    r = res["timetable"]
    assert all(x["days"] == "TR" for x in r if x["course"] == "L" and x["component"] == "lecture")
    assert res["check"]["passed"]


def test_course_days_component_targets_labs():
    res = run2([con("K", "course_days", course_id="L", allowed_patterns=["F"], component="lab")])
    assert all(x["days"] == "F" for x in res["timetable"] if x["component"] == "lab")
    term = load_term(copy.deepcopy(TERM2))
    tt = {m.id: TimeOption("T", 660, 825) if m.component == "lab" else TimeOption("MWF", 480, 530)
          for m in term.meetings}
    bad = check(term, [con("K", "course_days", course_id="L", allowed_patterns=["F"], component="lab")], tt)
    assert any(p.startswith("K:") for p in bad["problems"])


# ------------------------------------------------------------- cross-listed

def test_cross_listed_code_works_in_rules():
    res = run2([con("K", "course_days", course_id="X6", allowed_patterns=["TR"])])
    assert res["status"] == "SOLVED" and rows(res)["X4-1 lecture"]["days"] == "TR"
    assert rows(res)["X4-1 lecture"]["also"] == ["X6"]


def test_unknown_cross_listed_code_is_rejected():
    assert run2([con("K", "course_days", course_id="X7", allowed_patterns=["TR"])])["status"] == "INVALID_INPUT"


# ------------------------------------------------------------- no_clash_group across meetings

def test_no_clash_group_over_all_meetings_holds():
    res = run2([con("G", "no_clash_group", course_ids=["L", "M", "X6"])])
    assert res["status"] == "SOLVED" and res["check"]["passed"]
    assert len(res["check"]["example_schedules"]["G"]) == 5


def test_no_clash_group_broken_by_labs():
    t = _one_lab_slot(copy.deepcopy(TERM2))
    t["courses"].append({"id": "N", "components": [{"kind": "lab", "slot_kinds": ["LAB"]}],
                         "sections": [{"id": "N-1", "instructor": None}]})
    res = run2([con("G", "no_clash_group", course_ids=["L", "N"])], t)  # every lab is Monday 11:00
    assert res["status"] == "NO_SOLUTION" and "G" in {c["id"] for c in res["conflict"]}


def test_checker_sees_a_clash_in_a_lab_not_the_lecture():
    term = load_term(copy.deepcopy(TERM2))
    tt = {}
    for i, m in enumerate(term.meetings):  # lectures all apart, every lab at M 11:00, M's lecture M 11:00
        tt[m.id] = TimeOption("M", 660, 825) if m.component == "lab" else TimeOption("MWF", 480 + 60 * i, 530 + 60 * i)
    tt["M-1 lecture"] = TimeOption("MWF", 660, 710)
    rep = check(term, [con("G", "no_clash_group", course_ids=["L", "M"])], tt)
    assert not rep["passed"] and any(p.startswith("G:") for p in rep["problems"])


# ------------------------------------------------------------- explainer

def test_reassignment_moves_a_shared_lecture_as_one():
    t = copy.deepcopy(TERM2)
    cs = [con("W", "instructor_time_window", instructor_id="p", earliest="11:00")]  # no lecture slot for p
    res = run2(cs, t)
    assert res["status"] == "NO_SOLUTION"
    opts = change_options(t, cs, res["conflict"], time_limit=10)
    assert opts and opts[0]["sections"] == ["L-1", "L-2"] and opts[0]["to"] == "q"
    assert "share one lecture" in opts[0]["meaning"]
    assert "has 1 meetings to teach (2 sections" in facts(t, res["conflict"])[0]


# ------------------------------------------------------------- importer (made-up export, no real data)

CSV = """term,crn,course,section,title,schedule_type,instructors,primary_instructor,days,start,end,building,room
Fall X,1,EECE 330,1,Data,Multiple Sessions,"Kab, K;Ta, T","Kab, K",TR,0930,1045,B,1
Fall X,1,EECE 330,1,Data,Multiple Sessions,"Kab, K;Ta, T","Kab, K",M,1400,1645,B,9
Fall X,2,EECE 330,2,Data,Multiple Sessions,"Kab, K","Kab, K",TR,0930,1045,C,2
Fall X,2,EECE 330,2,Data,Multiple Sessions,"Kab, K","Kab, K",W,1400,1645,B,9
Fall X,3,EECE 210,1,Circ,Multiple Sessions,"Che, A","Che, A",M,0800,0850,B,5
Fall X,3,EECE 210,1,Circ,Multiple Sessions,"Che, A","Che, A",WF,0800,0850,B,6
Fall X,4,EECE 440,1,Adv,Lecture,"Kab, K","Kab, K",MW,1700,1815,B,7
Fall X,5,EECE 640,1,Adv,Lecture,"Kab, K","Kab, K",MW,1700,1815,B,7
Fall X,6,EECE 799,1,Thesis,Thesis,"Che, A","Che, A",,,,,
Fall X,7,EECE 320,1,Sig,Lecture,"Che, B","Che, B",TR,1100,1215,B,3
"""


def test_import_builds_structure_from_an_export():
    term, rep = import_registrar(CSV)
    assert check_term(term) == [] and rep["skipped_no_time"] == ["EECE 799"]
    c = {x["id"]: x for x in term["courses"]}
    assert set(c) == {"EECE 330", "EECE 210", "EECE 440", "EECE 320"}
    assert c["EECE 440"]["also"] == ["EECE 640"]  # cross-listed: one course, two codes
    lect, lab = c["EECE 330"]["components"]
    assert lect["groups"] == [["EECE 330-1", "EECE 330-2"]] and lab["teacher"] == "ta"  # shared, room ignored
    assert rep["shared_lecture_groups"]["same_room_rule"] == 0  # the room rule would have missed it
    assert lab["starts"] == lab["last_starts"] and lab["starts"]  # labs default to last year's start times
    assert "starts" not in lect  # lectures keep the full grid
    assert [x["slot_kinds"] for x in c["EECE 210"]["components"]] == [["lecture_MWF", "lecture_TR"]]  # M+WF -> MWF
    assert "MW_75min" in term["slot_kinds"] and "day_165min" in term["slot_kinds"]
    assert {s["instructor"] for s in c["EECE 210"]["sections"]} == {"Che A."}  # two Che -> initials
    assert solve(term, [], time_limit=10)["check"]["passed"]


def test_import_rejects_a_file_that_is_not_an_export():
    with pytest.raises(ValueError):
        import_registrar("name,age\nx,1\n")


def test_display_names_add_initials_only_for_duplicates():
    d = display_names([("Rizzo", "Ali"), ("Rizzo", "Hassan"), ("Nassar", "Karim")])
    assert d[("Rizzo", "Ali")] == "Rizzo A." and d[("Nassar", "Karim")] == "Nassar"


# ------------------------------------------------------------- real term (local only)

REAL = Path(__file__).resolve().parent.parent / "data" / "real" / "eece_fall_2026-27.csv"


@pytest.mark.skipif(not REAL.exists(), reason="real data is local only (data/real is never committed)")
def test_real_fall_term_without_times_solves():
    term, rep = import_registrar(REAL.read_text(encoding="utf-8-sig"))
    assert check_term(term) == [] and rep["sections"] > 100
    res = solve(term, [], time_limit=60)
    assert res["status"] in ("SOLVED", "SOLVED_TIME_LIMIT") and res["check"]["passed"]


GROUPS = REAL.parent / "no_clash_groups.csv"


@pytest.mark.skipif(not GROUPS.exists(), reason="real data is local only")
def test_real_fall_term_with_confirmed_take_together_groups():
    from scripts.real_term import read_groups
    term, _ = import_registrar(REAL.read_text(encoding="utf-8-sig"))
    known = {c["id"] for c in term["courses"]} | {x for c in term["courses"] for x in c.get("also", [])}
    confirmed, _proposed, _notes = read_groups(GROUPS, "fall", known, "every_section")
    assert confirmed
    res = solve(term, confirmed, time_limit=60)
    assert res["status"] in ("SOLVED", "SOLVED_TIME_LIMIT") and res["check"]["passed"]


def test_same_person_spelled_two_ways_is_one_person():
    d = display_names([("Abou Samra", "Ibrahim"), ("Abou-Samra", "Ibrahim"), ("Kassab", "Ali I"),
                       ("Kassab", "Ali"), ("Kassab", "Kassab")])
    assert d[("Abou Samra", "Ibrahim")] == d[("Abou-Samra", "Ibrahim")] == "Abou Samra"
    assert d[("Kassab", "Ali I")] == d[("Kassab", "Ali")] == "Kassab A."  # same person
    assert d[("Kassab", "Kassab")] == "Kassab K."                         # a different person

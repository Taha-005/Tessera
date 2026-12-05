"""Spring realism: per-part allowed starts, labs spread over the days, soft teaching caps."""

from collections import Counter

from core.planning import cap_note, teach_caps
from core.solve import solve
from core.term import load_term

KINDS = {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00", "10:00", "11:00"]},
         "lab": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 105, "starts": ["14:00", "17:00"]}}


def course(n_sec, lab_starts=None, pool=None, last_year=None, caps=None):
    lab = {"kind": "lab", "name": "lab", "slot_kinds": ["lab"], "teacher": "ta"}
    if lab_starts is not None:
        lab["starts"] = lab_starts
    c = {"id": "EECE 230", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["MWF"]}, lab],
         "sections": [{"id": f"EECE 230-{k}"} for k in range(1, n_sec + 1)], "pool": pool or ["A", "B"]}
    if last_year:
        c["last_year"] = last_year
    if caps:
        c["caps"] = caps
    return c


def term(c):
    return {"term": "t", "slot_kinds": KINDS, "instructors": c["pool"], "courses": [c]}


def test_part_starts_narrow_the_options():
    t = load_term(term(course(1, lab_starts=["14:00"])))
    lab = next(m for m in t.meetings if m.component == "lab")
    assert {o.start for o in lab.options} == {14 * 60} and len(lab.options) == 5
    t = load_term(term(course(1)))  # no starts = the full grid
    assert len(next(m for m in t.meetings if m.component == "lab").options) == 10


def test_labs_spread_over_the_days():
    res = solve(term(course(4, lab_starts=["14:00"], pool=["A", "B", "C", "D"])), [], time_limit=10)
    days = Counter(r["time"].split()[0] for r in res["timetable"] if r["part"] == "lab")
    assert max(days.values()) == 1 and res["day_gap"] == 1  # 4 labs over 5 days: 1,1,1,1,0
    assert all(r["time"].split()[1].startswith("14:00") for r in res["timetable"] if r["part"] == "lab")


def test_caps_default_last_year_plus_one_and_note():
    c = course(4, pool=["A", "B", "N"], last_year={"A": 3, "B": 1})
    assert teach_caps(c) == {"A": 4, "B": 2, "N": 1}
    assert cap_note(c) is None
    c = course(10, pool=["A", "B"], last_year={"A": 3, "B": 4})
    assert cap_note(c) == "caps cover 9 of 10 sections: raise someone's cap or add a teacher"
    assert teach_caps({**c, "caps": {"A": 6}}) == {"A": 6, "B": 5}


def test_solver_keeps_everyone_under_their_cap():
    c = course(4, pool=["A", "B"], last_year={"A": 3, "B": 1}, caps={"A": 2})
    res = solve(term(c), [], time_limit=10)
    who = Counter(r["instructor"] for r in res["timetable"] if r["part"] == "lecture")
    assert who == {"A": 2, "B": 2} and res["over_cap"] == 0


def test_professor_lectures_stay_on_one_day_pattern():
    kinds = {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00"]},
             "TR": {"day_patterns": ["TR"], "minutes": 75, "starts": ["08:00"]}}
    c = {"id": "EECE 310", "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["MWF", "TR"]}],
         "sections": [{"id": "EECE 310-1", "instructor": "A"}, {"id": "EECE 310-2", "instructor": "A"}]}
    t = {"term": "t", "slot_kinds": kinds, "instructors": ["A"], "courses": [c]}
    res = solve(t, [], time_limit=10)
    assert res["mixed_days"] == [] and {r["days"] for r in res["timetable"]} == {"MWF"}

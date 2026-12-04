"""Core-course planning: students per course, sections needed, rebuild, cohort rules, API flow."""

import math

from fastapi.testclient import TestClient

from api.main import create_app
from core import planning as P
from core.registrar import import_registrar
from core.solve import solve

PLAN = {
    "programs": ["CSE", "CCE", "ECE"], "cohorts": ["E1", "E2"],
    "projections": {"E1": {"CSE": 68, "CCE": 120, "ECE": 52}, "E2": {"CSE": 54, "CCE": 139, "ECE": 63}},
    "core_plan": {"CCE E2": ["EECE 321", "EECE 321L"], "ECE E2": ["321", "321L"], "CSE E2": ["EECE 321", "EECE 321L"],
                  "CCE E1": ["EECE 230", "FEAA 200"], "CSE E1": ["EECE 330"]},
    "other_demand": {"EECE 210": {"INDE": 120, "MECH": 170}},
    "outside": ["FEAA 200"],
}


def course(cid, parts, seats, n=1):
    return {"id": cid, "seats": seats, "components": [{"kind": p.split()[0], "name": p, "slot_kinds": ["lecture_MWF"],
                                                        "teacher": "section"} for p in parts],
            "sections": [{"id": f"{cid}-{k}"} for k in range(1, n + 1)]}


def test_students_321L_example():
    n, why = P.students(PLAN, "EECE 321L")
    assert n == 139 + 63 + 54 == 256
    assert len(why) == 3


def test_other_departments_and_outside():
    assert P.students(PLAN, "EECE 210")[0] == 290
    assert P.students(PLAN, "FEAA 200")[0] == 120  # counted, but never scheduled by us


def test_needed_per_part_and_shared_lecture():
    c = course("EECE 230", ["lecture", "lab"], {"lecture": 36, "lab": 18})  # a section = its 18-seat lab
    need = P.needed(c, 290)
    # 290/36 -> 9 lectures, but 17 sections in 9 pairs leaves one alone: as in past terms the last
    # group takes 3 sections instead (8 lectures: 2,2,2,2,2,2,2,3)
    assert need == {"section": 17, "lecture": 8, "lab": 17}
    r = P.rebuild(c, need)
    assert len(r["sections"]) == 17
    groups = r["components"][0]["groups"]
    assert [len(g) for g in groups] == [2] * 7 + [3]
    assert P.current(r) == need


def test_missing_seats_and_override():
    c = course("INDE 301", ["lecture"], {})
    assert "missing" in P.needed(c, 54)
    c["seats"] = {"lecture": 40}
    assert P.counts(c, 54) == {"lecture": 2, "section": 2}
    c["plan_override"] = {"lecture": 3}
    assert P.counts(c, 54) == {"lecture": 3, "section": 3}


def test_cohort_rules_merge_same_sets_and_skip_singles():
    rules, notes = P.cohort_rules(PLAN, {"EECE 321", "EECE 321L", "EECE 230", "EECE 330"})
    soft = rules.pop()
    assert soft["type"] == "cohort_overlap" and not soft["hard"]
    assert {c["id"]: c["students"] for c in soft["params"]["cohorts"]} == {"CCE E2": 139, "ECE E2": 63, "CSE E2": 54}
    assert len(rules) == 1
    assert rules[0]["params"]["course_ids"] == ["EECE 321", "EECE 321L"]
    assert rules[0]["params"]["mode"] == "every_section"
    assert "CCE E2" in rules[0]["source"] and "ECE E2" in rules[0]["source"]
    assert any("FEAA 200" in n and "outside" in n for n in notes)
    assert any(n.startswith("CSE E1") for n in notes)


def test_cohort_report_finds_combinations():
    term = {"term": "t", "slot_kinds": {"lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50,
                                                        "starts": ["08:00", "09:00"]}},
            "instructors": [], "courses": [course("EECE 321", ["lecture"], {}, 2), course("EECE 321L", ["lecture"], {}, 2)]}
    rules, _ = P.cohort_rules(PLAN, {"EECE 321", "EECE 321L"})
    for i, r in enumerate(rules):
        r["id"] = f"K{i}"
    res = solve(term, rules, time_limit=10)
    assert res["status"].startswith("SOLVED") and res["check"]["passed"]
    rep = {r["cohort"]: r for r in P.cohort_report(res["timetable"], PLAN, {"EECE 321", "EECE 321L"})}
    assert rep["CCE E2"]["ok"] and not rep["CCE E2"]["sections_without_combination"]


CSV = """term,crn,course,section,title,schedule_type,seat_cap,instructors,primary_instructor,days,start,end,building,room
S,1,EECE 230,1,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,1,EECE 230,1,Circ,Multiple Sessions,18,"Che, A","Che, A",M,1400,1645,B,9
S,2,EECE 230,2,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,2,EECE 230,2,Circ,Multiple Sessions,18,"Che, A","Che, A",T,1400,1645,B,9
"""


def test_import_reads_seat_caps():
    raw, _ = import_registrar(CSV, pools=True)
    assert raw["courses"][0]["seats"] == {"section": 18, "lecture": 36, "lab": 18}


def test_api_plan_apply_and_rules(tmp_path):
    cl = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    assert cl.post("/api/import/registrar", json={"csv": CSV}).status_code == 200
    assert cl.put("/api/planning", json={**PLAN, "core_plan": {"CCE E1": ["230", "INDE 301"]},
                                         "other_demand": {"EECE 230": {"INDE": 120}}}).status_code == 200
    ws = cl.post("/api/planning/add-course", json={"id": "INDE 301"}).json()
    assert ws["plan_counts"]["INDE 301"]["need"] == {"missing": ["lecture"]}
    assert ws["plan_counts"]["EECE 230"]["students"] == 120 + 120  # CCE E1 + INDE
    ws = cl.post("/api/planning/apply", json={}).json()
    c = next(c for c in ws["courses"] if c["id"] == "EECE 230")
    assert len(c["sections"]) == 14  # 240 / 18
    ws = cl.post("/api/planning/cohort-rules").json()
    plan_rules = [r for r in ws["rules"] if r["origin"] == "plan" and r["type"] == "no_clash_group"]
    assert len(plan_rules) == 1 and plan_rules[0]["status"] == "approved"
    assert plan_rules[0]["params"]["course_ids"] == ["EECE 230", "INDE 301"]


# ------------------------------------------------------------------ soft cohort overlaps

SLOTS = {"lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00"]}}


def soft_term(n_x, n_y):
    return {"term": "t", "slot_kinds": SLOTS, "instructors": [],
            "courses": [course("EECE 311", ["lecture"], {}, n_x), course("EECE 340", ["lecture"], {}, n_y)]}


def overlap_rule(students=100):
    return {"id": "O1", "type": "cohort_overlap", "hard": False, "weight": 1,
            "params": {"cohorts": [{"id": "CCE E2", "students": students, "course_ids": ["EECE 311", "EECE 340"]}]}}


def test_overlap_weight_formula_sums_cohorts():
    from core.term import load_term
    from core.translate import overlap_weights
    rule = overlap_rule(120)
    rule["params"]["cohorts"].append({"id": "ECE E2", "students": 60, "course_ids": ["EECE 311", "EECE 340"]})
    w = overlap_weights(load_term(soft_term(2, 3)), rule)
    assert set(w.values()) == {round((120 + 60) / (2 * 3) * 10)}  # 30 expected students -> 300


def test_soft_rule_removes_an_avoidable_overlap():
    # 1 + 1 sections, 2 start times: without the rule nothing stops them sharing a time.
    term = soft_term(1, 1)
    res = solve(term, [overlap_rule()], time_limit=10)
    assert res["status"] == "SOLVED" and res["cohort_overlap"]["pairs"] == 0
    plan = {"projections": {"E2": {"CCE": 100}}, "core_plan": {"CCE E2": ["EECE 311", "EECE 340"]}}
    rep = P.cohort_report(res["timetable"], plan, {"EECE 311", "EECE 340"})
    assert rep[0]["overlaps"] == 0


def test_unavoidable_overlap_stays_and_is_reported():
    # 2 start times; one teacher has both 340 sections, so they take both times and 311-1 must meet one.
    term = soft_term(1, 2)
    term["instructors"] = ["Kab"]
    for s in term["courses"][1]["sections"]:
        s["instructor"] = "Kab"
    res = solve(term, [overlap_rule()], time_limit=10)
    assert res["status"] == "SOLVED"
    assert res["cohort_overlap"] == {"pairs": 1, "cost": 50.0}  # 100 / (1*2)
    plan = {"projections": {"E2": {"CCE": 100}}, "core_plan": {"CCE E2": ["EECE 311", "EECE 340"]}}
    rep = P.cohort_report(res["timetable"], plan, {"EECE 311", "EECE 340"})[0]
    assert rep["overlaps"] == 1 and rep["overlap_cost"] == 50.0 and rep["ok"]


def test_apart_probe_makes_it_impossible():
    term = {"term": "t", "slot_kinds": {"k": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00"]}},
            "instructors": [], "courses": [course("EECE 311", ["lecture"], {}, 1), course("EECE 340", ["lecture"], {}, 1)]}
    term["courses"][0]["components"][0]["slot_kinds"] = term["courses"][1]["components"][0]["slot_kinds"] = ["k"]
    rule = overlap_rule()
    rule["params"]["apart"] = [["EECE 311-1", "EECE 340-1"]]
    assert solve(term, [rule], time_limit=10)["status"] == "NO_SOLUTION"


def test_preferences_first_keeps_overlap_rule_soft():
    from core.solve import solve_preferences_first
    res = solve_preferences_first(soft_term(2, 2), [overlap_rule()], time_limit=10)
    assert res["status"] == "SOLVED" and "O1" not in res["preferences_tried_as_hard"]


# ------------------------------------------------------------------ take rates


def test_suggested_rate_only_on_our_cohorts():
    c = {"id": "EECE 321L", "last_enrolled": 200}
    assert P.suggested_rate(PLAN, c) == round(200 / 256, 2)
    c210 = {"id": "EECE 210", "last_enrolled": 330}   # 290 from other departments, no cohort
    assert P.suggested_rate(PLAN, c210) is None
    plan = {**PLAN, "core_plan": {**PLAN["core_plan"], "CCE E1": ["EECE 210"]}}  # 120 ours + 290 other
    assert P.suggested_rate(plan, c210) == round((330 - 290) / 120, 2)
    assert P.suggested_rate(plan, {**c210, "last_enrolled": 250}) is None      # nothing left after others
    assert P.suggested_rate(PLAN, {"id": "EECE 321L", "last_enrolled": 400}) == 1.0  # capped
    assert P.suggested_rate(PLAN, {"id": "EECE 321L"}) is None                  # no enrollment data


def test_take_rates_are_off_for_now(monkeypatch):
    c = {"id": "EECE 311", "take_rate": 0.5, "components": [], "sections": []}
    plan = {**P.empty_plan(), "projections": {"E2": {"CCE": 100}}, "core_plan": {"CCE E2": ["EECE 311"]}}
    assert P.effective_students(plan, c) == 100  # a chosen rate is ignored while TAKE_RATES is False


def test_rate_choice_changes_sections_not_by_default(monkeypatch):
    monkeypatch.setattr(P, "TAKE_RATES", True)  # the rate code is kept for later
    c = course("EECE 321L", ["lab"], {"section": 16, "lab": 16})
    c["last_enrolled"] = 200
    assert P.effective_students(PLAN, c) == 256                     # default: not applied
    c["take_rate"] = "suggested"
    assert P.effective_students(PLAN, c) == math.ceil(256 * 0.78)  # 200 -> 13 sections like last year
    assert P.counts(c, P.effective_students(PLAN, c))["section"] == 13
    c["take_rate"] = 0.5
    assert P.effective_students(PLAN, c) == 128


def test_import_reads_enrollment():
    csv = CSV.replace("seat_cap,", "seat_cap,seats_left,").replace(",18,", ",18,3,")
    raw, _ = import_registrar(csv, pools=True)
    assert raw["courses"][0]["last_enrolled"] == 2 * (18 - 3)


# ------------------------------------------------------------------ normal / max seats, borderline


def lect(cid, seats=30, n=1):
    return course(cid, ["lecture"], {"section": seats, "lecture": seats}, n)


def test_max_seat_defaults():
    assert P.max_seats(lect("EECE 340")) == {"lecture": 33}
    c = course("EECE 230", ["lecture", "lab"], {"lecture": 36, "lab": 18})
    c["components"][1]["kind"] = "lab"
    assert P.max_seats(c) == {"lecture": 40, "lab": 18}
    c["max_seats"] = {"lab": 20}
    assert P.max_seats(c)["lab"] == 20


def test_clear_case_no_question():
    c = lect("EECE 340")
    assert P.borderline(c, 140) == []          # 5 sections; 4 x 33 = 132 < 140
    assert P.needed(c, 140)["section"] == 5


def test_counts_use_max_room_capacity_so_no_fewer_question():
    c = lect("EECE 340")                     # 30 seats, max 33
    assert P.borderline(c, 121) == []          # counts already use max: nothing to ask
    assert P.needed(c, 121)["section"] == 4    # 121 / 33 -> 4 (not 121 / 30 -> 5)
    assert P.needed(c, 132)["section"] == 4 and P.needed(c, 133)["section"] == 5


def test_count_from_max_is_warned_as_overflow():
    c = lect("EECE 340")
    assert P.counts(c, 121) == {"lecture": 4, "section": 4}
    built = P.rebuild(c, P.counts(c, 121))
    assert P.overflow(built, 121, P.current(built))                     # 4 x 30 < 121: uses overflow seats
    assert P.overflow(lect("EECE 340"), 121, {"section": 5, "lecture": 5}) == []


def test_lab_never_borderline():
    c = course("EECE 321L", ["lab"], {"section": 16, "lab": 16})
    c["components"][0]["kind"] = "lab"
    assert P.borderline(c, 49) == []                 # 4 labs; 3 x 16 = 48 < 49 anyway, and labs never overflow
    assert P.borderline(c, 33) == [] and P.needed(c, 33)["lab"] == 3


def test_shared_lecture_counts_from_max_and_labs_from_seats():
    c = course("EECE 230", ["lecture", "lab"], {"lecture": 36, "lab": 18})
    c["components"][1]["kind"] = "lab"
    assert P.borderline(c, 290) == []                    # 290 / 40 -> 8 lectures directly
    assert P.needed(c, 290)["section"] == 17 and P.needed(c, 290)["lecture"] == 8
    assert P.needed(c, 200)["lecture"] == 5              # 200 / 40
    c["max_seats"] = {"lecture": 36}                     # max = normal: 200 / 36 -> 6
    assert P.needed(c, 200)["lecture"] == 6 and P.needed(c, 200)["section"] == 12


def test_cohort_schedule_most_compact_first():
    tt = [  # 311-1 on MWF 08:00, 311-2 on TR 08:00; 340-1 MWF 09:00, 340-2 MWF 08:00 (clashes with 311-1)
        {"section": "EECE 311-1", "course": "EECE 311", "days": "MWF", "start": 480, "end": 530},
        {"section": "EECE 311-2", "course": "EECE 311", "days": "TR", "start": 480, "end": 555},
        {"section": "EECE 340-1", "course": "EECE 340", "days": "MWF", "start": 540, "end": 590},
        {"section": "EECE 340-2", "course": "EECE 340", "days": "MWF", "start": 480, "end": 530}]
    plan = {"projections": {"E2": {"CCE": 100}}, "core_plan": {"CCE E2": ["EECE 311", "EECE 340"]}}
    out = P.cohort_schedules(tt, plan, {"EECE 311", "EECE 340"}, "CCE E2")
    assert out["combinations"] == 3
    assert out["schedules"][0]["sections"] == ["EECE 311-1", "EECE 340-1"]   # 3 days beats 5 days
    assert out["schedules"][0]["days"] == 3 and out["overlaps"] == [{"a": "EECE 311-1", "b": "EECE 340-2", "students": 25.0}]


def test_cohort_schedule_with_a_given_section():
    tt = [{"section": "EECE 311-1", "course": "EECE 311", "days": "MWF", "start": 480, "end": 530},
          {"section": "EECE 311-2", "course": "EECE 311", "days": "TR", "start": 480, "end": 555},
          {"section": "EECE 340-1", "course": "EECE 340", "days": "TR", "start": 480, "end": 555}]
    plan = {"projections": {"E2": {"CCE": 100}}, "core_plan": {"CCE E2": ["EECE 311", "EECE 340"]}}
    got = P.cohort_schedules(tt, plan, {"EECE 311", "EECE 340"}, "CCE E2", contains="EECE 311-1")
    assert got["schedules"][0]["sections"] == ["EECE 311-1", "EECE 340-1"]
    assert P.cohort_schedules(tt, plan, {"EECE 311", "EECE 340"}, "CCE E2", contains="EECE 311-2")["schedules"] == []


def test_even_split_keeps_pairs_and_330_style_triples():
    c = course("EECE 330", ["lecture", "lab"], {"section": 18, "lecture": 54, "lab": 18})
    assert P.needed(c, 68) == {"section": 4, "lecture": 2, "lab": 4}          # 2+2, nobody alone
    assert [len(g) for g in P.rebuild(c, P.needed(c, 68))["components"][0]["groups"]] == [2, 2]


def test_evening_1h45_is_recitation_afternoon_is_lab():
    from core.registrar import _kind
    assert _kind("Multiple Sessions", "M", 105, False, "17:00") == "recitation"
    assert _kind("Multiple Sessions", "M", 105, False, "14:00") == "lab"
    assert _kind("Multiple Sessions", "M", 165, False, "17:00") == "lab"


CSV_210 = """term,crn,course,section,title,schedule_type,seat_cap,instructors,primary_instructor,days,start,end,building,room
S,1,EECE 210,1,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,1,EECE 210,1,Circ,Multiple Sessions,18,"Che, A","Che, A",M,1700,1845,B,9
S,2,EECE 210,2,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,2,EECE 210,2,Circ,Multiple Sessions,18,"Che, A","Che, A",M,1700,1845,B,9
"""


def test_210_has_its_own_lecture_and_recitation_per_section():
    raw, _ = import_registrar(CSV_210, pools=True)
    c = raw["courses"][0]
    assert [p["name"] for p in c["components"]] == ["lecture", "recitation"]
    assert all("groups" not in p for p in c["components"])  # no shared lecture any more
    assert c["seats"] == {"lecture": 36, "recitation": 36}  # one section = 36 students
    assert c["last_counts"] == {"section": 2, "lecture": 1, "recitation": 1}  # last year as it was
    assert P.needed(c, 290) == {"lecture": 9, "recitation": 9, "section": 9}


def test_tick_and_untick_a_part():
    kinds = {"lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00"]},
             "day_165min": {"day_patterns": ["M", "T"], "minutes": 165, "starts": ["14:00"]},
             "day_105min": {"day_patterns": ["M", "T"], "minutes": 105, "starts": ["17:00"]}}
    c = course("EECE 340", ["lecture"], {"lecture": 33})
    c = P.set_part(c, "lab", True, kinds)
    assert c["components"][-1] == {"kind": "lab", "name": "lab", "slot_kinds": ["day_165min"], "teacher": "ta"}
    assert P.needed(c, 66) == {"missing": ["lab"]}  # seats to enter
    c["seats"]["lab"] = 18
    c = P.set_part(c, "recitation", True, kinds)
    assert c["components"][-1]["slot_kinds"] == ["day_105min"]
    c = P.set_part(c, "lab", False, kinds)
    assert [p["kind"] for p in c["components"]] == ["lecture", "recitation"] and "lab" not in c["seats"]


def test_e_classrooms_cut_labs_and_lectures_follow():
    c = {"id": "EECE 230", "components": [{"kind": "lecture", "name": "lecture"}, {"kind": "lab", "name": "lab"}],
         "seats": {"lecture": 36, "lab": 18}, "sections": []}
    assert P.needed(c, 180)["lab"] == 10
    c["e_classrooms"] = 1
    n = P.needed(c, 180)  # 7 x 18 + 1 x 40 = 166 < 180 -> 8 normal + 1 e = 9 labs
    assert n["lab"] == 9 and n["section"] == 9 and n["lecture"] == 4  # 2,2,2,3: no lecture with one lab alone
    assert P.borderline(c, 180) == []
    have = {"section": 9, "lecture": 4, "lab": 9}
    assert P.overflow(c, 180, have) == []
    assert P.overflow(c, 200, have) and "e-classroom" in P.overflow(c, 200, have)[0]
    c["components"] = c["components"][:1]
    assert P.e_count(c) == 0  # no lab: the tick does nothing


def test_solver_puts_at_most_3_e_classroom_labs_at_once():
    from collections import Counter

    from core.solve import solve
    kinds = {"lab": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 105, "starts": ["14:00"]}}

    def term(e):
        return {"term": "t", "slot_kinds": kinds, "instructors": [], "courses": [
            {"id": "EECE 231", "components": [{"kind": "lab", "name": "lab", "slot_kinds": ["lab"], "teacher": "ta"}],
             "sections": [{"id": f"EECE 231-{k}"} for k in range(1, 21)], "pool": [], "e_classrooms": e}]}
    res = solve(term(15), [], time_limit=20)  # 15 e-classroom labs, 5 days, one start: exactly 3 a day
    assert res["status"].startswith("SOLVED")
    per_day = Counter(r["days"] for r in res["timetable"] if r["e_classroom"])
    assert sum(per_day.values()) == 15 and max(per_day.values()) <= 3
    assert not solve(term(16), [], time_limit=20)["status"].startswith("SOLVED")  # 16 > 3 x 5


def test_removing_the_lab_clears_e_classrooms():
    c = {"id": "EECE 230", "components": [{"kind": "lecture", "name": "lecture"}, {"kind": "lab", "name": "lab"}],
         "seats": {"lecture": 36, "lab": 18}, "sections": [], "e_classrooms": 1}
    assert "e_classrooms" not in P.set_part(c, "lab", False, {})
    assert P.set_part(c, "recitation", True, {})["e_classrooms"] == 1


def test_a_professor_max_students_makes_sections_smaller_and_the_count_go_up():
    c = {"id": "EECE 340", "components": [{"kind": "lecture", "name": "lecture"}], "seats": {"lecture": 50},
         "sections": [], "pool": ["A", "B"], "last_year": {"A": 1}}
    assert P.needed(c, 150)["section"] == 3
    cards = {"A": {"fields": {"counts": {"EECE 340": {"max_students": 40}}}}}
    caps = P.student_caps(c, cards)
    assert caps == {"A": {"students": 40, "sections": 2}}  # no max sections: last year 1 + 1
    assert P.needed({**c, "student_caps": caps}, 150)["section"] == 4  # max 55: 150 + 2 x 15 lost = 180 -> 4
    cards["A"]["fields"]["counts"]["EECE 340"]["max"] = 1
    assert P.needed({**c, "student_caps": P.student_caps(c, cards)}, 150)["section"] == 3  # 165 / 55 -> 3
    assert P.needed({**c, "student_caps": P.student_caps(c, cards)}, 160)["section"] == 4  # 175 -> 4
    assert P.student_caps(c, {"A": {"fields": {"counts": {"EECE 340": {"max_students": 60}}}}}) == {}


def test_capped_sections_are_flagged_on_the_course():
    from api.planning import capped_note, with_student_caps
    c = {"id": "EECE 340", "components": [{"kind": "lecture", "name": "lecture"}], "seats": {"lecture": 50},
         "sections": [], "pool": ["A"], "last_year": {"A": 1}}
    ws = {"cards": {"A": {"fields": {"counts": {"EECE 340": {"max": 1, "max_students": 40}}}}}, "result": None}
    assert capped_note(ws, with_student_caps(ws, c)) == ["up to 1 section of EECE 340 capped at 40 because of A"]
    ws["result"] = {"timetable": [{"course": "EECE 340", "instructor": "A", "part": "lecture"}]}
    assert capped_note(ws, with_student_caps(ws, c)) == ["1 section of EECE 340 capped at 40 because of A"]


def test_max_students_alone_makes_no_count_rule():
    from api.cards import field_rules
    assert field_rules("A", {"counts": {"EECE 340": {"max_students": 40}}}) == []
    assert [r["type"] for _, r in field_rules("A", {"counts": {"EECE 340": {"max": 2, "max_students": 40}}})] == ["teach_count"]


def test_capped_shared_lectures_still_add_lectures():
    c = {"id": "EECE 230", "components": [{"kind": "lecture", "name": "lecture"}, {"kind": "lab", "name": "lab"}],
         "seats": {"lecture": 36, "lab": 18}, "sections": [], "pool": ["A"]}
    assert P.needed(c, 172) == {"lecture": 5, "lab": 10, "section": 10}
    capped = {**c, "student_caps": {"A": {"students": 20, "sections": 2}}}
    assert P.needed(capped, 172) == {"lecture": 6, "lab": 10, "section": 10}  # 172 + 2 x 16 = 204 -> 6 lectures


# A course with one part (labs only: 321L, 410L, 430L...): its lab count IS its section count. Found on the real
# Spring term: 321L had a lab override of 10 but kept 16 sections (the override lost to the needed sections).
def test_a_lab_only_override_sets_the_sections_too():
    c = course("EECE 321L", ["lab"], {"lab": 16})
    assert P.counts(c, 256) == {"lab": 16, "section": 16}
    c["plan_override"] = {"lab": 10}
    assert P.counts(c, 256) == {"section": 10, "lab": 10}  # fewer labs = fewer sections
    c["plan_override"] = {"section": 12}
    assert P.counts(c, 256) == {"section": 12, "lab": 12}  # either box sets both
    c["plan_override"] = {"lab": 20}
    assert P.counts(c, 256) == {"section": 20, "lab": 20}


def test_a_multi_part_override_is_unchanged():
    c = course("EECE 230", ["lecture", "lab"], {"lecture": 36, "lab": 18})
    c["plan_override"] = {"lab": 9}
    assert P.counts(c, 290)["section"] == 17  # a lab shared by sections: the lecture count still rules


def test_the_solver_gets_the_overridden_lab_count():
    from api.planning import apply_counts
    from tests.test_pools import POOLS
    lab = {**course("EECE 321L", ["lab"], {"lab": 16}, n=16), "plan_override": {"lab": 3}}
    lab["components"][0]["slot_kinds"] = ["LAB"]
    ws = {"planning": PLAN, "courses": [lab], "cards": {}}
    assert apply_counts(ws) == ["EECE 321L"] and len(ws["courses"][0]["sections"]) == 3
    res = solve({**POOLS, "courses": ws["courses"]}, [], time_limit=10)
    assert res["status"] == "SOLVED" and len({r["section"] for r in res["timetable"]}) == 3

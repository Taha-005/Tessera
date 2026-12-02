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
    c = course("EECE 210", ["lecture", "lab"], {"section": 18, "lecture": 36, "lab": 36})
    need = P.needed(c, 290)
    assert need == {"section": 17, "lecture": 9, "lab": 9}
    r = P.rebuild(c, need)
    assert len(r["sections"]) == 17
    groups = r["components"][0]["groups"]
    assert len(groups) == 9 and sorted(len(g) for g in groups) == [1] + [2] * 8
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
S,1,EECE 210,1,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,1,EECE 210,1,Circ,Multiple Sessions,18,"Che, A","Che, A",M,1400,1645,B,9
S,2,EECE 210,2,Circ,Multiple Sessions,18,"Che, A","Che, A",MWF,0800,0850,B,5
S,2,EECE 210,2,Circ,Multiple Sessions,18,"Che, A","Che, A",T,1400,1645,B,9
"""


def test_import_reads_seat_caps():
    raw, _ = import_registrar(CSV, pools=True)
    assert raw["courses"][0]["seats"] == {"section": 18, "lecture": 36, "lab": 18}


def test_api_plan_apply_and_rules(tmp_path):
    cl = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    assert cl.post("/api/import/registrar", json={"csv": CSV}).status_code == 200
    assert cl.put("/api/planning", json={**PLAN, "core_plan": {"CCE E1": ["210", "INDE 301"]}}).status_code == 200
    ws = cl.post("/api/planning/add-course", json={"id": "INDE 301"}).json()
    assert ws["plan_counts"]["INDE 301"]["need"] == {"missing": ["lecture"]}
    assert ws["plan_counts"]["EECE 210"]["students"] == 290 + 120
    ws = cl.post("/api/planning/apply", json={}).json()
    c = next(c for c in ws["courses"] if c["id"] == "EECE 210")
    assert len(c["sections"]) == 23  # 410 / 18
    ws = cl.post("/api/planning/cohort-rules").json()
    plan_rules = [r for r in ws["rules"] if r["origin"] == "plan" and r["type"] == "no_clash_group"]
    assert len(plan_rules) == 1 and plan_rules[0]["status"] == "approved"
    assert plan_rules[0]["params"]["course_ids"] == ["EECE 210", "INDE 301"]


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


def test_rate_choice_changes_sections_not_by_default():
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
    assert P.max_seats(lect("EECE 340")) == {"section": 33, "lecture": 33}
    c = course("EECE 210", ["lecture", "lab"], {"section": 18, "lecture": 36, "lab": 18})
    c["components"][1]["kind"] = "lab"
    assert P.max_seats(c) == {"section": 18, "lecture": 40, "lab": 18}
    c["max_seats"] = {"lab": 20}
    assert P.max_seats(c)["lab"] == 20


def test_clear_case_no_question():
    c = lect("EECE 340")
    assert P.borderline(c, 140) == []          # 5 sections; 4 x 33 = 132 < 140
    assert P.needed(c, 140)["section"] == 5


def test_borderline_case_asks_and_defaults_to_more():
    c = lect("EECE 340")
    q = P.borderline(c, 121)
    assert len(q) == 1 and q[0]["more"] == 5 and q[0]["fewer"] == 4
    assert q[0]["empty_if_more"] == 29 and q[0]["per_meeting_if_fewer"] == 31 and q[0]["max"] == 33
    assert q[0]["answer"] is None and P.needed(c, 121)["section"] == 5   # not answered: round up


def test_saved_answer_reused_and_overflow_warned():
    c = lect("EECE 340")
    c["borderline"] = {"lecture": "fewer"}
    want = P.counts(c, 121)
    assert want == {"lecture": 4, "section": 4}
    built = P.rebuild(c, want)
    assert P.borderline(built, 121)[0]["answer"] == "fewer"           # the answer stays with the course
    assert P.overflow(built, 121, P.current(built))                     # applied count uses overflow: warned
    assert P.overflow(lect("EECE 340"), 121, {"section": 5, "lecture": 5}) == []


def test_lab_never_borderline():
    c = course("EECE 321L", ["lab"], {"section": 16, "lab": 16})
    c["components"][0]["kind"] = "lab"
    assert P.borderline(c, 49) == []                 # 4 labs; 3 x 16 = 48 < 49 anyway, and labs never overflow
    assert P.borderline(c, 33) == [] and P.needed(c, 33)["lab"] == 3


def test_shared_lecture_asks_about_lectures_only():
    c = course("EECE 210", ["lecture", "lab"], {"section": 18, "lecture": 36, "lab": 36})
    c["components"][1]["kind"] = "lab"
    q = P.borderline(c, 290)                          # 9 lectures at 36, or 8 using overflow (max 40)
    assert [(x["part"], x["more"], x["fewer"]) for x in q] == [("lecture", 9, 8)]
    c["borderline"] = {"lecture": "fewer"}
    assert P.needed(c, 290) == {"lecture": 8, "lab": 9, "section": 17}  # labs and sections unchanged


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

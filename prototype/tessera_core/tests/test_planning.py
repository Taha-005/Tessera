"""Core-course planning: students per course, sections needed, rebuild, cohort rules, API flow."""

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
    rules[0]["id"] = "K1"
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
    plan_rules = [r for r in ws["rules"] if r["origin"] == "plan"]
    assert len(plan_rules) == 1 and plan_rules[0]["status"] == "approved"
    assert plan_rules[0]["params"]["course_ids"] == ["EECE 210", "INDE 301"]

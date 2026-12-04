"""The assistant can propose a change to every field on the screens: each new tool works, refuses bad input with a
plain reason, and shows its before/after. Tools run on a copy (run_changes), exactly as a proposal's dry run."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from api import tools as T
from api.main import create_app
from tests.test_assistant import Script, app, last


@pytest.fixture
def ws(tmp_path):
    c = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    c.post("/api/workspace/example", json={"which": "hard"})
    return copy.deepcopy(c.app.state.store.ws)


def run(ws, *changes):
    """Apply edits in order (like Apply); returns (workspace after, results)."""
    return T.run_changes(ws, [{"tool": t, "args": a} for t, a in changes], stop=False)


def course(ws, cid):
    return next(c for c in ws["courses"] if c["id"] == cid)


def part(c, name):
    return next(p for p in c["components"] if (p.get("name") or p["kind"]) == name)


def ok(res):
    assert all(r["ok"] for r in res), [r["error"] for r in res]


def refused(res, text):
    assert not res[-1]["ok"] and text in res[-1]["error"], res[-1]["error"]


# ------------------------------------------------------------------ course format


def test_lecture_shared_by_two_lab_sections(ws):
    """The request from the first real run: 20 sections, each with its own 2h45 lab, every 2 sharing a lecture."""
    out, res = run(ws, ("set_sections", {"course_id": "EECE 330", "sections": 20}),
                   ("edit_part", {"course_id": "EECE 330", "add": True, "kind": "lab", "when": ["lab_330"]}),
                   ("edit_part", {"course_id": "EECE 330", "part": "lecture", "shared": 2}))
    ok(res)
    c = course(out, "EECE 330")
    lab, lec = part(c, "lab"), part(c, "lecture")
    assert len(c["sections"]) == 20 and lab["teacher"] == "ta" and lab["slot_kinds"] == ["lab_330"] and "groups" not in lab
    assert len(lec["groups"]) == 10 and lec["groups"][0] == ["EECE 330-1", "EECE 330-2"]
    lines = {d["what"]: d for d in res[1]["diff"]}
    assert lines["EECE 330 lab part"]["after"] == "lab" and lines["EECE 330 lab run by"]["after"] == "TA"
    assert {"what": "EECE 330 lecture meetings", "before": "20", "after": "10"} in res[2]["diff"]


def test_new_part_defaults_and_change_of_kind_runs_and_name(ws):
    out, res = run(ws, ("edit_part", {"course_id": "EECE 380", "add": True, "kind": "recitation"}),
                   ("edit_part", {"course_id": "EECE 380", "part": "recitation", "runs": "professor", "rename": "tutorial"}))
    ok(res)
    p = part(course(out, "EECE 380"), "tutorial")
    assert p["kind"] == "recitation" and p["teacher"] == "section" and p["slot_kinds"]  # a single-day kind from the grid


@pytest.mark.parametrize("args,text", [
    ({"course_id": "EECE 380", "part": "lecture", "remove": True}, "needs at least one part"),
    ({"course_id": "EECE 380", "part": "lab"}, "has no part lab (its parts: lecture)"),
    ({"course_id": "EECE 380", "add": True}, "needs a kind"),
    ({"course_id": "EECE 380", "add": True, "kind": "seminar"}, "lecture, lab or recitation"),
    ({"course_id": "EECE 380", "part": "lecture", "when": ["lab_2h"]}, "no slot kind lab_2h (read slot_grid"),
    ({"course_id": "EECE 380", "part": "lecture", "shared": 4}, "only 3 sections"),
    ({"course_id": "EECE 380", "part": "lecture", "runs": "nobody"}, "professor or ta"),
    ({"course_id": "EECE 999", "part": "lecture"}, "no course EECE 999"),
])
def test_edit_part_refusals(ws, args, text):
    refused(run(ws, ("edit_part", args))[1], text)


def test_removing_a_part_clears_it_from_sections(ws):
    out, res = run(ws, ("edit_part", {"course_id": "EECE 380", "add": True, "kind": "lab", "when": "lab_330"}),
                   ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-1"], "parts": ["lab"]}),
                   ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-2"], "ta": {"lab": "k"}}),
                   ("edit_part", {"course_id": "EECE 380", "part": "lab", "remove": True}))
    ok(res)
    secs = {s["id"]: s for s in course(out, "EECE 380")["sections"]}
    assert "parts" not in secs["EECE 380-1"] and "teachers" not in secs["EECE 380-2"]


def test_rename_course_moves_sections_and_shared_groups(ws):
    out, res = run(ws, ("edit_part", {"course_id": "EECE 330", "part": "lecture", "shared": 2}),
                   ("rename_course", {"course_id": "EECE 330", "new_id": "eece 331"}))
    ok(res)
    c = course(out, "EECE 331")
    assert c["sections"][0]["id"] == "EECE 331-1" and part(c, "lecture")["groups"][0] == ["EECE 331-1", "EECE 331-2"]
    refused(run(ws, ("rename_course", {"course_id": "EECE 330", "new_id": "EECE 320"}))[1], "already in the offering")


def test_edit_sections(ws):
    out, res = run(ws, ("edit_part", {"course_id": "EECE 380", "add": True, "kind": "lab", "when": ["lab_330"]}),
                   ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-3"], "parts": ["lecture"],
                                      "ta": {"lab": "Dr k"}}))
    ok(res)
    s3 = course(out, "EECE 380")["sections"][2]
    assert s3["parts"] == ["lecture"] and s3["teachers"] == {"lab": "k"}
    assert {"what": "EECE 380-3 parts", "before": "all", "after": '["lecture"]'} in res[1]["diff"]
    refused(run(ws, ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-9"], "parts": None}))[1], "no section")
    refused(run(ws, ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-1"], "ta": {"lecture": "k"}}))[1],
            "not a TA")
    refused(run(ws, ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-1"], "parts": []}))[1],
            "at least one part")


def test_cross_listing_and_e_classrooms(ws):
    out, res = run(ws, ("edit_course", {"course_id": "EECE 380", "changes": {"also": ["eece 680"], "e_classrooms": 1}}))
    ok(res)
    assert course(out, "EECE 380")["also"] == ["EECE 680"] and course(out, "EECE 380")["e_classrooms"] == 1
    refused(run(ws, ("edit_course", {"course_id": "EECE 380", "changes": {"e_classrooms": -1}}))[1], "negative")


# ------------------------------------------------------------------ grid and term


def test_slot_grid(ws):
    assert "lab_330" in T.call(ws, "slot_grid", {})
    out, res = run(ws, ("set_slot_kind", {"name": "lab_110", "days": ["M", "W"], "minutes": 110, "starts": ["14:00", "08:00"]}),
                   ("remove_slot_kind", {"name": "lab_110"}))
    ok(res)
    assert res[0]["diff"][0]["what"] == "slot kind lab_110" and "lab_110" not in out["slot_kinds"]
    refused(run(ws, ("set_slot_kind", {"name": "x", "days": ["MQ"], "minutes": 50, "starts": ["8"]}))[1], "bad")
    refused(run(ws, ("remove_slot_kind", {"name": "lab_330"}))[1], "used by EECE 330 lab")


def test_term_name(ws):
    out, res = run(ws, ("set_term_name", {"name": " Spring 2026-27 "}))
    ok(res)
    assert out["term_name"] == "Spring 2026-27" and res[0]["diff"][0]["what"] == "term name"
    refused(run(ws, ("set_term_name", {"name": " "}))[1], "needs a name")


# ------------------------------------------------------------------ planning


def test_projections_including_a_new_program(ws):
    refused(run(ws, ("set_projection", {"cohort": "MECH E2", "students": 40}))[1], "unknown cohort")
    out, res = run(ws, ("set_planning_lists", {"programs": ["CSE", "CCE", "ECE", "MECH"], "outside": ["math 201"]}),
                   ("set_projection", {"cohort": "MECH E2", "students": 40}),
                   ("set_projection", {"cohort": "CCE E5", "students": 1}))
    assert [r["ok"] for r in res] == [True, True, False]
    assert out["planning"]["projections"]["E2"]["MECH"] == 40 and out["planning"]["outside"] == ["MATH 201"]
    out, res = run(out, ("set_planning_lists", {"programs": ["CSE", "CCE", "ECE"]}))
    ok(res)
    assert "MECH" not in out["planning"]["projections"].get("E2", {})  # removing a program drops its numbers
    refused(run(ws, ("set_planning_lists", {}))[1], "give programs")


# ------------------------------------------------------------------ professors, notes, settings


def test_card_notes_rank_employment_target(ws):
    out, res = run(ws, ("edit_card", {"name": "dr K", "notes": "Prefers labs.", "rank": "Lecturer",
                                      "employment": "Part-time", "target_load": 4}))
    ok(res)
    card = out["cards"]["k"]
    assert (card["notes"], card["rank"], card["employment"], card["target_load"]) == ("Prefers labs.", "Lecturer", "Part-time", 4)
    assert {"what": "k card employment", "before": "—", "after": "Part-time"} in res[0]["diff"]
    refused(run(ws, ("edit_card", {"name": "k", "employment": "sometimes"}))[1], "")
    refused(run(ws, ("edit_card", {"name": "k"}))[1], "nothing to change")


def test_remove_professor(ws):
    refused(run(ws, ("remove_professor", {"name": "k"}))[1], "still teaches sections")
    out, res = run(ws, ("add_professor", {"name": "Haddad"}),
                   ("edit_course", {"course_id": "EECE 380", "changes": {"pool": ["Haddad", "i"]}}),
                   ("remove_professor", {"name": "Haddad"}))
    ok(res)
    assert "Haddad" not in out["instructors"] and course(out, "EECE 380")["pool"] == ["i"]


def test_notes_relaxed_and_solve_mode(ws):
    out, res = run(ws, ("set_notes", {"text": "dr a prefers mornings"}),
                   ("set_notes", {"text": "only this", "mode": "replace"}),
                   ("set_solve_mode", {"mode": "students"}))
    ok(res)
    assert res[0]["diff"] == [{"what": "general notes, added", "before": "—", "after": "dr a prefers mornings"}]
    assert out["notes"] == "only this" and out["settings"]["solve_mode"] == "students"
    refused(run(ws, ("set_relaxed", {"rule_ids": ["H42"]}))[1], "no rule H42")
    refused(run(ws, ("set_solve_mode", {"mode": "fast"}))[1], "students or students_profs")
    refused(run(ws, ("set_notes", {"text": "x", "mode": "prepend"}))[1], "append or replace")


def test_every_tool_has_a_description_and_is_listed():
    names = {t["name"] for t in T.catalog()}
    assert {"edit_part", "rename_course", "edit_sections", "slot_grid", "set_slot_kind", "remove_slot_kind",
            "set_term_name", "set_planning_lists", "remove_professor", "set_notes", "set_relaxed",
            "set_solve_mode"} <= names
    assert all(t["doc"] for t in T.catalog())


# ------------------------------------------------------------------ repair round


def test_a_failed_proposal_goes_back_once_to_be_fixed(tmp_path):
    s = Script({"reply": "", "propose": [{"tool": "add_rule", "args": {"type": "no_lectures_after", "params": {"time": "16:00"}},
                                          "summary": "No lectures after 4pm (email)"}]},
               {"reply": "I propose one rule.", "propose": [
                   {"tool": "add_rule", "args": {"type": "component_time_window", "params": {"component": "lecture", "latest": "16:00"}},
                    "summary": "Lectures end by 16:00 (email)"}]})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "no lectures after 4"}).json()
    sent = s.seen[1][-1]["content"]
    assert "dry run of your proposed edits failed" in sent and "no_lectures_after" in sent
    msg = last(ws)
    assert msg["repaired"] is True and msg["proposal"]["changes"][0]["ok"] is True
    assert msg["proposal"]["changes"][0]["summary"] == "Lectures end by 16:00 (email)"


def test_no_repair_round_when_everything_passes(tmp_path):
    s = Script({"reply": "", "propose": [{"tool": "set_term_name", "args": {"name": "Spring 2026-27"}, "summary": "rename"}]})
    c = app(tmp_path, s)
    msg = last(c.post("/api/assistant/chat", json={"text": "rename the term"}).json())
    assert len(s.seen) == 1 and "repaired" not in msg and msg["proposal"]["changes"][0]["ok"]


# ------------------------------------------------------------------ section counts keep teachers


def test_fewer_sections_keep_the_teachers_of_those_that_stay(ws):
    before = {s["id"]: s.get("instructor") for s in course(ws, "EECE 320")["sections"]}
    out, res = run(ws, ("set_sections", {"course_id": "EECE 320", "sections": 8}))
    ok(res)
    after = {s["id"]: s.get("instructor") for s in course(out, "EECE 320")["sections"]}
    assert after == {k: v for k, v in before.items() if k in after} and len(after) == 8
    assert not [d for d in res[0]["diff"] if "fixed teacher" in d["what"]]  # nothing to warn about


def test_more_sections_copy_the_last_teacher_like_the_courses_tab(ws):
    out, res = run(ws, ("set_sections", {"course_id": "EECE 380", "sections": 4}))
    ok(res)
    teachers = [s.get("instructor") for s in course(out, "EECE 380")["sections"]]
    assert teachers == ["i", "i", "j", "j"]


def test_section_parts_and_ta_survive_a_count_change(ws):
    out, res = run(ws, ("edit_part", {"course_id": "EECE 380", "add": True, "kind": "lab", "when": ["lab_330"]}),
                   ("edit_sections", {"course_id": "EECE 380", "sections": ["EECE 380-2"], "parts": ["lab"], "ta": {"lab": "k"}}),
                   ("set_sections", {"course_id": "EECE 380", "sections": 2}))
    ok(res)
    s2 = course(out, "EECE 380")["sections"][1]
    assert s2["parts"] == ["lab"] and s2["teachers"] == {"lab": "k"} and s2["instructor"] == "i"


def test_core_plan_for_a_cohort_with_none_yet(ws):
    """Seen with dep1: projections worked but every core plan failed with 'unknown cohort'."""
    out, res = run(ws, ("set_core_plan", {"cohort": "CCE E2", "courses": ["310", "310L", "EECE 320", "320"]}),
                   ("set_core_plan", {"cohort": "e2 cse", "courses": ["331"]}),
                   ("set_projection", {"cohort": "ECE-E2", "students": 63}))
    ok(res)
    assert out["planning"]["core_plan"]["CCE E2"] == ["EECE 310", "EECE 310L", "EECE 320"]
    assert out["planning"]["core_plan"]["CSE E2"] == ["EECE 331"]
    assert out["planning"]["projections"]["E2"]["ECE"] == 63
    refused(run(ws, ("set_core_plan", {"cohort": "MECH E2", "courses": ["310"]}))[1], "add one with set_planning_lists")
    refused(run(ws, ("set_projection", {"cohort": "CCE", "students": 1}))[1], "unknown cohort CCE")


def test_removing_demand_that_is_not_there_changes_nothing(ws):
    """Seen with dep1: 'remove CHEM demand' from a course with none left an empty entry behind."""
    out, res = run(ws, ("set_other_demand", {"course_id": "EECE 310", "department": "CHEM", "students": 0}))
    ok(res)
    assert res[0]["changed"] is False and "EECE 310" not in (out.get("planning") or {}).get("other_demand", {})
    out, res = run(ws, ("set_other_demand", {"course_id": "EECE 310", "department": "CHEM", "students": 20}),
                   ("set_other_demand", {"course_id": "EECE 310", "department": "CHEM", "students": 0}))
    ok(res)
    assert "EECE 310" not in out["planning"]["other_demand"]

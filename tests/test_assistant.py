"""The unified assistant with a fake LLM: reads answer at once, edits wait for Apply (all ticked or none),
dependencies, names hidden, solve makes only a draft, everything applied is logged."""

from fastapi.testclient import TestClient

from api.main import create_app
from api.tools import TOOLS


class Script:
    """A fake LLM: returns the scripted answers in order and keeps what it was sent."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat_json(self, messages, step=""):
        self.seen.append(messages)
        return self.replies.pop(0)


def app(tmp_path, script):
    c = TestClient(create_app(tmp_path / "ws.json", lambda: script))
    c.post("/api/workspace/example", json={"which": "hard"})
    c.post("/api/professors/rename", json={"old": "a", "new": "Nassar"})
    c.put("/api/settings", json={"time_limit": 10})
    return c


def last(ws):
    return ws["assistant"]["messages"][-1]


def test_read_answers_without_apply(tmp_path):
    s = Script({"reply": "", "read": [{"tool": "professor", "args": {"name": "Nassar"}}]},
               {"reply": "Nassar can teach EECE 310."})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "What can Nassar teach?"}).json()
    msg = last(ws)
    assert msg["text"] == "Nassar can teach EECE 310." and msg["reads"] == ["professor"] and "proposal" not in msg
    sent = " ".join(m["content"] for call in s.seen for m in call)
    assert "What can Nassar teach?" in sent and "P01" not in sent  # names are sent as written


def test_multi_edit_is_one_proposal_applied_together_and_logged(tmp_path):
    s = Script({"reply": "I propose two changes.", "propose": [
        {"tool": "set_sections", "args": {"course_id": "EECE 380", "sections": 4}, "summary": "EECE 380: 4 sections"},
        {"tool": "add_rule", "args": {"type": "instructor_time_window", "params": {"instructor_id": "Nassar", "earliest": "10:00"}},
         "summary": "Nassar not before 10"}]})  # no card field for this, so it stays a rule (TR only would go on the card)
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "4 sections of 380, and Nassar not before 10"}).json()
    p = last(ws)["proposal"]
    assert [x["ok"] for x in p["changes"]] == [True, True]
    assert {"what": "EECE 380 sections", "before": "3", "after": "4"} in p["changes"][0]["diff"]
    n_rules = len(ws["rules"])
    assert len(c.get("/api/workspace").json()["courses"][4]["sections"]) == 3  # nothing changed before Apply
    ws = c.post("/api/assistant/apply", json={"message_id": last(ws)["id"], "change_ids": ["c1", "c2"]}).json()
    assert len(next(x for x in ws["courses"] if x["id"] == "EECE 380")["sections"]) == 4
    new = ws["rules"][-1]
    assert len(ws["rules"]) == n_rules + 1 and new["params"]["instructor_id"] == "Nassar" and new["scope"] == "this_term"  # B2: "term" is stored as this_term
    assert [x["change"] for x in ws["assistant"]["log"]] == ["EECE 380: 4 sections", "Nassar not before 10"]
    assert last(ws)["proposal"]["status"] == "applied"


def test_all_or_nothing(tmp_path):
    answer = {"reply": "", "propose": [
        {"tool": "set_sections", "args": {"course_id": "EECE 380", "sections": 5}, "summary": "380: 5"},
        {"tool": "delete_rule", "args": {"rule_id": "H99"}, "summary": "delete H99"}]}
    s = Script(answer, answer)  # the repair round can't fix H99 either
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "x"}).json()
    p = last(ws)["proposal"]
    assert p["changes"][1]["ok"] is False and "no rule H99" in p["changes"][1]["error"]
    r = c.post("/api/assistant/apply", json={"message_id": last(ws)["id"], "change_ids": ["c1", "c2"]})
    assert r.status_code == 422 and "c2" in str(r.json()) and "Nothing applied" in str(r.json())
    ws = c.get("/api/workspace").json()
    assert len(next(x for x in ws["courses"] if x["id"] == "EECE 380")["sections"]) == 3 and not ws["assistant"]["log"]


def test_a_change_that_needs_another_cannot_go_alone(tmp_path):
    s = Script({"reply": "", "propose": [
        {"tool": "add_professor", "args": {"name": "Farah"}, "summary": "add Farah"},
        {"tool": "edit_course", "args": {"course_id": "EECE 380", "changes": {"pool": ["Farah"]}}, "summary": "Farah teaches 380"}]})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "x"}).json()
    p = last(ws)["proposal"]
    assert p["changes"][1]["needs"] == ["c1"]
    r = c.post("/api/assistant/apply", json={"message_id": last(ws)["id"], "change_ids": ["c2"]})
    assert r.status_code == 422 and "needs c1" in str(r.json())
    ws = c.post("/api/assistant/apply", json={"message_id": last(ws)["id"], "change_ids": ["c1", "c2"]}).json()
    assert next(x for x in ws["courses"] if x["id"] == "EECE 380")["pool"] == ["Farah"]


def test_solve_makes_only_a_draft(tmp_path):
    s = Script({"reply": "Solving.", "run": [{"tool": "solve", "args": {}}]})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "solve it"}).json()
    assert ws["result"] is None and ws["draft_result"]["status"].startswith("SOLVED")
    assert "draft" in last(ws)["ran"]
    ws = c.post("/api/assistant/draft/use").json()
    assert ws["result"]["status"].startswith("SOLVED") and ws["draft_result"] is None


def test_every_tool_is_listed_with_a_kind():
    kinds = {t.kind for t in TOOLS.values()}
    assert kinds == {"read", "edit", "run"} and len(TOOLS) >= 25


def test_names_in_keys_work_and_our_prompt_is_sent_as_written(tmp_path):
    s = Script({"reply": "", "propose": [
        {"tool": "edit_course", "args": {"course_id": "EECE 310", "changes": {"caps": {"Nassar": 3}}}, "summary": "cap"}]})
    c = app(tmp_path, s)
    c.put("/api/offering", json={**{k: c.get("/api/workspace").json()[k] for k in ("term_name", "slot_kinds", "instructors")},
                                 "courses": [{**x, "pool": ["Nassar"]} if x["id"] == "EECE 310" else x
                                             for x in c.get("/api/workspace").json()["courses"]]})
    ws = c.post("/api/assistant/chat", json={"text": "Nassar: 3 sections of 310"}).json()
    ch = last(ws)["proposal"]["changes"][0]
    assert ch["args"]["changes"]["caps"] == {"Nassar": 3} and ch["ok"]
    system = s.seen[0][0]["content"]
    assert '"read"' in system and "edit_card" in system  # code-written prompt sent as written


def test_assign_new_sections_needs_them_first(tmp_path):
    s = Script({"reply": "", "propose": [
        {"tool": "set_sections", "args": {"course_id": "EECE 380", "sections": 4}, "summary": "380: 4"},
        {"tool": "assign_sections", "args": {"course_id": "EECE 380", "sections": ["EECE 380-4"], "teacher": "Nassar"},
         "summary": "380-4 to Nassar"}]})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "x"}).json()
    p = last(ws)["proposal"]
    assert p["changes"][1]["needs"] == ["c1"]
    ws = c.post("/api/assistant/apply", json={"message_id": last(ws)["id"], "change_ids": ["c1", "c2"]}).json()
    sec = next(x for x in ws["courses"] if x["id"] == "EECE 380")["sections"][-1]
    assert sec["id"] == "EECE 380-4" and sec["instructor"] == "Nassar"

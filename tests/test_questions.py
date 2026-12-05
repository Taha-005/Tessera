"""The agent's questions, on the Rules tab and on professor cards: answer, dismiss (logged) or remove from view
(kept in the history). Invented names only; the LLM is faked."""

from __future__ import annotations

from sqlalchemy import select

from db.engine import transaction
from db.models import ChangeLog
from tests.test_read_all import Fake, make, notes


def logged(what: str) -> list[ChangeLog]:
    with transaction() as s:
        return list(s.scalars(select(ChangeLog).where(ChangeLog.what == what).order_by(ChangeLog.id)))


def test_a_notes_question_can_be_dismissed_hidden_and_stays_in_the_history(tmp_path):
    ask = {"constraints": [], "questions": [
        {"note": "dr Zorrino wants afternoons", "question": "Who is Zorrino? No professor of that name."}]}
    c = make(tmp_path, Fake([ask, ask]))  # the second reading asks again
    c.put("/api/notes", json={"notes": "dr Zorrino wants afternoons"})
    q = c.post("/api/notes/read").json()["questions"][0]
    assert q["status"] == "open" and "Zorrino" in q["question"]
    assert c.post(f"/api/questions/{q['id']}/hide").status_code == 409  # answer or dismiss first
    ws = c.post(f"/api/questions/{q['id']}/dismiss").json()
    d = ws["questions"][0]
    assert d["status"] == "dismissed" and d["answer"] is None and d["at"] and ws["notes"] == "dr Zorrino wants afternoons"
    assert c.post(f"/api/questions/{q['id']}/dismiss").status_code == 409
    row = logged("question")[-1]
    assert row.record_id == q["id"] and row.after["status"] == "dismissed" and row.after["question"] == q["question"]
    assert c.post(f"/api/questions/{q['id']}/hide").json()["questions"][0]["hidden"] is True
    ws = c.post("/api/notes/read").json()  # read again: the dismissed one stays in the history, a new one is asked
    assert [(x["id"], x["status"]) for x in ws["questions"]] == [(q["id"], "dismissed"), ("Q2", "open")]


def test_a_card_question_can_be_dismissed_without_a_reading_and_is_not_asked_again(tmp_path):
    q = "How early is a morning for you?"
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"preference": {"kind": "mornings", "weight": 3}}, "questions": [q]}]},
                 {"cards": [{"code": "Nassar", "fields": {"preference": {"kind": "mornings", "weight": 3}}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "prefers mornings")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["questions"] == [q] and k["status"] == "needs"
    k = c.post("/api/cards/Nassar/dismiss", json={"question": q}).json()["cards"]["Nassar"]
    assert k["questions"] == [] and k["status"] == "done" and len(fake.sent) == 1  # no reading for a dismissal
    assert k["answers"][-1]["question"] == q and k["answers"][-1]["dismissed"] is True
    assert logged("card")[-1].after == {"question": q, "status": "dismissed"}
    assert c.post("/api/cards/Nassar/dismiss", json={"question": q}).status_code == 404
    k = c.post("/api/cards/Nassar/hide-answer", json={"question": q}).json()["cards"]["Nassar"]
    assert k["answers"][-1]["hidden"] is True  # out of view, still in the card's history
    notes(c, "Nassar", "only TR")
    c.post("/api/cards/read-all")
    assert "dismissed by the department" in fake.sent[1]  # the next reading knows not to ask it again

"""Data foundation B6: the app's LLM calls are recorded (llm_call) with the professor codes they held
(llm_call_code); the provider only ever sees the codes. Invented data only."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from agent import llm as llm_mod
from api.main import create_app
from db import llm_log
from db import reference as ref
from db.engine import transaction
from db.models import LlmCall, LlmCallCode
from tests.test_db_logs import FakeResponse


def app_with_fake_llm(monkeypatch, answer: dict) -> tuple[TestClient, list[str]]:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-a-real-key")
    sent: list[str] = []

    def urlopen(req, timeout=None):
        sent.append(req.data.decode())
        return FakeResponse(json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}],
                                        "usage": {"prompt_tokens": 50, "completion_tokens": 10, "cost": 0.001}}).encode())
    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", urlopen)
    return TestClient(create_app(None, lambda: llm_mod.OpenRouterLLM(model="test/model"))), sent


def offering(c: TestClient) -> None:
    from tests.test_db_schedules import workspace
    ws = workspace(solved=False)
    ws["instructors"].append("Visitor Q.")
    store = c.app.state.store
    with store.lock:
        store.ws.update(ws)
        store.save()


def test_app_calls_are_recorded_with_their_codes(monkeypatch):
    with transaction() as s:
        alice = ref.add_person(s, "Testperson", "Alice", "Professor", "full_time").id
        carla = ref.add_person(s, "Sampleton", "Carla", "Lecturer", "part_time").id
    c, sent = app_with_fake_llm(monkeypatch, {"constraints": []})
    offering(c)
    term = c.get("/api/db/settings").json()["current_term"]["id"]
    c.put("/api/notes", json={"notes": "Alice Testperson teaches mornings only. Sampleton is away."})
    r = c.post("/api/notes/read")
    assert r.status_code == 200, r.text
    assert sent and all("Testperson" not in b and "Alice" not in b and "Sampleton" not in b for b in sent)
    with transaction() as s:
        call = s.scalar(select(LlmCall))
        assert (call.term_id, call.step, call.ok, call.prompt_tokens) == (term, "extract", True, 50)
        rows = {r.code: r.person_id for r in s.scalars(select(LlmCallCode).where(LlmCallCode.call_id == call.id))}
        # the prompt lists every professor by code; the visitor matches no person
        assert rows == {"P01": alice, "P02": carla, "P03": None}
        assert llm_log.codes(s, call.id)[0] == {"code": "P01", "person_id": alice}
        assert "P03" in call.sent_text and "Visitor" not in call.sent_text
    with transaction() as s:   # a code that is not in the text is not listed
        c2 = llm_log.add_call(s, {"step": "x", "ok": True, "sent_text": "about P02 only"})
        assert [r.code for r in llm_log.add_codes(s, c2, {"P01": alice, "P02": carla})] == ["P02"]
    # the mapping is a log: add-only
    with pytest.raises(IntegrityError), transaction() as s:
        s.execute(text("DELETE FROM llm_call_code"))


def test_a_client_without_on_call_is_still_wrapped(monkeypatch):
    class Bare:
        def chat_json(self, messages, step=""):
            assert all("Testperson" not in m["content"] for m in messages)
            return {"constraints": []}
    c = TestClient(create_app(None, Bare))
    offering(c)
    c.put("/api/notes", json={"notes": "Alice Testperson: mornings."})
    assert c.post("/api/notes/read").status_code == 200
    with transaction() as s:
        assert s.scalar(select(LlmCall)) is None   # nothing to record from: no on_call

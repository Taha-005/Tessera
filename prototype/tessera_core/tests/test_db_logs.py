"""Stage 9: change log (same transaction, add-only) and LLM call log. Invented names only; the LLM is faked."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from agent import llm as llm_mod
from agent.names import PrivateLLM, Pseudonyms
from db import documents, imports, llm_log
from db import reference as ref
from db.engine import transaction
from db.errors import Refused
from db.models import ChangeLog, LlmCall
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)
from tests.test_db_faculty import FIRST


def log_rows() -> list[ChangeLog]:
    with transaction() as s:
        return list(s.scalars(select(ChangeLog).order_by(ChangeLog.id)))


def test_changes_are_logged_with_before_and_after(db):
    add_term()
    with transaction() as s:
        p = ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")
        ref.update_person(s, p.id, rank="Lecturer")
    rows = log_rows()
    assert [(r.what, r.action, r.by) for r in rows] == [("term", "create", "person"), ("person", "create", "person"),
                                                        ("person", "update", "person")]
    assert rows[2].before["rank"] == "Professor" and rows[2].after["rank"] == "Lecturer"
    assert rows[0].term_id == "202710" and rows[0].at


def test_log_rows_cannot_be_edited_or_deleted(db):
    add_term()
    for sql in ["UPDATE change_log SET what = 'x'", "DELETE FROM change_log"]:
        with pytest.raises(IntegrityError, match="add-only"), transaction() as s:
            s.execute(text(sql))
    assert len(log_rows()) == 1


def test_failed_change_leaves_no_log_row(db):
    with pytest.raises(Refused), transaction() as s:
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")   # logged...
        ref.add_person(s, "Testperson", "Alice", "Professor", "full_time")   # ...then this fails
    assert log_rows() == []
    with pytest.raises(IntegrityError), transaction() as s:                  # refused by the table itself
        ref.add_course(s, "EECE 901")
        s.execute(text("INSERT INTO course (code, kind) VALUES ('EECE 901L', 'lecture')"))
    assert log_rows() == []


def test_one_summary_row_per_import(db):
    d = documents.upload("faculty.xlsx", make_xlsx(FIRST), "faculty_list")[0].id
    before = len(log_rows())
    imports.save(d)
    new = log_rows()[before:]
    assert [(r.what, r.action, r.by, r.document_id) for r in new] == [("faculty_list", "import", "import", d)]
    assert new[0].after["added"] == 3


def test_failed_import_leaves_only_the_failed_status(db, monkeypatch):
    d = documents.upload("faculty.xlsx", make_xlsx(FIRST), "faculty_list")[0].id
    before = len(log_rows())
    from db import history

    monkeypatch.setattr(history, "link_teaching", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        imports.save(d)
    new = log_rows()[before:]
    assert [(r.what, r.action, r.after["status"]) for r in new] == [("document", "update", "failed")]


# ------------------------------------------------------------------ LLM calls


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_llm(monkeypatch, answers, recorder):
    """OpenRouterLLM with the network replaced: each answer is a dict (JSON reply) or an exception to raise."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    queue = list(answers)

    def urlopen(req, timeout=None):
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return FakeResponse(json.dumps({"choices": [{"message": {"content": json.dumps(a)}}],
                                        "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0.002}}).encode())
    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", urlopen)
    return llm_mod.OpenRouterLLM(model="test/model", on_call=recorder)


def test_sent_text_holds_only_the_code(db, monkeypatch):
    add_term()
    inner = fake_llm(monkeypatch, [{"rules": ["P01 mornings"]}], llm_log.recorder("202710"))
    names = Pseudonyms(["Testperson"], {"Testperson": {"last": "Testperson", "first": "Alice"}})
    out = PrivateLLM(inner, names).chat_json([{"role": "user", "content": "Alice Testperson prefers mornings."}],
                                             step="notes")
    assert out == {"rules": ["Testperson mornings"]}
    with transaction() as s:
        c = s.scalar(select(LlmCall))
        assert (c.ok, c.step, c.model, c.term_id, c.prompt_tokens, c.cost_usd, c.retries) == \
            (True, "notes", "test/model", "202710", 120, 0.002, 0)
        assert "P01" in c.sent_text and "Testperson" not in c.sent_text and "Alice" not in c.sent_text


def test_failed_llm_call_is_recorded(db, monkeypatch):
    down = urllib.error.URLError("network down (simulated)")
    llm = fake_llm(monkeypatch, [down, down, down], llm_log.recorder())
    with pytest.raises(llm_mod.LLMError):
        llm.chat_json([{"role": "user", "content": "hello"}], step="explain")
    refused = urllib.error.HTTPError("u", 402, "no credit", {}, io.BytesIO(b"no credit"))
    llm2 = fake_llm(monkeypatch, [down, {"ok": 1}], llm_log.recorder())
    llm2.chat_json([{"role": "user", "content": "hi"}], step="explain")
    llm3 = fake_llm(monkeypatch, [refused], llm_log.recorder())
    with pytest.raises(llm_mod.LLMError):
        llm3.chat_json([{"role": "user", "content": "hi"}], step="cards")
    with transaction() as s:
        rows = list(s.scalars(select(LlmCall).order_by(LlmCall.id)))
        assert [(r.ok, r.retries, r.step) for r in rows] == [(False, 2, "explain"), (True, 1, "explain"),
                                                             (False, 0, "cards")]
        assert "network down" in rows[0].error and "402" in rows[2].error
        m = llm_log.metrics(s)
    by = {x["step"]: x for x in m["by_step"]}
    assert (by["explain"]["calls"], by["explain"]["failures"], by["explain"]["failure_rate"]) == (2, 1, 0.5)
    assert (by["explain"]["retried_calls"], by["explain"]["retry_rate"], by["explain"]["retries"]) == (2, 1.0, 3)
    assert by["explain"]["cost_usd"] == 0.002 and by["cards"]["calls"] == 1
    assert m["total"]["calls"] == 3 and by["explain"]["slowest_seconds"] >= by["explain"]["avg_seconds"]


def test_llm_rows_are_add_only(db):
    with transaction() as s:
        llm_log.add_call(s, {"step": "x", "ok": True})
    for sql in ["UPDATE llm_call SET ok = 0", "DELETE FROM llm_call"]:
        with pytest.raises(IntegrityError), transaction() as s:
            s.execute(text(sql))


def test_without_callback_nothing_changes(monkeypatch):
    llm = fake_llm(monkeypatch, [{"a": 1}], None)
    assert llm.chat_json([{"role": "user", "content": "x"}]) == {"a": 1} and llm.usage.calls == 1


def test_broken_callback_never_breaks_the_call(monkeypatch):
    def boom(info):
        raise RuntimeError("recorder down")
    llm = fake_llm(monkeypatch, [{"a": 1}], boom)
    assert llm.chat_json([{"role": "user", "content": "x"}]) == {"a": 1}


def test_log_endpoints(client):
    add_term()
    with transaction() as s:
        llm_log.add_call(s, {"step": "notes", "ok": False, "error": "x", "seconds": 1.5}, "202710")
    assert client.get("/api/db/log", params={"term_id": "202710"}).json()[0]["what"] == "term"
    assert client.get("/api/db/llm/metrics").json()["total"]["failures"] == 1
    assert client.get("/api/db/llm/calls").json()[0]["step"] == "notes"

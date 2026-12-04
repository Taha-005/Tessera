"""Failure Matrix tests (docs/failure-matrix.md): each test is named after the row it proves.

These check failures end to end through the API or the real client, and verify the FINAL state: what the user
sees, what is stored afterwards, and that nothing else changed. Invented data only; no network, no key.
"""

from __future__ import annotations

import copy
import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import agent.llm as llm_mod
from agent.llm import LLMError, OpenRouterLLM
from api.main import create_app
from db import schedules
from db.engine import transaction
from db.models import ChangeLog, LlmCall, ScheduleVersion, Term
from tests.test_agent import c
from tests.test_api import rule_in, setup
from tests.test_core import TERM


class ScriptedLLM:
    """A fake client that behaves like OpenRouterLLM where it matters here: it takes `on_call` (so the app
    attaches the database recorder) and reports every call, failures included, before raising."""

    def __init__(self, script):
        self.script, self.on_call = script, None

    def chat_json(self, messages, step=""):
        reply = self.script.pop(0)
        ok = not isinstance(reply, Exception)
        if self.on_call:
            self.on_call({"step": step, "model": "fake", "seconds": 0.0, "prompt_tokens": 10,
                          "completion_tokens": None if not ok else 5, "cost_usd": None, "ok": ok,
                          "error": None if ok else str(reply), "retries": 0,
                          "sent_text": "\n".join(m["content"] for m in messages)})
        if not ok:
            raise reply
        return reply


@pytest.fixture
def script():
    return []


@pytest.fixture
def client(script):
    return TestClient(create_app(None, lambda: ScriptedLLM(script)))


def rules_now(client):
    return [{k: r[k] for k in ("id", "type", "params", "status", "origin")} for r in client.get("/api/workspace").json()["rules"]]


# ---------------------------------------------------------------- F2 / F2-hard: the AI fails mid-task

def test_F2_hard_ai_fails_midway_through_a_reread_and_nothing_changes(client, script):
    """Harder variation of F2: the term already has an approved rule (by hand) and a pending proposal from an
    earlier reading. A second reading fails at the provider. Expected: 503 telling the user they can carry on;
    every rule, the notes and the timetable exactly as before; the failed call recorded with its error; a later
    reading works normally (recovery)."""
    setup(client)
    client.post("/api/rules", json=rule_in("instructor_days", instructor_id="q", allowed_patterns=["MWF"]))
    client.put("/api/notes", json={"notes": "p comes TR"})
    script.append({"constraints": [c("instructor_days", instructor_id="p", allowed_patterns=["TR"])]})
    assert client.post("/api/notes/read").status_code == 200
    client.post("/api/solve", json={})
    before = client.get("/api/workspace").json()
    assert {r["status"] for r in before["rules"]} == {"approved", "pending"}

    client.put("/api/notes", json={"notes": "p comes TR\np prefers mornings"})
    script.append(LLMError("HTTP 500: provider error"))
    r = client.post("/api/notes/read")
    after = client.get("/api/workspace").json()

    assert r.status_code == 503 and "can still add rules by hand and solve" in r.json()["detail"]
    assert after["rules"] == before["rules"]                       # approved AND pending rules untouched
    assert after["result"] == before["result"]                     # timetable untouched
    assert after["notes"] == "p comes TR\np prefers mornings"      # the user's new text is kept
    with transaction() as s:
        calls = s.scalars(select(LlmCall).order_by(LlmCall.id)).all()
    assert [x.ok for x in calls] == [True, False] and "HTTP 500" in calls[-1].error
    assert "p prefers mornings" in calls[-1].sent_text              # the failed call keeps what was sent
    # (test ids like "p" are under 3 letters, so they are not masked: see agent/names.py and the threat model)

    script.append({"constraints": [c("instructor_days", instructor_id="p", allowed_patterns=["TR"]),
                                   c("instructor_time_window", hard=False, weight=3, instructor_id="p",
                                     latest="12:00")]})
    assert client.post("/api/notes/read").status_code == 200       # recovery: the next reading works
    pending = [r for r in client.get("/api/workspace").json()["rules"] if r["status"] == "pending"]
    assert len(pending) == 2


def test_F2_ai_unreadable_answer_is_handled_like_a_failure(client, script):
    """The provider answers, but not with JSON (cut off / prose). Same outcome as F2: 503, nothing changed."""
    setup(client)
    client.put("/api/notes", json={"notes": "p comes TR"})
    before = rules_now(client)
    script.append(LLMError("LLM did not return JSON: 'Sure! Here are the rules'"))
    r = client.post("/api/notes/read")
    assert r.status_code == 503 and rules_now(client) == before


# ---------------------------------------------------------------- F5: a name that cannot be hidden is never sent

def test_F5_a_name_that_cannot_be_hidden_is_refused_and_nothing_is_sent():
    """Two ways a real name could slip through masking: a surname two professors share (no single code to use),
    and a name inside text our own code marked "trusted" (not masked, e.g. a prompt bug). Both must be refused
    BEFORE anything reaches the provider: the inner client is never called."""
    from agent.names import PrivateLLM, Pseudonyms
    from tests.test_agent import FakeLLM
    from tests.test_names import PEOPLE

    for msg in ({"role": "user", "content": "Rizzo comes TR"},                       # shared surname
                {"role": "system", "content": "Example: Nassar teaches MWF", "trusted": True}):  # prompt bug
        inner = FakeLLM([{"constraints": []}])
        with pytest.raises(LLMError, match="could not be hidden"):
            PrivateLLM(inner, Pseudonyms(list(PEOPLE), PEOPLE)).chat_json([msg])
        assert inner.calls == []                                     # nothing left the machine


# ---------------------------------------------------------------- F3: the AI client's retries

class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok_body():
    return Resp(json.dumps({"choices": [{"message": {"content": '{"constraints": []}'}}],
                            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost": 0.0001}}).encode())


@pytest.fixture
def real_client(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)      # no real waiting between retries
    seen = []
    cli = OpenRouterLLM(retries=2, on_call=seen.append)
    return cli, seen


def test_F3_temporary_network_errors_are_retried_then_succeed(real_client, monkeypatch):
    cli, seen = real_client
    answers = [urllib.error.URLError("connection reset"), TimeoutError("timed out"), ok_body()]

    def fake_urlopen(req, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", fake_urlopen)
    assert cli.chat_json([{"role": "user", "content": "x"}], step="notes") == {"constraints": []}
    assert answers == [] and seen[-1]["ok"] is True and seen[-1]["retries"] == 2


def test_F3_rate_limit_is_retried_but_a_bad_key_is_not(real_client, monkeypatch):
    cli, seen = real_client

    def http(code):
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"nope"))

    calls = []

    def always(code):
        def f(req, timeout):
            calls.append(code)
            raise http(code)
        return f

    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", always(401))
    with pytest.raises(LLMError, match="HTTP 401"):
        cli.chat_json([{"role": "user", "content": "x"}])
    assert calls == [401]                                           # a wrong key is never retried

    calls.clear()
    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", always(429))
    with pytest.raises(LLMError, match="after 3 tries"):
        cli.chat_json([{"role": "user", "content": "x"}])
    assert calls == [429, 429, 429] and seen[-1]["ok"] is False     # retried, then reported as a failure


# ---------------------------------------------------------------- F10: the solver runs out of time

def test_F10_solver_time_out_is_shown_and_the_last_good_timetable_can_be_restored(client, monkeypatch):
    """A solve that finds nothing before the time limit (status UNKNOWN). Expected: the user sees the status and
    the hint to try a longer limit; nothing is saved as a draft; the previous good timetable is still in Saved
    drafts and one click (Use) puts it back."""
    import api.routes as routes

    tid, before = solved_term(client)
    assert len(before) == 1 and before[0]["has_result"]
    monkeypatch.setattr(routes, "_run_solve", lambda *a, **k: {
        "status": "UNKNOWN", "note": "time limit reached before any timetable was found; try a longer limit",
        "stats": {"total_seconds": 10.0}})
    res = client.post("/api/solve", json={}).json()["result"]
    assert res["status"] == "UNKNOWN" and "try a longer limit" in res["note"]
    after = client.get(f"/api/db/terms/{tid}/versions").json()
    assert [v["id"] for v in after] == [before[0]["id"]]             # no empty draft was saved
    ws = client.post(f"/api/db/versions/{before[0]['id']}/use").json()
    assert ws["result"]["status"] in ("SOLVED", "SOLVED_TIME_LIMIT") and ws["result"]["timetable"]


# ---------------------------------------------------------------- F8 / F8-hard: checker FAIL cannot be approved

def solved_term(client):
    tid = client.get("/api/db/terms").json()
    tid = next(t["id"] for t in tid if t.get("current"))
    term = copy.deepcopy(TERM)
    setup(client, term)
    client.post("/api/solve", json={})
    versions = client.get(f"/api/db/terms/{tid}/versions").json()
    return tid, versions


def test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved(client):
    """Found while building the matrix: approving did not look at the checker. Now a Tessera timetable whose
    check failed (or was never checked) is refused, with the reason; the term keeps its approved version, no
    approval is logged, and a timetable that passed still approves normally (legitimate path)."""
    tid, versions = solved_term(client)
    good = versions[0]
    assert good["check_passed"] is True

    # the legitimate path still works
    assert client.post(f"/api/db/versions/{good['id']}/approve").status_code == 200

    # a draft whose independent check failed (e.g. a solver bug), and one that was never checked
    with transaction() as s:
        rows = [{"course": "EECE 901", "base_course": "EECE 901", "part": "lecture", "section": "1",
                 "days": "MWF", "start": "08:00", "end": "08:50"}]
        bad = schedules.save_version(s, tid, rows, "tessera", check={"passed": False,
                                     "problems": ["p teaches two meetings at once (MWF 08:00)"]}).id
        unchecked = schedules.save_version(s, tid, rows, "tessera", check=None).id
        dept = schedules.save_version(s, tid, rows, "department").id
        logged = s.scalar(select(ChangeLog.id).order_by(ChangeLog.id.desc()).limit(1))

    r = client.post(f"/api/db/versions/{bad}/approve")
    assert r.status_code == 422 and "checker found problems" in r.json()["detail"]
    assert "two meetings at once" in r.json()["detail"]
    r = client.post(f"/api/db/versions/{unchecked}/approve")
    assert r.status_code == 422 and "never checked" in r.json()["detail"]

    with transaction() as s:
        assert s.get(ScheduleVersion, bad).status == "draft" and s.get(ScheduleVersion, unchecked).status == "draft"
        assert s.get(Term, tid).approved_version_id == good["id"]  # the approved timetable did not change
        new = s.scalars(select(ChangeLog).where(ChangeLog.id > logged)).all()
        assert not [x for x in new if x.action == "approve"]       # nothing was approved, nothing logged

    # the department's own schedule is a reference, not solver output: it may still be approved
    assert client.post(f"/api/db/versions/{dept}/approve").status_code == 200


def test_F_found_preferences_first_keeps_soft_only_defaults_soft():
    """Found by the browser check: with the department defaults approved, "try every preference as hard"
    also hardened full-timers-first and the MWF/TR balance, which can only be soft, so the input check
    refused the whole solve. Used by the assistant's solve and by Fix when there is no A/B comparison."""
    from api.defaults import DEFAULTS
    from core.solve import solve_preferences_first
    rules = [{"id": f"D{i}", **copy.deepcopy(spec)} for i, (key, spec) in enumerate(DEFAULTS, 1)
             if spec["type"] in ("fulltime_first", "day_balance")]
    res = solve_preferences_first(copy.deepcopy(TERM), rules, time_limit=10)
    assert res["status"] != "INVALID_INPUT", res.get("errors")
    assert not set(res["preferences_tried_as_hard"]) & {r["id"] for r in rules}

"""The unified assistant: one chat for the whole term, on every tab.

Rules kept here:
- the LLM only reads and proposes (agent/assistant.py); names are hidden from it (PrivateLLM);
- an edit reaches the workspace only through Apply: every ticked change is checked first on a copy,
  then all are applied together, or none (the error says which one and why);
- a change that needs another one (e.g. assigning sections that don't exist yet) can't be applied without it;
- solve from the chat writes a DRAFT (ws["draft_result"]); using it is a person's action on the Timetable tab;
- everything applied is logged (assistant log + history); the chat is saved in the workspace, per term.
"""

from __future__ import annotations

import copy
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from agent import assistant as A
from agent.llm import LLMError
from api import models as m
from api import tools as T
from api.routes import _llm, _llm_failed, _out, _solve, _store
from api.workspace import add_usage, now, term_raw

router = APIRouter(prefix="/api/assistant")


class ChatIn(BaseModel):
    text: str = Field(min_length=1)
    focus: str | None = None   # a professor, when opened from their card


class ApplyIn(BaseModel):
    message_id: str
    change_ids: list[str]      # the ticked changes


def _chat(ws: dict) -> dict:
    a = ws.setdefault("assistant", {})
    a.setdefault("messages", [])
    a.setdefault("log", [])
    return a


def _history(msgs: list[dict]) -> list[dict]:
    out = []
    for x in msgs:
        text = x.get("text") or ""
        if x.get("proposal"):
            text += " [proposed: " + "; ".join(c["summary"] for c in x["proposal"]["changes"]) + \
                    f" -> {x['proposal']['status']}]"
        out.append({"role": x["role"], "text": text})
    return out


def proposal(ws: dict, items: list[dict]) -> dict:
    """Dry-run the proposed edits on a copy: before/after, errors, and which change needs which."""
    _, res = T.run_changes(ws, items, stop=False)
    deps = T.dependencies(ws, items, res)
    ids = [f"c{k + 1}" for k in range(len(items))]
    return {"status": "open", "changes": [
        {"id": ids[k], "tool": it["tool"], "args": it["args"], "summary": it["summary"], "ok": r["ok"],
         "error": r["error"], "diff": r["diff"], "needs": [ids[i] for i in deps[k]]}
        for k, (it, r) in enumerate(zip(items, res))]}


@router.get("/tools")
def tools() -> list[dict]:
    """The one list of actions the assistant can take."""
    return T.catalog()


@router.post("/chat", response_model=m.Workspace)
def chat(body: ChatIn, req: Request):
    s = _store(req)
    with s.lock:
        ws = copy.deepcopy(s.ws)  # reads run on this snapshot
        msgs = _chat(s.ws)["messages"]
        history = _history(msgs)
        user = {"id": uuid.uuid4().hex[:8], "role": "user", "text": body.text, "at": now(), "focus": body.focus}
        msgs.append(user)
        s.save()
    llm = _llm(req, term_raw(ws))
    try:
        out = A.turn(llm, T.catalog(), T.overview(ws), history, body.text, body.focus,
                     lambda name, args: T.call(ws, name, args))
    except (LLMError, ValueError, KeyError) as e:
        with s.lock:
            add_usage(s.ws, llm)
            _chat(s.ws)["messages"].append({"id": uuid.uuid4().hex[:8], "role": "assistant", "at": now(),
                                            "text": f"The language model did not answer properly: {e}", "error": True})
            s.save()
        raise _llm_failed(e) from None
    reply = {"id": uuid.uuid4().hex[:8], "role": "assistant", "text": out["reply"], "at": now(),
             "reads": out["reads"], "problems": out["problems"]}
    with s.lock:
        add_usage(s.ws, llm)
        if out["propose"]:
            reply["proposal"] = proposal(s.ws, out["propose"])
        _chat(s.ws)["messages"].append(reply)
        s.save()
    if out["run"]:
        try:
            res = _solve(s, (out["run"][0]["args"] or {}).get("mode", "preferences_first"), into="draft_result")
            reply["ran"] = f"Solved: {res['status']} in {(res.get('stats') or {}).get('total_seconds')} s. " \
                           "This is a draft: use it or discard it on the Timetable tab."
        except HTTPException as e:
            reply["ran"] = f"Could not solve: {e.detail}"
        with s.lock:
            s.save()
    with s.lock:
        return _out(s)


@router.post("/apply", response_model=m.Workspace)
def apply(body: ApplyIn, req: Request):
    s = _store(req)
    with s.lock:
        msg = next((x for x in _chat(s.ws)["messages"] if x["id"] == body.message_id), None)
        if not msg or not msg.get("proposal"):
            raise HTTPException(404, "no such proposal")
        p = msg["proposal"]
        if p["status"] != "open":
            raise HTTPException(409, f"this proposal was already {p['status']}")
        ticked = [c for c in p["changes"] if c["id"] in body.change_ids]
        if not ticked:
            raise HTTPException(400, "tick at least one change")
        on = {c["id"] for c in ticked}
        missing = [f"{c['id']} ({c['summary']}) needs {n}" for c in ticked for n in c["needs"] if n not in on]
        if missing:
            raise HTTPException(422, {"errors": ["Nothing applied: " + "; ".join(missing)]})
        work, res = T.run_changes(s.ws, ticked, stop=True)
        bad = [(c, r) for c, r in zip(ticked, res) if not r["ok"]]
        if bad:
            c, r = bad[0]
            raise HTTPException(422, {"errors": [f"Nothing applied: {c['id']} ({c['summary']}) failed: {r['error']}"]})
        at = now()
        work_chat = _chat(work)
        wmsg = next(x for x in work_chat["messages"] if x["id"] == body.message_id)
        for c, r in zip(ticked, res):
            work_chat["log"].append({"at": at, "change": c["summary"], "tool": c["tool"], "args": c["args"], "diff": r["diff"]})
            work["history"].append({"at": at, "change": f"assistant: {c['summary']}"})
            next(x for x in wmsg["proposal"]["changes"] if x["id"] == c["id"])["applied"] = True
        wmsg["proposal"]["status"] = "applied"
        s.replace(work)
        return _out(s)


@router.post("/dismiss/{message_id}", response_model=m.Workspace)
def dismiss(message_id: str, req: Request):
    s = _store(req)
    with s.lock:
        msg = next((x for x in _chat(s.ws)["messages"] if x["id"] == message_id and x.get("proposal")), None)
        if msg and msg["proposal"]["status"] == "open":
            msg["proposal"]["status"] = "dismissed"
            s.save()
        return _out(s)


@router.post("/clear", response_model=m.Workspace)
def clear(req: Request):
    """A new chat. The log of applied changes stays."""
    s = _store(req)
    with s.lock:
        _chat(s.ws)["messages"] = []
        s.save()
        return _out(s)


@router.post("/draft/use", response_model=m.Workspace)
def use_draft(req: Request):
    """A person chose the assistant's draft timetable: it becomes the timetable."""
    s = _store(req)
    with s.lock:
        if not s.ws.get("draft_result"):
            raise HTTPException(404, "no draft timetable")
        s.ws["result"], s.ws["draft_result"], s.ws["explanation"] = s.ws["draft_result"], None, None
        _chat(s.ws)["log"].append({"at": now(), "change": "draft timetable used (by a person)", "tool": None})
        s.save()
        return _out(s)


@router.post("/draft/discard", response_model=m.Workspace)
def discard_draft(req: Request):
    s = _store(req)
    with s.lock:
        s.ws["draft_result"] = None
        s.save()
        return _out(s)

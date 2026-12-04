"""The unified assistant: one chat for the whole term, on every tab.

Rules kept here:
- the LLM only reads and proposes (agent/assistant.py); names are hidden from it (PrivateLLM);
- an edit reaches the workspace only through Apply: every ticked change is checked first on a copy,
  then all are applied together, or none (the error says which one and why);
- a change that needs another one (e.g. assigning sections that don't exist yet) can't be applied without it;
- solve from the chat writes a DRAFT (ws["draft_result"]); using it is a person's action on the Timetable tab;
- everything applied is logged (assistant log + history); the chat is saved in the workspace, per term;
- attached documents are read by code (core/doc_reader.py) and sent as untrusted data, names hidden like the
  rest; what they lead to is still only a proposal;
- before anything is sent, names are checked (agent/names.check_names): a name that fits several professors, a
  name after a title that fits nobody, or a table cell "Last, First" that is not on the professor list is
  asked about in the chat; nothing reaches the LLM until each is settled (a professor, or hidden as
  "(unknown person)"). The answers hold for the rest of the chat. Not caught: someone who is not on the list,
  written in plain sentences without a title.
"""

from __future__ import annotations

import base64
import binascii
import copy
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from agent import assistant as A
from agent.llm import LLMError
from agent.names import Pseudonyms, apply_names, check_names
from api import models as m
from api import tools as T
from api.routes import _llm, _llm_failed, _out, _solve, _store
from api.workspace import add_usage, now, term_raw
from core.doc_reader import DocumentError, read_document

router = APIRouter(prefix="/api/assistant")


class ChatIn(BaseModel):
    text: str = ""             # may be empty when documents are attached
    focus: str | None = None   # a professor, when opened from their card
    attachments: list[str] = Field(default_factory=list)  # ids from /attach


class NamesIn(BaseModel):
    message_id: str                                   # the assistant message holding the questions
    answers: dict[str, str | None] = Field(default_factory=dict)  # name as written -> professor, or null = hide
    cancel: bool = False                              # do not send the message at all


class AttachIn(BaseModel):
    filename: str = Field(min_length=1)
    content_base64: str = Field(min_length=1)


class Attachment(BaseModel):
    id: str
    name: str
    kind: str
    pages: int | None = None
    chars: int
    truncated: bool
    warnings: list[str]


DOC_REQUEST = "Read the attached document and propose the changes it implies for this term."
DOC_CHARS_PER_TURN = 60_000   # documents sent in one turn, newest first


def _meta(a: dict) -> dict:
    return {k: a[k] for k in ("id", "name", "kind", "pages", "chars", "truncated", "warnings")}


def _documents(chat: dict, msgs: list[dict], now_ids: list[str]) -> list[dict]:
    """This message's documents, then those attached in the recent turns (follow-ups can refer to them),
    within DOC_CHARS_PER_TURN."""
    files = chat.get("attachments") or {}
    earlier = [a["id"] for x in reversed(msgs[-A.HISTORY_TURNS:]) if x["role"] == "user"
               for a in x.get("attachments") or []]
    out, used, seen = [], 0, set()
    for i in now_ids + earlier:
        a = files.get(i)
        if not a or i in seen or used + len(a["text"]) > DOC_CHARS_PER_TURN:
            continue
        seen.add(i)
        used += len(a["text"])
        out.append({**a, "earlier": i not in now_ids})
    return out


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
        if x.get("names"):  # a name question is between the person and the app, not part of the conversation
            continue
        text = x.get("text") or (DOC_REQUEST if x.get("attachments") else "")
        if x.get("attachments"):
            text += " [attached: " + ", ".join(a["name"] for a in x["attachments"]) + "]"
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


@router.post("/attach", response_model=Attachment)
def attach(body: AttachIn, req: Request):
    """Read a document (PDF, Word, PowerPoint, Excel, CSV, text, e-mail, HTML) into text, kept with the chat
    until it is sent with a message. Nothing goes to the language model here."""
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Could not read this file: the upload was damaged") from None
    try:
        d = read_document(body.filename, data)
    except DocumentError as e:
        raise HTTPException(422, f"Could not read {body.filename}: {e}") from None
    a = {"id": uuid.uuid4().hex[:8], "name": d.name, "kind": d.kind, "pages": d.pages, "chars": len(d.text),
         "truncated": d.truncated, "warnings": d.warnings, "text": d.text, "at": now()}
    s = _store(req)
    with s.lock:
        _chat(s.ws).setdefault("attachments", {})[a["id"]] = a
        s.save()
    return _meta(a)


@router.delete("/attach/{attachment_id}")
def unattach(attachment_id: str, req: Request) -> dict:
    """Remove a document that was attached but not sent yet."""
    s = _store(req)
    with s.lock:
        chat = _chat(s.ws)
        sent = any(a["id"] == attachment_id for x in chat["messages"] for a in x.get("attachments") or [])
        if not sent and (chat.get("attachments") or {}).pop(attachment_id, None):
            s.save()
    return {"removed": not sent}


@router.post("/chat", response_model=m.Workspace)
def chat(body: ChatIn, req: Request):
    text = body.text.strip()
    if not text and not body.attachments:
        raise HTTPException(422, "Write a message or attach a document")
    s = _store(req)
    with s.lock:
        chat_ = _chat(s.ws)
        files = chat_.get("attachments") or {}
        unknown = [i for i in body.attachments if i not in files]
        if unknown:
            raise HTTPException(422, "That attachment is gone; attach the file again")
        user = {"id": uuid.uuid4().hex[:8], "role": "user", "text": text, "at": now(), "focus": body.focus,
                **({"attachments": [_meta(files[i]) for i in dict.fromkeys(body.attachments)]} if body.attachments else {})}
        chat_["messages"].append(user)
        s.save()
    return _respond(req, s, user["id"])


@router.post("/names", response_model=m.Workspace)
def answer_names(body: NamesIn, req: Request):
    """Settle the names the app asked about, then send the message (or cancel it)."""
    s = _store(req)
    with s.lock:
        chat_ = _chat(s.ws)
        msgs = chat_["messages"]
        i = next((k for k, x in enumerate(msgs) if x["id"] == body.message_id and x.get("names")), None)
        if i is None:
            raise HTTPException(404, "no such name question")
        q = msgs[i]["names"]
        if q["status"] != "open":
            raise HTTPException(409, f"these names were already {q['status']}")
        user_id = next(x["id"] for x in reversed(msgs[:i]) if x["role"] == "user")
        if body.cancel:
            q["status"] = "cancelled"
            s.save()
            return _out(s)
        asked = {x["text"]: x for x in q["questions"]}
        missing = [t for t in asked if t not in body.answers]
        if missing:
            raise HTTPException(422, "Answer every name first: " + ", ".join(missing))
        for t, who in body.answers.items():
            if t not in asked:
                continue
            if who is not None and who not in s.ws["instructors"]:
                raise HTTPException(422, f"{who} is not in the professor list")
            chat_.setdefault("names_answered", {})[t] = who
        q["status"] = "answered"
        q["answers"] = {t: body.answers[t] for t in asked}
        s.save()
    return _respond(req, s, user_id)


def _respond(req: Request, s, user_id: str):
    """Answer the user message `user_id`: first settle unclear names (nothing goes to the LLM until then),
    then run the turn."""
    with s.lock:
        ws = copy.deepcopy(s.ws)  # reads run on this snapshot
        chat_ = _chat(ws)
        msgs = chat_["messages"]
        k = next(i for i, x in enumerate(msgs) if x["id"] == user_id)
        user, before = msgs[k], msgs[:k]
        ids = [a["id"] for a in user.get("attachments") or []]
        documents = _documents(chat_, before, ids)
        answered = chat_.get("names_answered") or {}
    names = Pseudonyms.from_term(term_raw(ws))
    text = apply_names(user.get("text") or "", answered)
    documents = [{**d, "text": apply_names(d["text"], answered)} for d in documents]
    # answers apply to what the person wrote; the assistant's own replies already carry the resolved names
    history = [{**h, "text": apply_names(h["text"], answered) if h["role"] == "user" else h["text"]}
               for h in _history(before)]
    questions, seen = [], set()
    for where, t in [("your message", text)] + [(d["name"], d["text"]) for d in documents]:
        for q in check_names(names, t):
            if q["text"] not in seen:
                seen.add(q["text"])
                questions.append({**q, "where": where})
    if questions:  # ask first; nothing is sent
        with s.lock:
            _chat(s.ws)["messages"].append({
                "id": uuid.uuid4().hex[:8], "role": "assistant", "at": now(),
                "text": "Before anything is sent, tell me who these names are. A name you hide is sent as "
                        "'(unknown person)'.",
                "names": {"status": "open", "questions": questions}})
            s.save()
            return _out(s)
    llm = _llm(req, term_raw(ws))
    try:
        out = A.turn(llm, T.catalog(), T.overview(ws), history, text or DOC_REQUEST, user.get("focus"),
                     lambda name, args: T.call(ws, name, args), documents,
                     lambda items: [(i, r["error"]) for i, r in enumerate(T.run_changes(ws, items, stop=False)[1])
                                    if not r["ok"]])
    except (LLMError, ValueError, KeyError) as e:
        with s.lock:
            add_usage(s.ws, llm)
            _chat(s.ws)["messages"].append({"id": uuid.uuid4().hex[:8], "role": "assistant", "at": now(),
                                            "text": f"The language model did not answer properly: {e}", "error": True})
            s.save()
        raise _llm_failed(e) from None
    reply = {"id": uuid.uuid4().hex[:8], "role": "assistant", "text": out["reply"], "at": now(),
             "reads": out["reads"], "problems": out["problems"], **({"repaired": True} if out.get("repaired") else {})}
    with s.lock:
        add_usage(s.ws, llm)
        items = out["propose"]
        if items:  # a change that would change nothing is noise: leave it out and say so
            _, res = T.run_changes(s.ws, items, stop=False)
            idle = [it["summary"] for it, r in zip(items, res) if r["ok"] and not r.get("changed", True)]
            items = [it for it, r in zip(items, res) if not (r["ok"] and not r.get("changed", True))]
            if idle:
                reply["problems"] = reply["problems"] + [f"left out (would change nothing): {'; '.join(idle)}"]
        if items:
            reply["proposal"] = proposal(s.ws, items)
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
        _chat(s.ws)["attachments"] = {}
        _chat(s.ws)["names_answered"] = {}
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

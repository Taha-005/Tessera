"""LLM call log and its metrics.

`agent/llm.py` `OpenRouterLLM(on_call=...)` calls a function once per call, failures included. Point it at
`recorder(term_id)` to keep every call here:

    llm = PrivateLLM(OpenRouterLLM(on_call=db.llm_log.recorder("202710")), names)

`sent_text` is what the client was given to send: behind PrivateLLM that is the masked text (P01... instead
of professor names).

Data foundation B6: the app builds every client through `private_llm(app, names)` (always behind PrivateLLM,
recorder attached for the current term). With `names`, each call also gets one `llm_call_code` row per code
its text held (P01 -> the person it stood for). That mapping stays in the database: the provider only ever
receives the masked text.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.engine import transaction
from db.models import LlmCall, LlmCallCode
from db.reference import now_iso

FIELDS = ("step", "model", "seconds", "prompt_tokens", "completion_tokens", "cost_usd", "ok", "error", "retries",
          "sent_text")


def add_call(s: Session, info: dict, term_id: str | None = None) -> LlmCall:
    c = LlmCall(at=now_iso(), term_id=term_id, **{k: info.get(k) for k in FIELDS if info.get(k) is not None})
    c.ok = bool(info.get("ok"))
    if not c.ok and not c.error:
        c.error = "failed (no reason given)"
    s.add(c)
    s.flush()
    return c


CODE = re.compile(r"\bP\d{2,}\b")


def add_codes(s: Session, call: LlmCall, codes: dict[str, int | None]) -> list[LlmCallCode]:
    """The codes (P01...) the call's text held -> the person each stood for (None: no person matched)."""
    found = sorted(set(CODE.findall(call.sent_text or "")) & set(codes))
    rows = [LlmCallCode(call_id=call.id, code=c, person_id=codes[c]) for c in found]
    s.add_all(rows)
    s.flush()
    return rows


def recorder(term_id: str | None = None, engine=None, names=None, people: dict | None = None) -> Callable[[dict], None]:
    """A callback for OpenRouterLLM(on_call=...): each call is saved in its own small transaction.
    `names` (agent.names.Pseudonyms, optional): also keep which person each code in the text stood for;
    `people` = the term's {name: {"last", "first"}} map, to find the person (else the name as written)."""
    def record(info: dict) -> None:
        with transaction(engine) as s:
            c = add_call(s, info, term_id)
            if names is not None and getattr(names, "name_of", None):
                from db.workspace import match_instructors
                shown = list(names.name_of.values())
                pid = match_instructors(s, {"instructors": shown, "people": people or {}, "cards": {}})
                add_codes(s, c, {code: pid.get(n) for code, n in names.name_of.items()})
    return record


def private_llm(app, names):
    """The app's LLM client: `app.state.llm_factory()`, always behind PrivateLLM (names -> codes), with the
    recorder attached for the current term when the client takes one (`on_call`, as OpenRouterLLM does)."""
    from agent.names import PrivateLLM
    inner = app.state.llm_factory()
    if hasattr(inner, "on_call"):
        store = app.state.store
        with store.lock:
            term_id = store.current()[0]
            people = dict(store.ws.get("people") or {})
        inner.on_call = recorder(term_id, names=names, people=people)
    return PrivateLLM(inner, names)


def codes(s: Session, call_id: int) -> list[dict]:
    return [{"code": r.code, "person_id": r.person_id}
            for r in s.scalars(select(LlmCallCode).where(LlmCallCode.call_id == call_id).order_by(LlmCallCode.code))]


def calls(s: Session, term_id: str | None = None, limit: int = 100) -> list[dict]:
    q = select(LlmCall).order_by(LlmCall.id.desc()).limit(max(1, min(limit, 1000)))
    if term_id:
        q = q.where(LlmCall.term_id == term_id)
    return [{"id": c.id, "at": c.at, "term_id": c.term_id, **{k: getattr(c, k) for k in FIELDS}} for c in s.scalars(q)]


def _stats(rows: list[LlmCall]) -> dict:
    n = len(rows)
    secs = [r.seconds for r in rows if r.seconds is not None]
    return {"calls": n, "cost_usd": round(sum(r.cost_usd or 0 for r in rows), 6),
            "prompt_tokens": sum(r.prompt_tokens or 0 for r in rows),
            "completion_tokens": sum(r.completion_tokens or 0 for r in rows),
            "avg_seconds": round(sum(secs) / len(secs), 3) if secs else None,
            "slowest_seconds": round(max(secs), 3) if secs else None,
            "failures": sum(not r.ok for r in rows), "failure_rate": round(sum(not r.ok for r in rows) / n, 3) if n else 0,
            "retried_calls": sum(r.retries > 0 for r in rows), "retries": sum(r.retries for r in rows),
            "retry_rate": round(sum(r.retries > 0 for r in rows) / n, 3) if n else 0}


def metrics(s: Session, term_id: str | None = None) -> dict:
    """Cost and calls per term and step; average and slowest seconds per step; failure and retry rates."""
    q = select(LlmCall)
    if term_id:
        q = q.where(LlmCall.term_id == term_id)
    rows = list(s.scalars(q))
    by_term_step: dict[tuple, list] = {}
    by_step: dict[str, list] = {}
    for r in rows:
        by_term_step.setdefault((r.term_id, r.step), []).append(r)
        by_step.setdefault(r.step, []).append(r)
    return {"total": _stats(rows),
            "by_step": [{"step": k, **_stats(v)} for k, v in sorted(by_step.items())],
            "by_term_step": [{"term_id": t, "step": st, **_stats(v)}
                             for (t, st), v in sorted(by_term_step.items(), key=lambda x: (x[0][0] or "", x[0][1]))]}


def usage(s: Session, term_id: str, legacy: dict | None = None) -> dict:
    """The term's AI usage in the shape the app has always shown (`Workspace.usage`), computed from
    `llm_call`: calls and seconds of the calls that answered, tokens and cost of all; plus what an entry
    stored before B7 had counted itself (`legacy`)."""
    rows = list(s.scalars(select(LlmCall).where(LlmCall.term_id == term_id)))
    ok = [r for r in rows if r.ok]
    old = legacy or {}
    return {"calls": len(ok) + int(old.get("calls") or 0),
            "prompt_tokens": sum(r.prompt_tokens or 0 for r in rows) + int(old.get("prompt_tokens") or 0),
            "completion_tokens": sum(r.completion_tokens or 0 for r in rows) + int(old.get("completion_tokens") or 0),
            "cost_usd": round(sum(r.cost_usd or 0 for r in rows) + float(old.get("cost_usd") or 0), 6),
            "seconds": round(sum(r.seconds or 0 for r in ok) + float(old.get("seconds") or 0), 2)}


def entry_usage(ws) -> dict | None:
    """`usage` for a workspace entry loaded from the database (None for anything else, or on any error)."""
    term_id = getattr(ws, "term_id", None)
    if not term_id:
        return None
    try:
        with transaction() as s:
            return usage(s, term_id, (getattr(ws, "legacy", None) or {}).get("usage"))
    except Exception:  # noqa: BLE001 - the view never fails on the usage line
        return None

"""Professor cards (release 3): one card per professor with a notes box and fields.

Fields produce the SAME rules the notes would (one source of truth); they show in the Rules tab with
source "professor card: <name>". A field edited by hand is approved at once (no LLM call); a field
filled from the notes waits for approval in the review list. "Can teach" edits course.pool directly,
the same list the Courses tab shows.

Card shape in the workspace:  ws["cards"][name] = {
    "notes": str, "status": "idle" | "reading" | "done" | "needs" | "failed", "error": str | None,
    "fields": {"days": ["TR"], "not_before": "10:00", "not_after": "16:00", "window_days": "MWF",
               "blocked": [{"days": "F", "start": "12:00", "end": "14:00"}],
               "preference": {"kind": "mornings" | "afternoons" | "days", "days": ["MWF"], "weight": 3},
               "max_load": 4, "counts": {"EECE 230": {"max": 2}}},
    "from": {"<field>": "notes" | "hand" | "approved"}}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from api import models as m
from api.workspace import next_id, rule_problems, view

router = APIRouter(prefix="/api/cards")
FIELDS = ("days", "not_before", "not_after", "window_days", "blocked", "preference", "max_load", "counts", "can_teach")


class CardIn(BaseModel):
    notes: str | None = None
    fields: dict[str, Any] | None = None   # fields edited by hand (None value = clear the field)
    can_teach: list[str] | None = None     # full list of course ids this person can teach


def empty_card() -> dict:
    return {"notes": "", "status": "idle", "error": None, "fields": {}, "from": {}}


def card(ws: dict, name: str) -> dict:
    return ws.setdefault("cards", {}).setdefault(name, empty_card())


def field_rules(name: str, f: dict) -> list[tuple[str, dict]]:
    """(field, constraint) pairs for one card. Code, not LLM: the same rule types the agent uses."""
    out = []
    if f.get("days"):
        out.append(("days", {"type": "instructor_days", "hard": True,
                             "params": {"instructor_id": name, "allowed_patterns": f["days"]}}))
    if f.get("not_before") or f.get("not_after"):
        p = {"instructor_id": name}
        if f.get("not_before"):
            p["earliest"] = f["not_before"]
        if f.get("not_after"):
            p["latest"] = f["not_after"]
        if f.get("window_days"):
            p["days"] = f["window_days"]
        out.append(("not_before", {"type": "instructor_time_window", "hard": True, "params": p}))
    for b in f.get("blocked") or []:
        out.append(("blocked", {"type": "instructor_blocked", "hard": True,
                                "params": {"instructor_id": name, "days": b["days"], "start": b["start"], "end": b["end"]}}))
    pref = f.get("preference") or {}
    w = int(pref.get("weight") or 3)
    if pref.get("kind") == "mornings":
        out.append(("preference", {"type": "instructor_time_window", "hard": False, "weight": w,
                                   "params": {"instructor_id": name, "latest": "12:00"}}))
    elif pref.get("kind") == "afternoons":
        out.append(("preference", {"type": "instructor_time_window", "hard": False, "weight": w,
                                   "params": {"instructor_id": name, "earliest": "12:00"}}))
    elif pref.get("kind") == "days" and pref.get("days"):
        out.append(("preference", {"type": "instructor_days", "hard": False, "weight": w,
                                   "params": {"instructor_id": name, "allowed_patterns": pref["days"]}}))
    if f.get("max_load") is not None:
        out.append(("max_load", {"type": "max_load", "hard": True,
                                 "params": {"instructor_id": name, "max": int(f["max_load"])}}))
    for course, cnt in (f.get("counts") or {}).items():
        key = "exact" if cnt.get("exact") is not None else "max"
        out.append(("counts", {"type": "teach_count", "hard": True,
                               "params": {"instructor_id": name, "course_id": course, key: int(cnt[key])}}))
    return out


def sync_rules(ws: dict, name: str) -> None:
    """Rebuild this card's rules from its fields (keeps ids stable where the field is unchanged)."""
    c = card(ws, name)
    old = {(r.get("card_field"), str(sorted(r["params"].items()))): r for r in ws["rules"] if r.get("card") == name}
    ws["rules"] = [r for r in ws["rules"] if r.get("card") != name]
    for fld, con in field_rules(name, c["fields"]):
        key = (fld, str(sorted(con["params"].items())))
        status = "pending" if c["from"].get(fld) == "notes" else "approved"
        prev = old.get(key)
        rule = {**con, "id": prev["id"] if prev else next_id(ws, "P"), "source": f"professor card: {name}",
                "origin": "card", "card": name, "card_field": fld, "status": status}
        if not rule["hard"]:
            rule["weight"] = con["weight"]
        ws["rules"].append(rule)


def set_pools(ws: dict, name: str, courses: list[str]) -> None:
    want = set(courses)
    known = {c["id"] for c in ws["courses"]}
    bad = want - known
    if bad:
        raise HTTPException(422, f"unknown course(s): {', '.join(sorted(bad))}")
    for c in ws["courses"]:
        pool = list(c.get("pool") or [])
        if c["id"] in want and name not in pool:
            pool.append(name)
        if c["id"] not in want and name in pool:
            pool.remove(name)
        c["pool"] = pool
    if name not in ws["instructors"]:
        ws["instructors"].append(name)


@router.put("/{name}", response_model=m.Workspace)
def put_card(name: str, body: CardIn, req: Request):
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        c = card(ws, name)
        if body.notes is not None:
            c["notes"] = body.notes
            if not body.notes.strip():  # no notes: nothing left to review on this card
                c.update(status="idle", questions=[], other=[], read_notes=None, error=None)
        if body.fields is not None:
            for k, v in body.fields.items():
                if k not in FIELDS:
                    raise HTTPException(422, f"unknown field {k!r}")
                if v in (None, "", [], {}):
                    c["fields"].pop(k, None)
                    c["from"].pop(k, None)
                else:
                    c["fields"][k] = v
                    c["from"][k] = "hand"
            if "not_after" in body.fields or "window_days" in body.fields:
                c["from"]["not_before"] = "hand"  # one time-window rule covers all three boxes
            sync_rules(ws, name)
            errs = [e for r in ws["rules"] if r.get("card") == name for e in rule_problems(r, ws)]
            if errs:
                raise HTTPException(422, {"errors": errs})
        if body.can_teach is not None:
            set_pools(ws, name, body.can_teach)
        s.save()
        return view(ws)


@router.post("/{name}/approve", response_model=m.Workspace)
def approve_card(name: str, req: Request):
    """Approve every field this card got from its notes (the review list's 'Approve')."""
    s = req.app.state.store
    with s.lock:
        _approve(s.ws, name)
        s.save()
        return view(s.ws)


# ------------------------------------------------------------------ Read all (background) + review

import threading  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from agent.cards_read import clean_fields, prompt, repair_prompt  # noqa: E402
from agent.llm import LLMError  # noqa: E402
from agent.names import PrivateLLM, Pseudonyms  # noqa: E402
from api.workspace import add_usage, term_raw  # noqa: E402
from core.term import components  # noqa: E402

BATCH, PARALLEL = 5, 3


def card_checks(ws: dict) -> dict[str, list[str]]:
    """Contradictions found by code, e.g. 'only TR' for someone whose courses only meet MWF."""
    kinds = ws["slot_kinds"]
    out: dict[str, list[str]] = {}
    for name, c in (ws.get("cards") or {}).items():
        days = c["fields"].get("days")
        if not days:
            continue
        if set("".join(days)) >= set("MTWRF"):  # e.g. [MW, TR, MWF] for "not Fridays": restricts nothing
            out.setdefault(name, []).append(
                f"the days field ({' or '.join(days)}) allows every weekday, so it restricts nothing: check the notes")
        teach = [x for x in ws["courses"] if name in (x.get("pool") or [])]
        teach += [x for x in ws["courses"] if x["id"] in (c["fields"].get("can_teach") or []) and x not in teach]
        for course in teach:
            main = components(course)[0]
            pats = {p for k in main["slot_kinds"] if k in kinds for p in kinds[k]["day_patterns"]}
            if pats and not any(set(p) <= set(d) for p in pats for d in days):
                out.setdefault(name, []).append(
                    f"{name} can only teach on {'/'.join(days)}, but {course['id']} only meets {'/'.join(sorted(pats))}")
    return out


def _apply(ws: dict, name: str, item: dict) -> None:
    c = card(ws, name)
    for k, v in item["fields"].items():
        if c["from"].get(k) == "hand":
            continue  # never overwrite what the person typed in a field
        c["fields"][k] = v
        c["from"][k] = "notes"
    c["questions"] = [q for q in item.get("questions") or [] if q]
    c["other"] = [o for o in item.get("other") or [] if o]
    c["read_notes"] = c["notes"]
    c["status"] = "needs" if c["questions"] or c["other"] else "done"
    c["error"] = None
    sync_rules(ws, name)


def _valid(ws: dict, name: str, fields: dict) -> list[str]:
    courses = {x["id"] for x in ws["courses"]}
    cleaned, problems = clean_fields(fields, courses)
    if problems:
        return problems
    trial = {**ws, "rules": []}
    for _fld, con in field_rules(name, cleaned):
        problems += rule_problems({**con, "id": "x"}, trial)
    return problems


def _read_batch(app, names: list[str]) -> None:
    s = app.state.store
    with s.lock:
        ws = s.ws
        term = term_raw(ws)
        courses = [c["id"] for c in ws["courses"]]
        hide = Pseudonyms.from_term(term)
        todo = []
        for n in names:
            c = card(ws, n)
            unclear = hide.scan(c["notes"])
            if unclear:  # a name we can't hide safely: ask first, send nothing
                c.update(status="needs", questions=[u["question"] for u in unclear], other=[])
            else:
                todo.append({"code": hide.code.get(n, n), "notes": c["notes"], "name": n})
        s.save()
    if not todo:
        return

    def call(items, repair_errors=None):
        llm = PrivateLLM(app.state.llm_factory(), hide)
        try:
            msgs = (repair_prompt({"code": items[0]["code"], "notes": items[0]["notes"]}, repair_errors, courses)
                    if repair_errors else prompt([{"code": i["code"], "notes": i["notes"]} for i in items], courses))
            return llm.chat_json(msgs, step="cards")
        finally:
            with s.lock:
                add_usage(s.ws, llm)

    def finish(item, got):
        with s.lock:
            errs = _valid(s.ws, item["name"], got.get("fields") or {})
        if errs:  # one repair round, this card alone
            try:
                out = call([item], errs)
                got = next(iter(out.get("cards") or [out]), {})
                with s.lock:
                    errs = _valid(s.ws, item["name"], got.get("fields") or {})
            except Exception as e:  # noqa: BLE001 - whatever went wrong, the card must not hang
                errs = [f"{type(e).__name__}: {e}"]
        with s.lock:
            if errs:
                card(s.ws, item["name"]).update(status="failed", error="; ".join(errs)[:300])
            else:
                cleaned, _ = clean_fields(got.get("fields") or {}, {x["id"] for x in s.ws["courses"]})
                _apply(s.ws, item["name"], {**got, "fields": cleaned})
            s.save()

    try:
        out = call(todo)
        by_name = {x.get("code"): x for x in out.get("cards") or []}  # codes come back as names (unmasked)
        missing = [i["code"] for i in todo if i["name"] not in by_name]
        if missing:
            raise KeyError(f"no answer for {', '.join(missing)}")
        for item in todo:
            finish(item, by_name[item["name"]])
    except Exception:  # noqa: BLE001 - the batch failed: retry each card on its own
        for item in todo:
            with s.lock:
                if card(s.ws, item["name"]).get("status") != "reading":
                    continue
            try:
                out = call([item])
                finish(item, next(iter(out.get("cards") or [out]), {}))
            except Exception as e:  # noqa: BLE001
                with s.lock:
                    card(s.ws, item["name"]).update(status="failed", error=f"{type(e).__name__}: {e}"[:300])
                    s.save()


def _start(app, names: list[str], wait: bool = False) -> None:
    batches = [names[i:i + BATCH] for i in range(0, len(names), BATCH)]

    def run():
        with ThreadPoolExecutor(PARALLEL) as pool:
            list(pool.map(lambda b: _read_batch(app, b), batches))
    if wait or getattr(app.state, "read_inline", False):  # tests: run in the request
        run()
    else:
        threading.Thread(target=run, daemon=True).start()


@router.post("/read-all", response_model=m.Workspace)
def read_all(req: Request):
    """Read every card whose notes are new or changed, in the background (cards fill as results arrive)."""
    s = req.app.state.store
    with s.lock:
        todo = [n for n, c in (s.ws.get("cards") or {}).items()
                if c.get("notes", "").strip() and c.get("status") != "reading"
                and (c.get("read_notes") != c["notes"] or c.get("status") == "failed")]
        for n in todo:
            card(s.ws, n).update(status="reading", error=None)
        s.save()
    if todo:
        _start(req.app, todo)
    with s.lock:
        return view(s.ws)


@router.post("/{name}/read", response_model=m.Workspace)
def read_one(name: str, req: Request):
    """Read (or retry) one card."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if not c["notes"].strip():
            raise HTTPException(400, "This card has no notes to read.")
        c.update(status="reading", error=None)
        s.save()
    _start(req.app, [name])
    with s.lock:
        return view(s.ws)


@router.post("/approve-ready", response_model=m.Workspace)
def approve_ready(req: Request):
    """Approve every card that was read with no question, no leftover note and no contradiction."""
    s = req.app.state.store
    with s.lock:
        bad = card_checks(s.ws)
        for n, c in (s.ws.get("cards") or {}).items():
            if c.get("status") == "done" and n not in bad and "notes" in c["from"].values():
                _approve(s.ws, n)
        s.save()
        return view(s.ws)


def _approve(ws: dict, name: str) -> None:
    c = card(ws, name)
    if c["from"].get("can_teach") == "notes" and c["fields"].get("can_teach"):
        mine = [x["id"] for x in ws["courses"] if name in (x.get("pool") or [])]
        set_pools(ws, name, list(dict.fromkeys(mine + c["fields"]["can_teach"])))
        c["fields"].pop("can_teach")
        c["from"].pop("can_teach")
    c["from"] = {k: ("approved" if v == "notes" else v) for k, v in c["from"].items()}
    sync_rules(ws, name)


# ------------------------------------------------------------------ paste one big text -> cards

import re  # noqa: E402

from agent.names import mentions  # noqa: E402

_SENT = re.compile(r"(?<=[.!?;])\s+|\n+")


class PasteIn(BaseModel):
    text: str


def split_text(text: str, hide: Pseudonyms) -> tuple[dict[str, list[str]], list[str], list[dict]]:
    """Split by code (no LLM): -> ({professor: sentences}, general sentences, unclear names).
    A sentence naming no one right after one naming exactly one person ("He also ...") goes to that person;
    a blank line ends that carry-over. A sentence naming several people goes to each of them."""
    per: dict[str, list[str]] = {}
    general: list[str] = []
    unclear: list[dict] = []
    for para in re.split(r"\n\s*\n", text):
        last: str | None = None
        for sent in (x.strip() for x in _SENT.split(para)):
            if not sent:
                continue
            who, problems = mentions(hide, sent)
            if problems:
                unclear += [{"text": sent, "question": p["question"]} for p in problems]
                last = None
                continue
            if who:
                for n in who:
                    per.setdefault(n, []).append(sent)
                last = next(iter(who)) if len(who) == 1 else None
            elif last:
                per[last].append(sent)
            else:
                general.append(sent)
    return per, general, unclear


@router.post("/paste", response_model=m.Workspace)
def paste(body: PasteIn, req: Request):
    """One big text about many professors -> each sentence added to the right card's notes (by code).
    Sentences about nobody go to the general notes (Rules tab); unclear names are listed for review."""
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        hide = Pseudonyms.from_term(term_raw(ws))
        per, general, unclear = split_text(body.text, hide)
        for name, sents in per.items():
            c = card(ws, name)
            c["notes"] = (c["notes"].rstrip() + "\n" if c["notes"].strip() else "") + " ".join(sents)
            if c.get("status") in ("idle", "done"):
                c["status"] = "idle"
        if general:
            ws["notes"] = (ws["notes"].rstrip() + "\n" if ws["notes"].strip() else "") + "\n".join(general)
        ws["paste_report"] = {"cards": {n: len(v) for n, v in per.items()}, "general": general, "unclear": unclear}
        s.save()
        return view(ws)

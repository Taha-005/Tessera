"""Professor cards (release 3): one card per professor with a notes box and fields.

Fields produce the SAME rules the notes would (one source of truth); they show in the Rules tab with
source "professor card: <name>". A field edited by hand is approved at once (no LLM call); a field
filled from the notes waits for approval in the review list. "Can teach" edits course.pool directly,
the same list the Courses tab shows.

Card shape in the workspace:  ws["cards"][name] = {
    "notes": str, "status": "idle" | "reading" | "done" | "needs" | "failed", "error": str | None,
    "fields": {"days": ["TR"], "slots": [{"days": "TR", "start": "09:30", "end": "10:45"}]  (empty = any time),
               "blocked": [{"days": "F", "start": "12:00", "end": "14:00"}],
               "preference": {"kind": "mornings" | "afternoons" | "days", "days": ["MWF"], "weight": 3},
               "max_load": 4, "counts": {"EECE 230": {"max": 2}}},
    "from": {"<field>": "notes" | "hand" | "approved"}}
"""

from __future__ import annotations

import re

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from api import models as m
from api.workspace import next_id, now, rule_problems, save_logged, view

router = APIRouter(prefix="/api/cards")
FIELDS = ("days", "slots", "blocked", "preference", "max_load", "counts", "can_teach", "max_students")
CARD_ATTRS = ("rank", "employment")  # read from notes like fields; approving them sets the card header


class CardIn(BaseModel):
    notes: str | None = None
    fields: dict[str, Any] | None = None   # fields edited by hand (None value = clear the field)
    can_teach: list[str] | None = None     # full list of course ids this person can teach
    rank: str | None = None                # "" clears (back to the faculty list's rank)
    employment: Literal["Full-time", "Part-time", ""] | None = None
    target_load: int | Literal[""] | None = None  # the department's target load ("" clears)


def empty_card() -> dict:
    return {"notes": "", "status": "idle", "error": None, "fields": {}, "from": {}}


def card(ws: dict, name: str) -> dict:
    return ws.setdefault("cards", {}).setdefault(name, empty_card())


OLD_WINDOW = ("not_before", "not_after", "window_days")


def migrate_history(c: dict) -> None:
    """Notes are kept: each read moves the new text into history (with a date) and the box starts empty.
    Old cards: the text read before goes to history; text typed since stays in the box for the next read."""
    if "history" in c:
        return
    c["history"] = []
    old, cur = (c.get("read_notes") or "").strip(), (c.get("notes") or "").strip()
    if old:
        c["history"].append({"text": old, "at": None})
    if cur and cur == old:
        c["notes"] = ""


def texts(c: dict) -> list[str]:
    """Everything written about this person: the note history, then the box (not read yet)."""
    return [h["text"] for h in c.get("history") or []] + ([c["notes"].strip()] if (c.get("notes") or "").strip() else [])


def commit_notes(c: dict) -> None:
    """Before a read: the box's text joins the history (dated); old text stays visible."""
    if (c.get("notes") or "").strip():
        c.setdefault("history", []).append({"text": c["notes"].strip(), "at": now()})
        c["notes"] = ""


def migrate_card(c: dict) -> bool:
    """Old "not before / after (on days)" fields -> one available slot. Days: the window's own days, else the
    card's Days field, else every weekday; a missing start is 08:00, a missing end 20:00."""
    f = c.get("fields") or {}
    if not any(k in f for k in OLD_WINDOW):
        return False
    if f.get("not_before") or f.get("not_after"):
        days = f.get("window_days") or "".join(d for d in "MTWRF" if any(d in p for p in f.get("days") or [])) or "MTWRF"
        f["slots"] = [*(f.get("slots") or []), {"days": days, "start": f.get("not_before") or "08:00",
                                                "end": f.get("not_after") or "20:00"}]
        if "not_before" in c.get("from", {}):
            c["from"]["slots"] = c["from"]["not_before"]
    for k in OLD_WINDOW:
        f.pop(k, None)
        c.get("from", {}).pop(k, None)
    return True


def migrate_cards(ws: dict) -> None:
    for name, c in (ws.get("cards") or {}).items():
        migrate_history(c)
        if migrate_card(c):
            sync_rules(ws, name)


def field_rules(name: str, f: dict) -> list[tuple[str, dict]]:
    """(field, constraint) pairs for one card. Code, not LLM: the same rule types the agent uses."""
    out = []
    if f.get("days"):
        out.append(("days", {"type": "instructor_days", "hard": True,
                             "params": {"instructor_id": name, "allowed_patterns": f["days"]}}))
    if f.get("slots"):
        out.append(("slots", {"type": "instructor_windows", "hard": True,
                              "params": {"instructor_id": name, "windows": [dict(w) for w in f["slots"]]}}))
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
        if cnt.get("exact") is None and cnt.get("max") is None:
            continue  # only a max students: no count rule (the seat math uses it)
        key = "exact" if cnt.get("exact") is not None else "max"
        out.append(("counts", {"type": "teach_count", "hard": True,
                               "params": {"instructor_id": name, "course_id": course, key: int(cnt[key])}}))
    return out


def card_patch(rule: dict, fields: dict, teaches: list[str] | None = None) -> dict | None:
    """The card fields that say the same as this rule (the reverse of field_rules), or None when the card has no
    field for it. Merged with what the card already has: a blocked time is added, a count keeps max students."""
    p, hard, t = rule.get("params") or {}, rule.get("hard", True), rule.get("type")
    if not p.get("instructor_id") or rule.get("scope") == "permanent":
        return None  # a permanent rule is copied to the next term; a card is this term only
    keys = set(p) - {"instructor_id"}
    if t == "instructor_days" and keys == {"allowed_patterns"} and p["allowed_patterns"]:
        if hard:
            return {"days": list(p["allowed_patterns"])}
        return {"preference": {"kind": "days", "days": list(p["allowed_patterns"]), "weight": int(rule.get("weight") or 3)}}
    if not hard:
        if t == "instructor_time_window" and keys == {"latest"} and p["latest"] == "12:00":
            return {"preference": {"kind": "mornings", "weight": int(rule.get("weight") or 3)}}
        if t == "instructor_time_window" and keys == {"earliest"} and p["earliest"] == "12:00":
            return {"preference": {"kind": "afternoons", "weight": int(rule.get("weight") or 3)}}
        return None
    if t == "instructor_windows" and keys == {"windows"} and p["windows"]:
        return {"slots": [dict(w) for w in p["windows"]]}
    if t == "instructor_blocked" and keys == {"days", "start", "end"}:
        new = {"days": p["days"], "start": p["start"], "end": p["end"]}
        have = [dict(b) for b in fields.get("blocked") or []]
        return {"blocked": have + ([new] if new not in have else [])}
    if t == "max_load" and keys == {"max"}:
        return {"max_load": int(p["max"])}
    if t == "teach_count" and "course_id" in keys and len(keys) == 2 and keys & {"max", "exact"} \
            and (teaches is None or p["course_id"] in teaches):  # the card shows counts only for courses it lists
        k = "exact" if "exact" in keys else "max"
        counts = {c: dict(v) for c, v in (fields.get("counts") or {}).items()}
        one = {x: v for x, v in counts.get(p["course_id"], {}).items() if x not in ("max", "exact")}
        counts[p["course_id"]] = {**one, k: int(p[k])}
        return {"counts": counts}
    return None


def teaching(ws: dict, name: str) -> list[str]:
    """Courses this person can teach (the card's Can teach list)."""
    return [c["id"] for c in ws["courses"] if name in (c.get("pool") or [])]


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


class MoveIn(BaseModel):
    rule_id: str


@router.post("/{name}/move-rule", response_model=m.Workspace)
def move_rule(name: str, body: MoveIn, req: Request):
    """Turn a rule about this professor into the card field that says the same, and remove the rule."""
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        rule = next((r for r in ws["rules"] if r["id"] == body.rule_id), None)
        if not rule or rule.get("origin") == "card" or (rule.get("params") or {}).get("instructor_id") != name:
            raise HTTPException(404, f"no rule {body.rule_id} about {name} outside the card")
        patch = card_patch(rule, card(ws, name)["fields"], teaching(ws, name))
        if not patch:
            raise HTTPException(422, "the card has no field for this rule; keep it on the Rules tab")
        ws["rules"] = [r for r in ws["rules"] if r is not rule]
        try:
            return put_card(name, CardIn(fields=patch), req)
        except Exception:
            ws["rules"].append(rule)  # the card refused it: keep the rule
            raise


@router.put("/{name}", response_model=m.Workspace)
def put_card(name: str, body: CardIn, req: Request):
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        c = card(ws, name)
        if body.notes is not None:
            c["notes"] = body.notes  # the box for new text; history is kept separately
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
            sync_rules(ws, name)
            errs = [e for r in ws["rules"] if r.get("card") == name for e in rule_problems(r, ws)]
            if errs:
                raise HTTPException(422, {"errors": errs})
        if body.can_teach is not None:
            set_pools(ws, name, body.can_teach)
        if isinstance(body.target_load, int) and body.target_load < 0:
            raise HTTPException(422, "target load must be 0 or more")
        for k in ("rank", "employment", "target_load"):
            v = getattr(body, k)
            if v is not None:
                if v != "":
                    c[k] = v
                else:
                    c.pop(k, None)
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

from agent.cards_read import clean_fields, prompt, repair_prompt, unasked  # noqa: E402
from agent.llm import LLMError  # noqa: E402
from agent.names import NameMatcher  # noqa: E402
from db.llm_log import app_llm  # noqa: E402  (each call recorded)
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
        for w in c["fields"].get("slots") or []:  # a slot on a day the Days field excludes can never be used
            if not any(set(w["days"]) <= set(d) for d in days):
                out.setdefault(name, []).append(
                    f"available slot {w['days']} {w['start']}-{w['end']} is outside the days field ({' or '.join(days)}): "
                    "fix one of them")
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


_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")


def sentences(c: dict) -> list[str]:
    out = [s.strip() for t in texts(c) for s in _SPLIT.split(t) if s.strip()]
    return out + [a["answer"].strip() for a in c.get("answers") or [] if a.get("answer", "").strip()]


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def _trace(c: dict, got: list) -> list[dict]:
    """Where each sentence went, from the reader; any sentence it did not place is listed as "not placed"."""
    out = [{"text": str(t.get("text", "")), "to": str(t.get("to", ""))} for t in got or [] if isinstance(t, dict)]
    placed = " | ".join(_norm(t["text"]) for t in out)
    for s in sentences(c):
        if _norm(s) and _norm(s) not in placed:
            out.append({"text": s, "to": "not placed"})
    return out


def _apply(ws: dict, name: str, item: dict) -> None:
    c = card(ws, name)
    for k in [k for k, src in c["from"].items() if src == "notes" and k not in item["fields"]]:
        c["fields"].pop(k, None)  # the notes no longer say it: a field from an earlier read goes
        c["from"].pop(k, None)
    # An APPROVED field the notes no longer support is not deleted: the person decides (Review).
    c["stale"] = [k for k, src in c["from"].items() if src == "approved" and k not in item["fields"]]
    for k, v in item["fields"].items():
        if c["from"].get(k) == "hand":
            continue  # never overwrite what the person typed in a field
        c["fields"][k] = v
        c["from"][k] = "notes"
    said = " ".join([*texts(c), *(a["answer"] for a in c.get("answers") or [])])
    c["questions"] = unasked(said, [q for q in item.get("questions") or [] if q])
    c["other"] = [o if isinstance(o, dict) else {"text": str(o)} for o in item.get("other") or [] if o]
    c["trace"] = _trace(c, item.get("trace"))
    c["read_notes"] = c["notes"]
    _other_rules(ws, name)
    c["status"] = "needs" if c["questions"] or c["other"] or c["stale"] or any(t["to"] == "not placed" for t in c["trace"]) else "done"
    c["error"] = None
    sync_rules(ws, name)


def _other_rules(ws: dict, name: str) -> None:
    """An "other note" the solver can enforce also becomes a proposed rule (Rules tab, source "card: X")."""
    c = card(ws, name)
    ws["rules"] = [r for r in ws["rules"] if not (r.get("origin") == "card_other" and r.get("card") == name
                                                  and r["status"] == "pending")]
    for o in c["other"]:
        r = o.get("rule")
        o.pop("rule_id", None)
        if not (isinstance(r, dict) and r.get("type")):
            continue
        p = dict(r.get("params") or {})
        if "instructor_id" in p:
            p["instructor_id"] = name
        rule = {"id": next_id(ws, "P", commit=False), "type": r["type"], "hard": bool(r.get("hard", True)),
                "params": p, "source": f"card: {name}", "origin": "card_other", "card": name, "status": "pending"}
        if not rule["hard"]:
            rule["weight"] = int(r.get("weight") or 3)
        if rule_problems(rule, ws):
            o["rule_note"] = "the proposed rule did not pass the input check: kept as a comment"
            continue
        next_id(ws, "P")
        ws["rules"].append(rule)
        o["rule_id"] = rule["id"]


def _valid(ws: dict, name: str, fields: dict) -> list[str]:
    courses = {x["id"] for x in ws["courses"]}
    cleaned, problems = clean_fields(fields, courses)
    if problems:
        return problems
    trial = {**ws, "rules": []}
    for _fld, con in field_rules(name, cleaned):
        problems += rule_problems({**con, "id": "x"}, trial)
    return problems


def _sent(item: dict) -> dict:
    """What the LLM sees for one card: code, notes and the department's answers to earlier questions."""
    return {"code": item["code"], "notes": item["notes"], **({"answers": item["answers"]} if item.get("answers") else {})}


def _read_batch(app, names: list[str]) -> None:
    s = app.state.store
    with s.lock:
        ws = s.ws
        courses = [c["id"] for c in ws["courses"]]
        todo = []
        for n in names:
            c = card(ws, n)
            commit_notes(c)
            answers = [f"Q: {a['question']} A: " + ("(dismissed by the department: do not ask it again)"
                                                     if a.get("dismissed") else a["answer"]) for a in c.get("answers") or []]
            notes = "\n".join(texts(c))
            # "code" identifies the card in the LLM's answer: the professor's name as listed
            todo.append({"code": n, "notes": notes, "name": n, "answers": answers})
        s.save()
    if not todo:
        return

    def call(items, repair_errors=None):
        llm = app_llm(app)
        try:
            msgs = (repair_prompt(_sent(items[0]), repair_errors, courses)
                    if repair_errors else prompt([_sent(i) for i in items], courses))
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
        by_name = {x.get("code"): x for x in out.get("cards") or []}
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
                if c.get("status") != "reading" and (c.get("notes", "").strip() or (c.get("status") == "failed" and texts(c)))]
        for n in todo:
            card(s.ws, n).update(status="reading", error=None)
        s.save()
    if todo:
        _start(req.app, todo)
    with s.lock:
        return view(s.ws)


class AnswerIn(BaseModel):
    question: str
    answer: str


@router.post("/{name}/answer", response_model=m.Workspace)
def answer(name: str, body: AnswerIn, req: Request):
    """The department answers one of the agent's questions: saved on the card next to the question, then the card
    is read again with the notes + answers; the fields come back "from notes" for approval as usual."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if not body.answer.strip():
            raise HTTPException(422, "Write an answer first.")
        c.setdefault("answers", []).append({"question": body.question, "answer": body.answer.strip(), "at": now()})
        c["questions"] = [q for q in c.get("questions") or [] if q != body.question]
        c.update(status="reading", error=None)
        s.save()
    _start(req.app, [name])
    with s.lock:
        return view(s.ws)


class QuestionIn(BaseModel):
    question: str


@router.post("/{name}/dismiss", response_model=m.Workspace)
def dismiss(name: str, body: QuestionIn, req: Request):
    """Drop one of the agent's questions without answering it (logged). The card is not read again; the next
    reading is told the question was dismissed, so it is not asked again."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if body.question not in (c.get("questions") or []):
            raise HTTPException(404, "no such open question on this card")
        c["questions"].remove(body.question)
        c.setdefault("answers", []).append({"question": body.question, "answer": "", "dismissed": True, "at": now()})
        if c.get("status") == "needs" and not (c["questions"] or c.get("other") or c.get("stale")
                                               or any(t["to"] == "not placed" for t in c.get("trace") or [])):
            c["status"] = "done"
        save_logged(s, "card", name, {"question": body.question, "status": "dismissed"})
        return view(s.ws)


@router.post("/{name}/hide-answer", response_model=m.Workspace)
def hide_answer(name: str, body: QuestionIn, req: Request):
    """Remove an answered or dismissed question from view; it stays in the card's note history."""
    s = req.app.state.store
    with s.lock:
        hit = [a for a in card(s.ws, name).get("answers") or [] if a["question"] == body.question]
        if not hit:
            raise HTTPException(404, "no answered question like that on this card")
        for a in hit:
            a["hidden"] = True
        s.save()
        return view(s.ws)


@router.post("/{name}/read", response_model=m.Workspace)
def read_one(name: str, req: Request):
    """Read (or retry) one card."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if not texts(c):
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


class FieldIn(BaseModel):
    field: str


@router.post("/{name}/approve-field", response_model=m.Workspace)
def approve_field(name: str, body: FieldIn, req: Request):
    """Approve ONE proposal from the notes (the yellow chip next to the field)."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if c["from"].get(body.field) != "notes":
            raise HTTPException(404, "no proposal for that field")
        _approve(s.ws, name, only=body.field)
        s.save()
        return view(s.ws)


@router.post("/{name}/reject-field", response_model=m.Workspace)
def reject_field(name: str, body: FieldIn, req: Request):
    """Reject ONE proposal from the notes: the field is cleared (the notes stay as they are)."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if c["from"].get(body.field) != "notes":
            raise HTTPException(404, "no proposal for that field")
        c["fields"].pop(body.field, None)
        c["from"].pop(body.field, None)
        sync_rules(s.ws, name)
        s.save()
        return view(s.ws)


def _approve(ws: dict, name: str, only: str | None = None) -> None:
    c = card(ws, name)
    if only:  # one field: same steps, limited to it
        if only == "can_teach" and c["fields"].get("can_teach"):
            mine = [x["id"] for x in ws["courses"] if name in (x.get("pool") or [])]
            set_pools(ws, name, list(dict.fromkeys(mine + c["fields"].pop("can_teach"))))
            c["from"].pop("can_teach")
        elif only in CARD_ATTRS:
            c[only] = c["fields"].pop(only)
            c["from"].pop(only)
        else:
            c["from"][only] = "approved"
        sync_rules(ws, name)
        return
    if c["from"].get("can_teach") == "notes" and c["fields"].get("can_teach"):
        mine = [x["id"] for x in ws["courses"] if name in (x.get("pool") or [])]
        set_pools(ws, name, list(dict.fromkeys(mine + c["fields"]["can_teach"])))
        c["fields"].pop("can_teach")
        c["from"].pop("can_teach")
    for k in CARD_ATTRS:  # rank / employment from the notes set the card header
        if c["from"].get(k) == "notes" and c["fields"].get(k):
            c[k] = c["fields"].pop(k)
            c["from"].pop(k)
    c["from"] = {k: ("approved" if v == "notes" else v) for k, v in c["from"].items()}
    if c.get("other"):  # "Other notes" kept on the card (their rules wait on the Rules tab)
        c.setdefault("other_notes", []).extend({"text": o["text"], "rule_id": o.get("rule_id")} for o in c["other"])
        c["other"] = []
    sync_rules(ws, name)


# ------------------------------------------------------------------ paste one big text -> cards

import re  # noqa: E402

from agent.names import mentions  # noqa: E402

_SENT = re.compile(r"(?<=[.!?;])\s+|\n+")


class PasteIn(BaseModel):
    text: str


def split_text(text: str, hide: NameMatcher) -> tuple[dict[str, list[str]], list[str], list[dict]]:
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
        hide = NameMatcher.from_term(term_raw(ws))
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


class StaleIn(BaseModel):
    field: str
    keep: bool


@router.post("/{name}/stale", response_model=m.Workspace)
def resolve_stale(name: str, body: StaleIn, req: Request):
    """An approved field the current notes no longer support: keep it (stays approved) or remove it."""
    s = req.app.state.store
    with s.lock:
        c = card(s.ws, name)
        if body.field not in (c.get("stale") or []):
            raise HTTPException(404, "nothing to decide for that field")
        c["stale"].remove(body.field)
        from db.store import REQUEST  # B4: keep the decision, who made it and when
        info = REQUEST.get()
        c.setdefault("stale_decisions", []).append({"field": body.field, "decision": "keep" if body.keep else "remove",
                                                    "who": info.client if info else "server", "at": now()})
        if not body.keep:
            c["fields"].pop(body.field, None)
            c["from"].pop(body.field, None)
            sync_rules(s.ws, name)
        if c.get("status") == "needs" and not (c.get("questions") or c.get("other") or c["stale"]):
            c["status"] = "done"
        s.save()
        return view(s.ws)

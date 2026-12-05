"""The single workspace: offering, notes, rules (with status), last result.

Everything the UI shows lives in one JSON document, saved to `workspace.json` after every
change and restored on start. This module only shapes data and calls core/ and agent/;
it never changes what they do.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from agent.describe import describe
from core.input_check import check_constraints, check_term

ROOT = Path(__file__).resolve().parent.parent
RULE_FIELDS = ("id", "type", "hard", "weight", "params", "source")

# AUB's standard grid. Pre-filled, editable in the UI.
AUB_SLOTS = {
    "lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50,
                    "starts": ["08:00", "09:00", "10:00", "11:00", "12:00", "13:00",
                               "14:00", "15:00", "16:00", "17:00"]},
    "lecture_TR": {"day_patterns": ["TR"], "minutes": 75,
                   "starts": ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00"]},
    "lab": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165, "starts": ["11:00", "14:00"]},
}

EXAMPLES = {
    "hard": ("examples/e2_term.json", "examples/e2_notes.txt"),
    "prefs": ("examples/e2_term_fixed.json", "examples/e2_notes_with_prefs.txt"),
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def empty() -> dict:
    return {
        "version": 1,
        "term_name": "",
        "slot_kinds": copy.deepcopy(AUB_SLOTS),
        "instructors": [],
        "courses": [],
        "notes": "",
        "rules": [],            # core fields + status, origin
        "questions": [],        # {id, note, question, answer, status}
        "checker_rejected": [],  # {source, errors}
        "ignored": [],          # {note, why}
        "relaxed": [],          # preference ids the user chose to relax
        "result": None,
        "explanation": None,
        "settings": {"time_limit": 120, "solve_mode": "students_profs"},
        "usage": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "seconds": 0.0},
        "llm_log": [],
        "history": [],          # offering changes made by conflict fixes
        "counters": {},
        "people": {},           # on-screen name -> {last, first} (from imports; lets the agent match first names)
        "faculty": [],          # [{last, first, rank}] from the faculty list
        "import_report": None,  # last registrar import report
        "groups_report": [],    # notes from the last take-together import (dropped courses, skipped groups)
        "cards": {},            # professor cards: notes + fields (see api/cards.py)
        "mappings": {},         # approved upload column mappings, by header signature
        "paste_report": None,   # last pasted big text: sentences per card, general, unclear names
        "assistant": {"messages": [], "log": []},  # the assistant chat and the log of applied changes
        "draft_result": None,   # a solve the assistant ran (a person decides whether to use it)
        "llm_sent": [],         # old audit key (masked text before 2026-12-04); llm_call holds the text now
        "planning": None,       # projections, core plan, other-department demand (core/planning.py)
        "defaults_seeded": [],  # department defaults already added (api/defaults.py); never re-added
        "compare": None,        # "Compare both": {at, a, b, summary}; either can be opened as the draft
        "saved_at": None,
    }


# ------------------------------------------------------------------ persistence


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.ws = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # Keep the broken file for inspection; start clean rather than crash.
            self.path.replace(self.path.with_suffix(".corrupt.json"))
            return empty()
        base = empty()
        base.update({k: v for k, v in data.items() if k in base})
        from api.cards import migrate_cards  # old card time limits -> available slots
        migrate_cards(base)
        base["settings"] = {**empty()["settings"], **base["settings"]}
        from api.defaults import seed_defaults
        seed_defaults(base)
        return base

    def save(self) -> None:
        from api.defaults import seed_defaults
        seed_defaults(self.ws)  # also after a reset or an import
        self.ws["saved_at"] = now()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.ws, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def replace(self, ws: dict) -> None:
        self.ws = ws
        self.save()


# ------------------------------------------------------------------ term / rules


def term_raw(ws: dict) -> dict:
    """The term in the exact format core/ reads."""
    courses = []
    for c in ws["courses"]:
        course = {k: v for k, v in c.items() if k != "sections"}  # v1 or v2 fields, passed through
        course["sections"] = [{**s, "instructor": s.get("instructor") or None} for s in c["sections"]]
        courses.append(course)
    out = {"term": ws["term_name"] or "Untitled term", "slot_kinds": ws["slot_kinds"],
           "instructors": ws["instructors"], "courses": courses}
    if ws.get("people"):
        out["people"] = ws["people"]
    return out


def to_v2(c: dict) -> dict:
    """A one-part (v1) course as a v2 course. Its part keeps teacher = section instructor (as in v1)."""
    if "components" in c:
        return c
    rest = {k: v for k, v in c.items() if k not in ("component", "slot_kinds")}
    return {**rest, "components": [{"kind": c.get("component", "lecture"), "name": c.get("component", "lecture"),
                                    "slot_kinds": c.get("slot_kinds", []), "teacher": "section"}]}


def normalize_offering(ws: dict) -> None:
    """v2 shape, trimmed names; anyone typed into a section (or named for a lab) becomes a known professor."""
    ws["courses"] = [to_v2(c) for c in ws["courses"]]
    for c in ws["courses"]:
        c["id"] = c["id"].strip()
        if not c.get("also"):
            c.pop("also", None)
        for comp in c["components"]:
            comp["name"] = (comp.get("name") or comp["kind"]).strip()
            if not comp.get("groups") or all(len(g) <= 1 for g in comp["groups"]):
                comp.pop("groups", None)
        for s in c["sections"]:
            s["id"] = s["id"].strip()
            s["instructor"] = (s.get("instructor") or "").strip() or None
            s["teachers"] = {k: v.strip() for k, v in (s.get("teachers") or {}).items() if v and v.strip()}
            if not s["teachers"]:
                s.pop("teachers")
            if not s.get("parts"):
                s.pop("parts", None)
            for who in [s["instructor"], *(s.get("teachers") or {}).values(), *(c.get("pool") or [])]:
                if who and who not in ws["instructors"]:
                    ws["instructors"].append(who)
    ws["instructors"] = [i.strip() for i in ws["instructors"] if i and i.strip()]
    ws["instructors"] = list(dict.fromkeys(ws["instructors"]))


def term_errors(ws: dict) -> list[str]:
    raw = term_raw(ws)
    errors = check_term(raw)
    seen: set[str] = set()
    for c in raw["courses"]:
        if not c["id"]:
            errors.append("a course has no name")
        for s in c["sections"]:
            if s["id"] in seen:
                errors.append(f"section id {s['id']!r} is used twice")
            seen.add(s["id"])
    return errors


def core_rule(r: dict) -> dict:
    out = {k: r[k] for k in RULE_FIELDS if k in r and r[k] is not None}
    if out.get("hard", True):
        out.pop("weight", None)
    return out


def rule_problems(rule: dict, ws: dict) -> list[str]:
    """Input check of one rule against the CURRENT offering (rules can go stale)."""
    prefix = f"constraint {rule['id']}: "
    return [e.removeprefix(prefix) for e in check_constraints([core_rule(rule)], term_raw(ws))]


def next_id(ws: dict, prefix: str, commit: bool = True) -> str:
    """Ids are never reused, so an old result or relaxed list can't point at a different rule."""
    used = {r["id"] for r in ws["rules"]}
    n = ws["counters"].get(prefix, 0)
    while True:
        n += 1
        if f"{prefix}{n}" not in used:
            if commit:
                ws["counters"][prefix] = n
            return f"{prefix}{n}"


def same_rule(a: dict, b: dict) -> bool:
    keys = ("type", "hard", "weight", "params")
    return all(core_rule(a).get(k) == core_rule(b).get(k) for k in keys)


def approved(ws: dict) -> list[dict]:
    return [r for r in ws["rules"] if r["status"] == "approved"]


def add_usage(ws: dict, llm) -> None:
    # The exact text sent is recorded in the database (llm_call.sent_text); ws["llm_sent"] only exists in
    # entries stored before 2026-12-04 (the masking client kept it).
    u = getattr(llm, "usage", None)
    if not u:
        return
    t = ws["usage"]
    t["calls"] += u.calls
    t["prompt_tokens"] += u.prompt_tokens
    t["completion_tokens"] += u.completion_tokens
    t["cost_usd"] = round(t["cost_usd"] + u.cost_usd, 6)
    t["seconds"] = round(t["seconds"] + u.seconds, 2)
    ws["llm_log"] = (ws["llm_log"] + [{**e, "at": now()} for e in u.log])[-200:]


def save_logged(store, what: str, record_id: str, after: dict) -> None:
    """Save, with a change-log row in the same transaction when the term is in the database (the file store of
    the old prototype has no change log: there the workspace record itself is the trace)."""
    if store.term_id is None:
        store.save()
        return
    from db import changes
    store.save(during=lambda s: changes.log(s, what, record_id, "update", after=after, term_id=store.term_id))


def _with_auto(rule: dict, ws: dict) -> dict:
    """max_parallel "auto": the numbers it stands for now (sections / slots), for the rule's text."""
    from core.translate import resolve_auto
    auto = rule["type"] == "count" or (rule["type"] == "max_parallel" and rule["params"].get("max") == "auto")
    if not auto or rule_problems(rule, ws):
        return rule
    others = [core_rule(r) for r in ws["rules"] if r["status"] == "approved" and r["id"] != rule["id"]]
    return resolve_auto(term_raw(ws), [rule, *others])[0] | {"params": rule["params"]}


def view(ws: dict) -> dict:
    """The workspace plus what the UI needs computed (plain-English rules, problems, usage counts)."""
    out = copy.deepcopy(ws)
    out.pop("counters", None)
    files = (out.get("assistant") or {}).get("attachments")
    if files:  # documents attached to the chat: the screen needs only their names, not their full text
        out["assistant"]["attachments"] = {i: {k: v for k, v in a.items() if k != "text"} for i, a in files.items()}
    out["version"] = getattr(ws, "db_version", None)  # the stored entry's version (db/store.py), not the format
    from db.llm_log import entry_usage
    out["usage"] = entry_usage(ws) or out.get("usage")  # B7: from the AI call records (llm_call), same shape
    from api.cards import card_patch, teaching
    rules = []
    for r in ws["rules"]:
        who = (r.get("params") or {}).get("instructor_id")
        fits = r.get("origin") != "card" and bool(card_patch(r, ((ws.get("cards") or {}).get(who) or {}).get("fields") or {},
                                                             teaching(ws, who)))
        rules.append({**r, "text": describe(_with_auto(core_rule(r), ws)), "problems": rule_problems(r, ws), "fits_card": fits})
    out["rules"] = rules
    used: dict[str, int] = {}
    for c in ws["courses"]:
        for s in c["sections"]:
            for who in {s.get("instructor"), *(s.get("teachers") or {}).values()} - {None}:
                used[who] = used.get(who, 0) + 1
    from core.registrar import person_key
    from api.defaults import employment_map, last_load, target_checks
    ranks = {person_key(f["last"], f["first"]): f.get("rank") for f in ws.get("faculty", [])}
    rank = {name: ranks.get(person_key(p.get("last", ""), p.get("first", "")))
            for name, p in (ws.get("people") or {}).items()}
    cards = ws.get("cards") or {}
    emp = employment_map(ws)
    out["professors"] = [{"name": i, "sections": used.get(i, 0), "rank": (cards.get(i) or {}).get("rank") or rank.get(i),
                          "employment": emp.get(i), "target_load": (cards.get(i) or {}).get("target_load"),
                          "last_load": last_load(ws, i)} for i in ws["instructors"]]
    out["term_errors"] = term_errors(ws)
    from api.cards import card_checks
    out["card_checks"] = card_checks(ws)
    for n, msgs in target_checks(ws).items():
        out["card_checks"][n] = out["card_checks"].get(n, []) + msgs
    from api.planning import plan_view
    out["plan_counts"] = plan_view(ws)
    from core.planning import cap_note
    for c in out["courses"]:
        c["cap_note"] = cap_note(c)
    res = ws.get("result")
    if ws.get("planning") and res and res.get("timetable"):
        from core.planning import cohort_report
        offered = {c["id"] for c in ws["courses"]}
        out["cohort_report"] = cohort_report(res["timetable"], ws["planning"], offered)
    return out

"""HTTP endpoints. Each one reads/changes the workspace and calls core/ or agent/ unchanged.

Safety rules kept here:
- the LLM only proposes; a rule reaches the solver only with status "approved";
- every rule, from the agent or the form, passes core.input_check before it is stored;
- an LLM failure never blocks solving with approved or hand-made rules.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import os
import time

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from agent.describe import describe
from agent.explain import change_options, explain, facts
from agent.extract import extract
from agent.llm import LLMError, load_env
from api import models as m
from api.defaults import applies, summary, targets
from api.workspace import (
    EXAMPLES, ROOT, Store, add_usage, approved, core_rule, empty, next_id, normalize_offering, now,
    rule_problems, same_rule, save_logged, term_errors, term_raw, view,
)
from core.registrar import display_names, import_registrar, read_groups
from core.solve import CLASH_SEARCH_SECONDS, solve, solve_preferences_first, without_professor_preferences
from db.llm_log import app_llm  # each call recorded (B6)

router = APIRouter(prefix="/api")


def _store(req: Request) -> Store:
    return req.app.state.store


def _llm(req: Request, term: dict):
    """The LLM client for this term (each call recorded)."""
    try:
        return app_llm(req.app)
    except LLMError as e:
        raise HTTPException(503, f"The language model is not available: {e}. "
                                 "You can still add rules by hand and solve.") from None


def _llm_failed(e: Exception) -> HTTPException:
    return HTTPException(503, f"The language model did not answer properly: {e}. "
                              "You can still add rules by hand and solve.")


def _out(store: Store) -> dict:
    return view(store.ws)


# ------------------------------------------------------------------ workspace


@router.get("/status", response_model=m.Status)
def status():
    load_env()
    return {"llm_configured": bool(os.environ.get("OPENROUTER_API_KEY")),
            "model": os.environ.get("OPENROUTER_MODEL") or None}


def _commit() -> dict:
    """The git commit this backend runs (read once at start), and whether the code had local changes."""
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "api", "core", "agent"], cwd=root,
                                    capture_output=True, text=True, timeout=5).stdout.strip())
    except Exception:  # no git: still answer
        sha, dirty = "", False
    return {"commit": sha or "unknown", "dirty": dirty}


_BUILD = {**_commit(), "started_at": now()}


@router.get("/health")
def health() -> dict[str, Any]:
    """Liveness plus which code is running: the git commit (short), local changes, and start time."""
    return {"ok": True, **_BUILD}


@router.get("/workspace", response_model=m.Workspace)
def get_workspace(req: Request):
    with _store(req).lock:
        return _out(_store(req))


@router.post("/workspace/reset", response_model=m.Workspace)
def reset(req: Request):
    s = _store(req)
    with s.lock:
        settings = s.ws["settings"]
        s.replace({**empty(), "settings": settings})
        return _out(s)


@router.post("/workspace/example", response_model=m.Workspace)
def load_example(body: m.ExampleIn, req: Request):
    term_file, notes_file = EXAMPLES[body.which]
    raw = json.loads((ROOT / term_file).read_text(encoding="utf-8"))
    s = _store(req)
    with s.lock:
        ws = {**empty(), "settings": s.ws["settings"]}
        ws["term_name"] = raw["term"]
        ws["slot_kinds"] = raw["slot_kinds"]
        ws["instructors"] = list(raw["instructors"])
        ws["courses"] = [{"id": c["id"], "component": c["component"], "slot_kinds": c["slot_kinds"],
                          "sections": [{"id": x["id"], "instructor": x.get("instructor")} for x in c["sections"]]}
                         for c in raw["courses"]]
        ws["notes"] = (ROOT / notes_file).read_text(encoding="utf-8")
        normalize_offering(ws)
        s.replace(ws)
        return _out(s)


@router.put("/offering", response_model=m.Workspace)
def put_offering(body: m.OfferingIn, req: Request):
    s = _store(req)
    with s.lock:
        ws = s.ws
        ws["term_name"] = body.term_name
        ws["slot_kinds"] = {k: v.model_dump() for k, v in body.slot_kinds.items()}
        ws["courses"] = [c.model_dump(exclude_none=True) for c in body.courses]
        ws["instructors"] = list(body.instructors) or ws["instructors"]
        normalize_offering(ws)
        s.save()
        return _out(s)


@router.put("/notes", response_model=m.Workspace)
def put_notes(body: m.NotesIn, req: Request):
    s = _store(req)
    with s.lock:
        s.ws["notes"] = body.notes
        s.save()
        return _out(s)


@router.put("/settings", response_model=m.Workspace)
def put_settings(body: m.Settings, req: Request):
    s = _store(req)
    with s.lock:
        s.ws["settings"] = body.model_dump()
        s.save()
        return _out(s)


@router.post("/professors/rename", response_model=m.Workspace)
def rename_professor(body: m.RenameIn, req: Request):
    s = _store(req)
    new = body.new.strip()
    with s.lock:
        ws = s.ws
        if body.old not in ws["instructors"]:
            raise HTTPException(404, f"no professor named {body.old!r}")
        if new in ws["instructors"] and new != body.old:
            raise HTTPException(409, f"{new!r} already exists")
        if not new:
            raise HTTPException(400, "the new name is empty")
        ws["instructors"] = [new if i == body.old else i for i in ws["instructors"]]
        _apply_renames(ws, {body.old: new})
        s.save()
        return _out(s)


@router.delete("/professors/{name}", response_model=m.Workspace)
def delete_professor(name: str, req: Request):
    s = _store(req)
    with s.lock:
        ws = s.ws
        if any(sec.get("instructor") == name for c in ws["courses"] for sec in c["sections"]):
            raise HTTPException(409, f"{name} still teaches sections; reassign them first")
        ws["instructors"] = [i for i in ws["instructors"] if i != name]
        s.save()
        return _out(s)


# ------------------------------------------------------------------ imports


def _faculty_people(ws: dict) -> list[tuple[str, str]]:
    return [(f["last"], f["first"]) for f in ws.get("faculty", [])]


@router.post("/import/registrar", response_model=m.Workspace)
def import_registrar_export(body: m.ImportRegistrarIn, req: Request):
    """Last year's same-term export -> the offering (courses, parts, sections, who teaches). Times are dropped."""
    s = _store(req)
    with s.lock:
        try:
            raw, report = import_registrar(body.csv, _faculty_people(s.ws), pools=True)  # release 3: pools
        except (ValueError, KeyError) as e:
            raise HTTPException(422, f"This does not look like a registrar export: {e}") from None
        ws = {**empty(), "settings": s.ws["settings"], "faculty": s.ws.get("faculty", []),
              "notes": s.ws["notes"], "usage": s.ws["usage"], "llm_log": s.ws["llm_log"],
              "planning": s.ws.get("planning")}
        ws["term_name"] = f"{raw['term']} (imported)" if raw["term"] else "Imported term"
        ws["slot_kinds"], ws["courses"], ws["people"] = raw["slot_kinds"], raw["courses"], raw["people"]
        ws["instructors"] = sorted(set(raw["instructors"]) | {n for n in raw["people"]})
        ws["import_report"] = report
        normalize_offering(ws)
        s.replace(ws)
        return _out(s)


@router.post("/import/faculty", response_model=m.Workspace)
def import_faculty(body: m.ImportFacultyIn, req: Request):
    """Faculty list (.xlsx with Last Name / First Name / Rank). Names already used are renamed if a new
    duplicate last name needs an initial (everywhere: sections, rules)."""
    import base64

    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(base64.b64decode(body.xlsx_base64)), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any parse failure is the user's file
        raise HTTPException(422, "This is not an Excel file the app can read.") from None
    faculty = []
    for sheet in wb.worksheets:
        rows = [r for r in sheet.iter_rows(values_only=True) if any(r)]
        if not rows:
            continue
        head = [str(h or "").strip().lower() for h in rows[0]]
        if "last name" in head and "first name" in head:
            li, fi = head.index("last name"), head.index("first name")
            ri = head.index("rank") if "rank" in head else None
            for r in rows[1:]:
                if r[li]:
                    faculty.append({"last": str(r[li]).strip(), "first": str(r[fi] or "").strip(),
                                    "rank": str(r[ri]).strip() if ri is not None and r[ri] else None})
            break
    if not faculty:
        raise HTTPException(422, "No sheet with 'Last Name' and 'First Name' columns was found.")
    s = _store(req)
    with s.lock:
        ws = s.ws
        ws["faculty"] = faculty
        known = {(p["last"], p["first"]): n for n, p in (ws.get("people") or {}).items()}
        everyone = list(known) + [(f["last"], f["first"]) for f in faculty]
        shown = display_names(everyone)
        renames = {old: shown[key] for key, old in known.items() if shown.get(key) and shown[key] != old}
        _apply_renames(ws, renames)
        ws["people"] = {shown[k]: {"last": k[0], "first": k[1]} for k in dict.fromkeys(everyone) if k in shown}
        ws["instructors"] = list(dict.fromkeys([renames.get(i, i) for i in ws["instructors"]]
                                               + [shown[(f["last"], f["first"])] for f in faculty]))
        s.save()
        return _out(s)


@router.post("/import/groups", response_model=m.Workspace)
def import_groups(body: m.ImportGroupsIn, req: Request):
    """Take-together groups -> no_clash_group rules WAITING for approval (CONFIRMED and PROPOSED alike;
    the source says which). Season from the request or the term name."""
    s = _store(req)
    with s.lock:
        ws = s.ws
        season = (body.season or next((x for x in ("Fall", "Spring", "Summer")
                                       if x.lower() in ws["term_name"].lower()), "")).strip()
        if not season:
            raise HTTPException(422, "Which season is this term (Fall, Spring or Summer)? Put it in the term name.")
        if not ws["courses"]:
            raise HTTPException(400, "Import or enter the offering first.")
        known = {code for c in ws["courses"] for code in [c["id"], *c.get("also", [])]}
        try:
            groups, notes = read_groups(body.csv, season, known)
        except (KeyError, ValueError) as e:
            raise HTTPException(422, f"This does not look like the take-together file: {e}") from None
        added = 0
        for g in groups:
            rule = {k: v for k, v in g.items() if k not in ("id", "basis")}
            if any(same_rule(rule, r) for r in ws["rules"] if r["status"] != "rejected"):
                notes.append(f"{g['source']}: already in the rules")
                continue
            rule.update(id=next_id(ws, "G"), status="pending", origin="import")
            ws["rules"].append(rule)
            added += 1
        ws["groups_report"] = [f"{season}: {added} groups added for approval, {len(groups) - added} already there"] + notes
        s.save()
        return _out(s)


def _apply_renames(ws: dict, renames: dict[str, str]) -> None:
    """Move every trace of a professor to the new name: sections, can-teach lists, rules, the card
    (notes, fields, rank), the faculty link and the timetables already solved. A name left behind
    in a can-teach list would come back as a second professor, and a card left behind is lost."""
    renames = {o: n for o, n in renames.items() if o != n}
    if not renames:
        return
    for c in ws["courses"]:
        if c.get("pool"):
            c["pool"] = list(dict.fromkeys(renames.get(p, p) for p in c["pool"]))
        for sec in c["sections"]:
            if sec.get("instructor") in renames:
                sec["instructor"] = renames[sec["instructor"]]
            for k, v in (sec.get("teachers") or {}).items():
                sec["teachers"][k] = renames.get(v, v)
    for r in ws["rules"]:
        if r["params"].get("instructor_id") in renames:
            r["params"]["instructor_id"] = renames[r["params"]["instructor_id"]]
        if r.get("card") in renames:
            old = r["card"]
            r["card"] = renames[old]
            if isinstance(r.get("source"), str) and r["source"].endswith(f": {old}"):
                r["source"] = r["source"][: -len(old)] + renames[old]
    for key in ("cards", "card_checks", "people"):
        d = ws.get(key)
        if isinstance(d, dict):
            for o, n in renames.items():
                if o in d and n not in d:
                    d[n] = d.pop(o)
    comp = ws.get("compare") or {}
    for res in (ws.get("result"), ws.get("draft_result"), comp.get("a"), comp.get("b")):
        if not isinstance(res, dict):
            continue
        for sec, who in (res.get("assignment") or {}).items():
            if who in renames:
                res["assignment"][sec] = renames[who]
        for row in res.get("timetable") or []:
            if row.get("instructor") in renames:
                row["instructor"] = renames[row["instructor"]]


# ------------------------------------------------------------------ agent: notes -> proposed rules


def _qid(ws: dict) -> str:
    return f"Q{max((int(q['id'][1:]) for q in ws['questions'] if q['id'][1:].isdigit()), default=0) + 1}"


def _asked(ws: dict) -> list[dict]:
    """Questions already answered or dismissed: kept across readings as the notes' history."""
    return [q for q in ws["questions"] if q["status"] != "open"]


def _add_proposals(ws: dict, ex: dict, origin: str) -> None:
    for c in ex["constraints"]:
        if any(same_rule(c, r) for r in ws["rules"] if r["status"] in ("approved", "pending")):
            continue  # already there
        rule = {**core_rule(c), "id": next_id(ws, "N"), "status": "pending", "origin": origin}
        ws["rules"].append(rule)
    for q in ex["questions"]:
        if q.get("question"):
            ws["questions"].append({"id": _qid(ws), "note": q.get("note"), "question": q["question"],
                                    "answer": None, "status": "open"})
    for r in ex["rejected"]:
        cid = r["constraint"].get("id", "")
        ws["checker_rejected"].append({"source": r["constraint"].get("source"),
                                       "errors": [e.removeprefix(f"constraint {cid}: ") for e in r["errors"]]})


def _norm(s: str | None) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


def _unaccounted(notes: str, ws: dict, ex: dict) -> list[dict]:
    """Note lines the agent returned nothing for (no rule, question, rejection or 'ignored').
    They are shown so a person decides; a dropped line is never silently lost."""
    seen = [_norm(x) for x in
            [r.get("source") for r in ws["rules"]] + [q.get("note") for q in ex["questions"]]
            + [i.get("note") for i in ex["ignored"]] + [r["constraint"].get("source") for r in ex["rejected"]]]
    seen = [s for s in seen if s]
    out = []
    for line in notes.splitlines():
        n = _norm(line)
        if n and not any(n in s or s in n for s in seen):
            out.append({"note": line.strip(), "why": "the agent returned nothing for this note: check it yourself"})
    return out


@router.post("/notes/read", response_model=m.Workspace)
def read_notes(req: Request):
    s = _store(req)
    with s.lock:
        notes, term = s.ws["notes"], copy.deepcopy(term_raw(s.ws))
    if not notes.strip():
        raise HTTPException(400, "Write some notes first.")
    if not term["courses"]:
        raise HTTPException(400, "Add the offering first: the agent only uses courses and professors that exist.")
    llm = _llm(req, term)
    try:
        ex = extract(notes, term, llm)
    except (LLMError, ValueError, KeyError) as e:
        raise _llm_failed(e) from None
    finally:
        with s.lock:
            add_usage(s.ws, llm)
            s.save()
    with s.lock:
        ws = s.ws
        # New reading replaces earlier proposals; approved and hand-made rules stay.
        ws["rules"] = [r for r in ws["rules"]
                       if r["origin"] == "form" or r["status"] not in ("pending", "rejected")]
        ws["questions"], ws["checker_rejected"] = _asked(ws), []
        ws["ignored"] = [{"note": i.get("note"), "why": i.get("why")} for i in ex["ignored"]]
        _add_proposals(ws, ex, "agent")
        ws["ignored"] += _unaccounted(notes, ws, ex)
        s.save()
        return _out(s)


@router.post("/questions/{qid}/answer", response_model=m.Workspace)
def answer_question(qid: str, body: m.AnswerIn, req: Request):
    s = _store(req)
    with s.lock:
        q = next((q for q in s.ws["questions"] if q["id"] == qid), None)
        if not q:
            raise HTTPException(404, f"no question {qid}")
        term = copy.deepcopy(term_raw(s.ws))
    text = (f"{q.get('note') or ''}\n(The department's answer to \"{q['question']}\": {body.answer.strip()})")
    llm = _llm(req, term)
    try:
        ex = extract(text, term, llm)
    except (LLMError, ValueError, KeyError) as e:
        raise _llm_failed(e) from None
    finally:
        with s.lock:
            add_usage(s.ws, llm)
            s.save()
    with s.lock:
        q.update(answer=body.answer.strip(), status="answered", at=now())
        _add_proposals(s.ws, ex, "answer")
        s.save()
        return _out(s)


def _question(s: Store, qid: str) -> dict:
    q = next((q for q in s.ws["questions"] if q["id"] == qid), None)
    if not q:
        raise HTTPException(404, f"no question {qid}")
    return q


@router.post("/questions/{qid}/dismiss", response_model=m.Workspace)
def dismiss_question(qid: str, req: Request):
    """Drop an open question without answering it. Nothing is sent to the agent; the dismissal is logged."""
    s = _store(req)
    with s.lock:
        q = _question(s, qid)
        if q["status"] != "open":
            raise HTTPException(409, f"question {qid} is already {q['status']}")
        q.update(status="dismissed", at=now())
        save_logged(s, "question", qid, {"status": "dismissed", "question": q["question"], "note": q.get("note")})
        return _out(s)


@router.post("/questions/{qid}/hide", response_model=m.Workspace)
def hide_question(qid: str, req: Request):
    """Remove an answered or dismissed question from view; it stays in the notes' history."""
    s = _store(req)
    with s.lock:
        q = _question(s, qid)
        if q["status"] == "open":
            raise HTTPException(409, "answer or dismiss the question first")
        q["hidden"] = True
        s.save()
        return _out(s)


# ------------------------------------------------------------------ rules


def _validated(body: m.RuleIn, rid: str, ws: dict) -> dict:
    rule = {"id": rid, "type": body.type, "hard": body.hard, "params": body.params,
            "source": (body.source or "").strip() or "added by hand"}
    if not body.hard:
        rule["weight"] = body.weight
    if body.scope:
        rule["scope"] = body.scope
    errs = rule_problems(rule, ws)
    if errs:
        raise HTTPException(422, {"errors": errs})
    return rule


@router.post("/rules", response_model=m.Workspace)
def add_rule(body: m.RuleIn, req: Request):
    s = _store(req)
    with s.lock:
        ws = s.ws
        rule = _validated(body, next_id(ws, "H", commit=False), ws)
        next_id(ws, "H")
        ws["rules"].append({**rule, "status": "approved", "origin": "form"})  # made by the user = approved
        s.save()
        return _out(s)


@router.put("/rules/{rid}", response_model=m.Workspace)
def edit_rule(rid: str, body: m.RuleIn, req: Request):
    s = _store(req)
    with s.lock:
        ws = s.ws
        old = next((r for r in ws["rules"] if r["id"] == rid), None)
        if not old:
            raise HTTPException(404, f"no rule {rid}")
        rule = _validated(body, rid, ws)
        old.pop("weight", None)
        old.update(rule)
        s.save()
        return _out(s)


@router.patch("/rules/{rid}/status", response_model=m.Workspace)
def set_rule_status(rid: str, body: m.StatusIn, req: Request):
    s = _store(req)
    with s.lock:
        r = next((r for r in s.ws["rules"] if r["id"] == rid), None)
        if not r:
            raise HTTPException(404, f"no rule {rid}")
        if body.status == "approved" and r["type"] != "unsupported":
            errs = rule_problems(r, s.ws)
            if errs:
                raise HTTPException(422, {"errors": errs})
        r["status"] = body.status
        if r.get("card") and r.get("card_field"):  # keep the card in step (else its next sync undoes this)
            src = s.ws.setdefault("cards", {}).get(r["card"], {}).get("from", {})
            if r["card_field"] in src:
                src[r["card_field"]] = "approved" if body.status == "approved" else "notes"
        s.save()
        return _out(s)


@router.delete("/rules/{rid}", response_model=m.Workspace)
def delete_rule(rid: str, req: Request):
    s = _store(req)
    with s.lock:
        before = len(s.ws["rules"])
        gone = next((r for r in s.ws["rules"] if r["id"] == rid), None)
        if gone and gone.get("origin") == "defaults":
            raise HTTPException(400, "This is a department default: edit it, or turn it off with Reject, instead.")
        if gone and gone.get("card"):  # deleting a card rule clears that field on the card
            cd = s.ws.get("cards", {}).get(gone["card"])
            if cd:
                cd["fields"].pop(gone["card_field"], None)
                cd["from"].pop(gone["card_field"], None)
        s.ws["rules"] = [r for r in s.ws["rules"] if r["id"] != rid]
        if len(s.ws["rules"]) == before:
            raise HTTPException(404, f"no rule {rid}")
        s.save()
        return _out(s)


@router.put("/relaxed", response_model=m.Workspace)
def put_relaxed(body: m.RelaxedIn, req: Request):
    s = _store(req)
    with s.lock:
        s.ws["relaxed"] = list(dict.fromkeys(body.relaxed))
        s.save()
        return _out(s)


# ------------------------------------------------------------------ solve / explain / fix


def _inputs(ws: dict) -> tuple[dict, list[dict], list[str], list[str]]:
    """(term, rules, skipped default ids, full-timers whose target is an estimate) for a solve."""
    if not ws["courses"]:
        raise HTTPException(400, "Add at least one course before solving.")
    errs = term_errors(ws)
    if errs:
        raise HTTPException(422, {"errors": errs})
    offered = {c["id"] for c in ws["courses"]}
    use = [r for r in approved(ws) if applies(r, offered)]
    skipped = [r["id"] for r in approved(ws) if r not in use]
    tg, estimated = targets(ws)
    rules = []
    for r in use:
        c = core_rule(r)
        if c["type"] == "fulltime_first":
            c = {**c, "params": {"targets": {n: t for n, t in tg.items() if t}}}
        rules.append(c)
    return copy.deepcopy(term_raw(ws)), rules, skipped, estimated


def _run_solve(ws_term: dict, rules: list[dict], mode: str, limit: float, relaxed: list[str],
               start: dict | None = None) -> dict:
    if mode in ("weights", "students", "students_profs"):
        use = without_professor_preferences(rules) if mode == "students" else rules
        res = solve(ws_term, use, time_limit=limit, mode=mode, start=start)
        res["mode"] = mode
    else:
        res = solve_preferences_first(ws_term, rules, relaxed, time_limit=limit)
    return res


def _solve(s: Store, mode: str, into: str = "result") -> dict:
    """Solve and store the answer in ws[into]: "result", or "draft_result" for the assistant (never replaces the timetable)."""
    with s.lock:
        ws = s.ws
        term, rules, skipped, estimated = _inputs(ws)
        soft = {r["id"] for r in rules if not r.get("hard", True)}
        ws["relaxed"] = [r for r in ws["relaxed"] if r in soft]
        relaxed = list(ws["relaxed"])
        limit = ws["settings"]["time_limit"]
    res = _run_solve(term, rules, mode, limit, relaxed)
    res.pop("_start", None)
    res["rules_used"] = [r["id"] for r in rules]
    res["defaults_skipped"] = skipped
    res["targets_estimated"] = estimated
    res["solved_at"] = now()
    with s.lock:
        if into == "result":
            s.ws["result"], s.ws["explanation"] = res, None
            if s.ws.get("compare"):
                s.ws["compare"]["shown"] = None
        else:
            s.ws[into] = res
        s.save()
    return res


@router.post("/solve", response_model=m.Workspace)
def solve_now(body: m.SolveIn, req: Request):
    s = _store(req)
    if body.mode in ("students", "students_profs"):
        with s.lock:
            s.ws["settings"]["solve_mode"] = body.mode
    _solve(s, body.mode)
    with s.lock:
        return _out(s)


SOLVED = ("SOLVED", "SOLVED_TIME_LIMIT")


def shown_result(ws: dict) -> dict | None:
    """The result on screen: the A or B draft picked with the switch, else the timetable in use."""
    cmp_ = ws.get("compare") or {}
    return cmp_.get(cmp_.get("shown")) if cmp_.get("shown") else ws.get("result")


def viewed(ws: dict) -> dict:
    """A copy of the workspace whose "result" is the one on screen (exports follow the A/B switch)."""
    out = copy.deepcopy(ws)
    out["result"] = shown_result(ws)
    return out


@router.get("/solve/progress")
def solve_progress(req: Request) -> dict[str, Any]:
    """While Solve runs: overall elapsed / total (side by side: the longer limit; one after the other: the sum)
    and per run {elapsed, limit, done}; {} when idle."""
    p = getattr(_store(req), "progress", None)
    if not p:
        return {}
    t = time.time()
    runs = {k: {"limit": r["limit"], "done": r.get("done"),
                "elapsed": round(r["done"] if r.get("done") is not None else (t - r["started"] if r.get("started") else 0), 1)}
            for k, r in p["runs"].items()}
    main = [r for k, r in runs.items() if k != "clashes"]  # the clash search is its own step, with its own budget
    total = max(r["limit"] for r in main) if p["side_by_side"] else sum(r["limit"] for r in main)
    return {"side_by_side": p["side_by_side"], "elapsed": round(t - p["started"], 1), "total": total, "runs": runs}


def _solve_a(term: dict, rules: list[dict], limit: float) -> dict:
    """A "Students first": overlaps first (pass 1), then the rest (pass 2). Professor preferences are not used."""
    return solve(copy.deepcopy(term), without_professor_preferences(rules), time_limit=limit, mode="students")


STRONG_WISH = 5  # B's fallback: professor preferences as soft rules of this weight


def _solve_b(term: dict, rules: list[dict], limit: float, relaxed: list[str], on_step=None) -> dict:
    """B "Professors first": every approved professor preference is hard (except the ones a person relaxed),
    then the same two passes as A. B never ends empty: if that finds no timetable (the preferences clash, or
    the time limit ran out), B is solved again with the preferences as strong wishes (soft, weight 5) and keeps
    the clash list."""
    res = solve_preferences_first(copy.deepcopy(term), rules, relaxed, time_limit=limit, mode="students",
                                  professors_only=True, clash_budget=CLASH_SEARCH_SECONDS, on_step=on_step)
    if res.get("status") in ("PREFERENCES_CLASH", "UNKNOWN"):
        res = _b_fallback(term, rules, limit, relaxed, res)
    res["solve_mode"] = "professors_first"
    return res


def _b_fallback(term: dict, rules: list[dict], limit: float, relaxed: list[str], res: dict,
                start: dict | None = None) -> dict:
    """B as strong wishes: A's rules plus the professor preferences soft at weight 5. `start`: A's timetable as
    the starting point (valid: this only adds soft wishes to A's rules), so it always finds at least that."""
    strong = [{**r, "weight": STRONG_WISH} if not r.get("hard", True) and "instructor_id" in r.get("params", {})
              and r["id"] not in relaxed else r for r in rules]
    fb = solve(copy.deepcopy(term), strong, time_limit=limit, mode="students_profs", start=start)
    fb.pop("_start", None)
    if fb.get("timetable"):
        fb.update(b_fallback=True, solve_mode="professors_first", clashes=res.get("clashes") or [],
                  relaxed=list(relaxed), from_a=bool(start),
                  clash_search_partial=res.get("clash_search_partial", res.get("status") == "UNKNOWN"))
        return fb
    return res


@router.post("/solve/compare", response_model=m.Workspace)
def compare_modes(req: Request):
    """Solve: A (students first) and B (professors first) side by side, one time limit. If B ends with fewer
    conflicts, A takes B's timetable (valid for A: A only drops professor preferences). No professor preferences
    in play: one solve, shown as "A = B". Both are drafts until a person presses Use; the A/B switch picks what
    the grid, lists and exports show (A by default)."""
    from concurrent.futures import ThreadPoolExecutor
    s = _store(req)
    with s.lock:
        term, rules, skipped, estimated = _inputs(s.ws)
        soft = {r["id"] for r in rules if not r.get("hard", True)}
        s.ws["relaxed"] = [r for r in s.ws["relaxed"] if r in soft]
        relaxed = list(s.ws["relaxed"])
        limit = s.ws["settings"]["time_limit"]
    same = not any(not r.get("hard", True) and "instructor_id" in r.get("params", {}) and r["id"] not in relaxed
                   for r in rules)  # B would be A's problem again
    t0 = time.time()
    runs = {"a": {"limit": limit}} if same else {"a": {"limit": limit}, "b": {"limit": limit}}
    s.progress = {"side_by_side": True, "started": t0, "runs": runs}

    def timed(key, fn, *args):
        runs[key]["started"] = time.time()
        try:
            return fn(*args)
        finally:
            runs[key].setdefault("done", round(time.time() - runs[key]["started"], 1))

    def step(name: str, phase: str, limit_s: float) -> None:
        """B's clash search is its own step: B's solve is done, the search has its own budget."""
        if phase == "start":
            runs["b"].setdefault("done", round(time.time() - runs["b"]["started"], 1))
            runs[name] = {"limit": limit_s, "started": time.time()}
        else:
            runs[name]["done"] = round(time.time() - runs[name]["started"], 1)
    try:
        if same:
            a = timed("a", _solve_a, term, rules, limit)
            a.pop("_start", None)
            b = copy.deepcopy(a)
        else:
            with ThreadPoolExecutor(2) as pool:  # independent: both at once (each solver uses 8 of 16 threads)
                fa = pool.submit(timed, "a", _solve_a, term, rules, limit)
                fb = pool.submit(timed, "b", _solve_b, term, rules, limit, relaxed, step)
                a, b = fa.result(), fb.result()
            a_start = a.pop("_start", None)
            if not b.get("timetable") and a.get("timetable") and a_start:  # B never ends empty
                b = _b_fallback(term, rules, limit, relaxed, b, start={"hint": a_start["hint"]})
    finally:
        s.progress = None
    extra = dict(rules_used=[r["id"] for r in rules], defaults_skipped=skipped, targets_estimated=estimated, solved_at=now())
    a.update(extra)
    b.update(extra)
    with s.lock:
        if a.get("status") in ("NO_SOLUTION", "INVALID_INPUT", "UNKNOWN"):  # the real hard rules: same for both
            s.ws["result"], s.ws["explanation"], s.ws["compare"] = a, None, None
            s.save()
            return _out(s)
        s.ws["explanation"] = None
        sa, sb = summary(s.ws, a), summary(s.ws, b)
        def worse(x: dict, y: dict) -> bool:  # students without a clash-free week first, then conflicting pairs
            k = lambda z: (sum((z.get("stranded") or {}).values()), sum((z.get("overlaps") or {}).values()))  # noqa: E731
            return k(x) > k(y)
        if not same and b.get("timetable") and worse(sa, sb):
            a, sa = {**copy.deepcopy(b), "a_is_b": True}, sb  # B's search found fewer: A takes B's timetable
        s.ws["compare"] = {"at": now(), "time_limit": limit, "seed": 1, "a": a, "b": b, "shown": "a", "used": None,
                           "seconds": round(time.time() - t0, 1), "same": same, "summary": {"a": sa, "b": sb}}
        s.save()
        return _out(s)


@router.post("/solve/compare/show", response_model=m.Workspace)
def show_compared(body: m.PickIn, req: Request):
    """The A/B switch: what the grid, lists and exports show ("before" = the timetable in use)."""
    s = _store(req)
    with s.lock:
        cmp_ = s.ws.get("compare")
        if not cmp_ or (body.which != "before" and not cmp_.get(body.which)):
            raise HTTPException(404, "nothing solved yet")
        cmp_["shown"] = None if body.which == "before" else body.which
        s.save()
        return _out(s)


@router.post("/solve/compare/use", response_model=m.Workspace)
def use_compared(body: m.PickIn, req: Request):
    """Use A or B: it becomes the timetable in use (the other stays a draft to look at)."""
    s = _store(req)
    with s.lock:
        cmp_ = s.ws.get("compare")
        if not cmp_ or not cmp_.get(body.which):
            raise HTTPException(404, "nothing solved yet")
        s.ws["result"], s.ws["explanation"] = cmp_[body.which], None
        cmp_["used"] = body.which
        s.save()
        return _out(s)


def _plain_groups(res: dict, term: dict, rules: list[dict]) -> list[dict]:
    """The same options explain() offers, without the LLM (used when it is down)."""
    if res["status"] == "NO_SOLUTION":
        changes = change_options(term, rules, res["conflict"])
        return [{"options": [{"relax": c["id"]} for c in res["conflict"]]
                 + [{"relax": ch["id"], "meaning": ch["meaning"]} for ch in changes],
                 "changes": changes, "constraint_ids": [c["id"] for c in res["conflict"]],
                 "facts": facts(term, res["conflict"]), "explanation": "", "recommended_relax": None,
                 "alternative_change": ""}]
    return [{"options": [{"relax": f["relax"], "then_everything_else_fits": f["then_everything_else_fits"]}
                         for f in c["fixes"]],
             "changes": [], "constraint_ids": [p["id"] for p in c["preferences"]],
             "facts": facts(term, c["preferences"]), "explanation": "", "recommended_relax": None,
             "alternative_change": ""} for c in res["clashes"]]


@router.post("/explain", response_model=m.Workspace)
def explain_result(req: Request):
    s = _store(req)
    with s.lock:
        res = copy.deepcopy(shown_result(s.ws))
        if not res or res["status"] not in ("NO_SOLUTION", "PREFERENCES_CLASH"):
            raise HTTPException(400, "There is no failed solve to explain.")
        term = copy.deepcopy(term_raw(s.ws))
        rules = [core_rule(r) for r in approved(s.ws)]
        by_id = {r["id"]: r for r in s.ws["rules"]}
    hard = res["status"] == "NO_SOLUTION"
    if hard and not res.get("conflict"):
        out = {"status": res["status"], "groups": [], "changes": {},
               "note": res.get("conflict_note")}
    else:
        llm, llm_error = None, None
        try:
            llm = app_llm(req.app)
            groups = explain(res, term, llm, rules)["explanations"]
        except (LLMError, ValueError, KeyError) as e:
            llm_error = str(e)
            groups = _plain_groups(res, term, rules)
        finally:
            if llm is not None:
                with s.lock:
                    add_usage(s.ws, llm)
        changes = {}
        shaped = []
        for g in groups:
            ch = {c["id"]: c for c in g.get("changes", [])}
            changes.update(ch)
            options = []
            for o in g["options"]:
                oid = o["relax"]
                r = by_id.get(oid)
                if oid in ch:
                    kind, label = "reassign", ch[oid]["meaning"]
                elif hard:
                    kind, label = "drop", f"Drop {oid}: {describe(core_rule(r)) if r else oid}"
                else:
                    kind, label = "relax", f"Relax {oid}: {describe(core_rule(r)) if r else oid}"
                options.append({"id": oid, "kind": kind, "label": label,
                                "then_everything_else_fits": o.get("then_everything_else_fits"),
                                "recommended": oid == g.get("recommended_relax")})
            base = lambda cid: cid if cid in by_id else cid.split(" ", 1)[0]  # "D7 EECE 311" -> rule D7
            seen_refs = list(dict.fromkeys(base(cid) for cid in g["constraint_ids"]))
            refs = [{"id": cid, "text": describe(core_rule(by_id[cid])), "source": by_id[cid].get("source"),
                     "hard": by_id[cid].get("hard", True), "weight": by_id[cid].get("weight")}
                    for cid in seen_refs if cid in by_id]
            shaped.append({"kind": "hard" if hard else "preferences", "explanation": g.get("explanation", ""),
                           "alternative_change": g.get("alternative_change", ""), "facts": g["facts"],
                           "rules": refs, "options": options, "note": g.get("note")})
        out = {"status": res["status"], "groups": shaped, "changes": changes, "llm_error": llm_error}
    with s.lock:
        if s.ws["result"] and s.ws["result"].get("solved_at") == res.get("solved_at"):
            s.ws["explanation"] = out
        s.save()
        return _out(s)


@router.post("/fix", response_model=m.Workspace)
def apply_fix(body: m.FixIn, req: Request):
    """Apply the chosen options the solver proved (drop / reassign / relax), then solve again."""
    s = _store(req)
    with s.lock:
        failed = (s.ws.get("result") or {}).get("mode")
        fix_options(s.ws, body.options)
        s.save()
        # solve again the way the failed solve ran: Solve (A and B) unless it was a preferences-first solve.
        # A Solve that hit the hard rules keeps no compare, but its fix must still run A and B, not
        # preferences-first (which would make every preference a must and fail on a preference clash)
        both = bool(s.ws.get("compare")) or failed != "preferences_first"
        if both:
            s.ws["result"], s.ws["explanation"] = None, None  # the failed solve is answered by the new A and B
    if both:  # the clash came from Solve (A and B): solve A and B again
        return compare_modes(req)
    _solve(s, "preferences_first")
    with s.lock:
        return _out(s)


def fix_options(ws: dict, options: list[str]) -> None:
    """Apply offered fix options (drop / reassign / relax) to the workspace, without solving."""
    exp = ws["explanation"] or {}
    offered = {o["id"]: o for g in exp.get("groups", []) for o in g["options"]}
    bad = [o for o in options if o not in offered]
    if bad:
        raise HTTPException(400, f"{', '.join(bad)} is not one of the offered options")
    for oid in dict.fromkeys(options):
        kind = offered[oid]["kind"]
        if kind == "reassign":
            ch = exp["changes"][oid]
            if ch.get("kind") == "pool_add":  # let someone else also teach the course
                for c in ws["courses"]:
                    if c["id"] == ch["course"]:
                        c["pool"] = list(dict.fromkeys((c.get("pool") or []) + [ch["to"]]))
            elif ch.get("kind") == "raise_load":  # edit the max-load rule the solver blamed
                for r in ws["rules"]:
                    if r["id"] == ch["rule"]:
                        r["params"] = {**r["params"], "max": ch["max"]}
            else:
                move = set(ch.get("sections") or [ch["section"]])  # a shared lecture moves as one
                for c in ws["courses"]:
                    for sec in c["sections"]:
                        if sec["id"] in move:
                            sec["instructor"] = ch["to"]
            ws["history"].append({"at": now(), "change": ch["meaning"]})
        elif kind == "relax":
            ws["relaxed"] = list(dict.fromkeys(ws["relaxed"] + [oid]))
        else:
            for r in ws["rules"]:
                if r["id"] == oid:
                    r["status"] = "dropped"


# ------------------------------------------------------------------ export


def _rows(s: Store) -> list[list]:
    with s.lock:
        res = shown_result(s.ws)
    if not res or not res.get("timetable"):
        raise HTTPException(404, "No timetable yet: solve first.")
    head = ["Meeting", "Course", "Cross-listed", "Part", "Sections", "Instructor", "Days", "Start", "End"]
    rows = sorted(res["timetable"], key=lambda r: (r["course"], r["section"]))
    hm = lambda x: f"{x // 60:02d}:{x % 60:02d}"  # noqa: E731
    return [head] + [[r["section"], r["course"], " ".join(r.get("also") or []), r.get("part") or r["component"],
                      " ".join(r.get("sections") or [r["section"]]), r["instructor"] or ("no teacher" if r.get("no_teacher") else "TA"), r["days"],
                      hm(r["start"]), hm(r["end"])] for r in rows]


@router.get("/export/csv")
def export_csv(req: Request):
    buf = io.StringIO()
    csv.writer(buf).writerows(_rows(_store(req)))
    return Response("﻿" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="timetable.csv"'})


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/export/schedule")
def export_schedule(req: Request):
    """Full schedule: Offerings (registrar layout for the term), Major courses (cohort grid), Legend."""
    from core.export_xlsx import full_schedule
    s = _store(req)
    with s.lock:
        try:
            data = full_schedule(viewed(s.ws))
        except ValueError as e:
            raise HTTPException(400, str(e))
    return Response(data, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="full_schedule.xlsx"'})


@router.get("/export/cohort")
def export_cohort(cohort: str, req: Request):
    """One cohort's grid (e.g. "CCE E2") plus Legend."""
    from core.export_xlsx import cohort_grid
    s = _store(req)
    with s.lock:
        try:
            data = cohort_grid(viewed(s.ws), cohort)
        except ValueError as e:
            raise HTTPException(400, str(e))
    name = cohort.replace(" ", "_")
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="cohort_{name}.xlsx"'})


@router.get("/export/year")
def export_year(year: int, req: Request):
    """One year's grid (all its cohorts, other departments' courses they take included) plus Legend."""
    from core.export_xlsx import year_grid
    s = _store(req)
    with s.lock:
        try:
            data = year_grid(viewed(s.ws), year)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="year_{year}.xlsx"'})

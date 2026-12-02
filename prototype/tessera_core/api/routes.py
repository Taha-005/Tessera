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
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from agent.describe import describe
from agent.explain import change_options, explain, facts
from agent.extract import extract
from agent.llm import LLMError, load_env
from agent.names import PrivateLLM, Pseudonyms
from api import models as m
from api.workspace import (
    EXAMPLES, ROOT, Store, add_usage, approved, core_rule, empty, next_id, normalize_offering, now,
    rule_problems, same_rule, term_errors, term_raw, view,
)
from core.registrar import display_names, import_registrar, read_groups
from core.solve import solve, solve_preferences_first

router = APIRouter(prefix="/api")


def _store(req: Request) -> Store:
    return req.app.state.store


def _llm(req: Request, term: dict):
    """The LLM client, wrapped so professor names are replaced by codes (P01...) in everything sent."""
    try:
        return PrivateLLM(req.app.state.llm_factory(), Pseudonyms.from_term(term))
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
        ws["instructors"] = [new if i == body.old else i for i in ws["instructors"]]
        for c in ws["courses"]:
            for sec in c["sections"]:
                if sec.get("instructor") == body.old:
                    sec["instructor"] = new
        for r in ws["rules"]:
            if r["params"].get("instructor_id") == body.old:
                r["params"]["instructor_id"] = new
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
    if not renames:
        return
    for c in ws["courses"]:
        for sec in c["sections"]:
            if sec.get("instructor") in renames:
                sec["instructor"] = renames[sec["instructor"]]
            for k, v in (sec.get("teachers") or {}).items():
                sec["teachers"][k] = renames.get(v, v)
    for r in ws["rules"]:
        if r["params"].get("instructor_id") in renames:
            r["params"]["instructor_id"] = renames[r["params"]["instructor_id"]]


# ------------------------------------------------------------------ agent: notes -> proposed rules


def _add_proposals(ws: dict, ex: dict, origin: str) -> None:
    for c in ex["constraints"]:
        if any(same_rule(c, r) for r in ws["rules"] if r["status"] in ("approved", "pending")):
            continue  # already there
        rule = {**core_rule(c), "id": next_id(ws, "N"), "status": "pending", "origin": origin}
        ws["rules"].append(rule)
    for q in ex["questions"]:
        if q.get("question"):
            n = len(ws["questions"]) + 1
            ws["questions"].append({"id": f"Q{n}", "note": q.get("note"), "question": q["question"],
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
    unclear = Pseudonyms.from_term(term).scan(notes)
    if unclear:  # a name we cannot hide safely is never sent: ask the person first
        with s.lock:
            ws = s.ws
            ws["questions"] = [q for q in ws["questions"] if q.get("kind") == "name" and q["status"] == "answered"]
            for u in unclear:
                ws["questions"].append({"id": f"Q{len(ws['questions']) + 1}", "kind": "name", "note": u["text"],
                                        "question": u["question"], "answer": None, "status": "open"})
            s.save()
            return _out(s)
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
        ws["questions"], ws["checker_rejected"] = [], []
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
        if q.get("kind") == "name":  # answered by code: put the right professor's name in the notes
            skip = body.answer.strip().lower() in ("skip", "ignore", "none", "nobody", "unknown")
            who = "(unknown person)" if skip else Pseudonyms.from_term(term).resolve(body.answer)
            if not who:
                raise HTTPException(422, f"Type one professor from the list (e.g. {', '.join(term['instructors'][:3])}), "
                                         "or 'skip' if this person is not one of ours.")
            word = re.escape(q["note"])
            s.ws["notes"] = re.sub(rf"(?<!\w){word}(?!\w)", who, s.ws["notes"])
            q.update(answer=who, status="answered")
            s.save()
            return _out(s)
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
        q.update(answer=body.answer.strip(), status="answered")
        _add_proposals(s.ws, ex, "answer")
        s.save()
        return _out(s)


# ------------------------------------------------------------------ rules


def _validated(body: m.RuleIn, rid: str, ws: dict) -> dict:
    rule = {"id": rid, "type": body.type, "hard": body.hard, "params": body.params,
            "source": (body.source or "").strip() or "added by hand"}
    if not body.hard:
        rule["weight"] = body.weight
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


def _solve(s: Store, mode: str) -> dict:
    with s.lock:
        ws = s.ws
        if not ws["courses"]:
            raise HTTPException(400, "Add at least one course before solving.")
        errs = term_errors(ws)
        if errs:
            raise HTTPException(422, {"errors": errs})
        term = copy.deepcopy(term_raw(ws))
        rules = [core_rule(r) for r in approved(ws)]
        soft = {r["id"] for r in rules if not r.get("hard", True)}
        ws["relaxed"] = [r for r in ws["relaxed"] if r in soft]
        relaxed = list(ws["relaxed"])
        limit = ws["settings"]["time_limit"]
    if mode == "weights":
        res = solve(term, rules, time_limit=limit)
        res["mode"] = "weights"
    else:
        res = solve_preferences_first(term, rules, relaxed, time_limit=limit)
    res["rules_used"] = [r["id"] for r in rules]
    res["solved_at"] = now()
    with s.lock:
        s.ws["result"], s.ws["explanation"] = res, None
        s.save()
    return res


@router.post("/solve", response_model=m.Workspace)
def solve_now(body: m.SolveIn, req: Request):
    s = _store(req)
    _solve(s, body.mode)
    with s.lock:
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
        res = copy.deepcopy(s.ws["result"])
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
            llm = PrivateLLM(req.app.state.llm_factory(), Pseudonyms.from_term(term))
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
            refs = [{"id": cid, "text": describe(core_rule(by_id[cid])), "source": by_id[cid].get("source"),
                     "hard": by_id[cid].get("hard", True), "weight": by_id[cid].get("weight")}
                    for cid in g["constraint_ids"] if cid in by_id]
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
        ws = s.ws
        exp = ws["explanation"] or {}
        offered = {o["id"]: o for g in exp.get("groups", []) for o in g["options"]}
        bad = [o for o in body.options if o not in offered]
        if bad:
            raise HTTPException(400, f"{', '.join(bad)} is not one of the offered options")
        for oid in dict.fromkeys(body.options):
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
        s.save()
    _solve(s, "preferences_first")
    with s.lock:
        return _out(s)


# ------------------------------------------------------------------ export


def _rows(s: Store) -> list[list]:
    with s.lock:
        res = s.ws["result"]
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


@router.get("/export/xlsx")
def export_xlsx(req: Request):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    rows = _rows(_store(req))
    wb = Workbook()
    ws = wb.active
    ws.title = "Timetable"
    for r in rows:
        ws.append(r)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="840132")
    for col, width in zip("ABCDEFGHI", (28, 12, 12, 12, 30, 16, 8, 8, 8)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="timetable.xlsx"'})


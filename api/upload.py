"""Any-format upload (courses or professors), release 3.

1. Code reads the file (CSV/Excel), skips title and blank rows, finds the header, describes each column's
   SHAPE. 2. The LLM sees only headers (name-checked) + shapes and proposes a mapping, flagging unsure
   columns; code makes its own guess and marks disagreements unsure. A remembered mapping (same headers)
   skips the LLM. 3. Preview: code normalizes and checks every row. 4. Apply after the person approves.
"""

from __future__ import annotations

import base64
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from agent.llm import LLMError
from api import models as m
from api.workspace import AUB_SLOTS, normalize_offering, view
from core.registrar import display_names, person_key
from core.table_reader import COURSE_FIELDS, PROF_FIELDS, course_code, guess, person, read_table, shape
from db.llm_log import app_llm  # each call recorded (B6)

router = APIRouter(prefix="/api/upload")


class DetectIn(BaseModel):
    filename: str
    content_base64: str


TABLE = {"kind": "table", "label": "another table",
         "how": "the agent proposes which column is what (it sees only headers and what the values look like); "
                "you check it before anything is added"}


def detect_kind(filename: str, data: bytes) -> dict[str, str]:
    """Which import a file goes to, by code only: a registrar export (its columns) -> the registrar parser;
    a faculty list (.xlsx with Last Name / First Name) -> the faculty import; anything else -> AI column mapping."""
    import csv
    import io

    from core.registrar import REGISTRAR_COLUMNS
    name = filename.lower()
    if name.endswith((".csv", ".txt")):
        first = data.decode("utf-8-sig", errors="replace").splitlines()[:1]
        cols = {c.strip() for c in next(csv.reader(first), [])} if first else set()
        if REGISTRAR_COLUMNS <= cols:
            return {"kind": "registrar", "label": "registrar export",
                    "how": "read by the registrar parser (no AI). It replaces the offering: courses, sections, "
                           "rules and the last result (your notes are kept). Times in the file are not used."}
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001 - not a workbook we can open: let the table reader say why
            return TABLE
        for sheet in wb.worksheets:
            head = next((r for r in sheet.iter_rows(values_only=True) if any(r)), None)
            if head and {"last name", "first name"} <= {str(h or "").strip().lower() for h in head}:
                return {"kind": "faculty", "label": "faculty list",
                        "how": "read by the faculty import (no AI): names and ranks; names already used are "
                               "renamed if a new duplicate last name needs an initial."}
    return TABLE


@router.post("/detect")
def detect(body: DetectIn) -> dict[str, str]:
    """The one "Import file" button (Courses tab, Assistant): which import this file goes to, shown before applying."""
    try:
        data = base64.b64decode(body.content_base64)
    except ValueError:
        raise HTTPException(422, "Could not read this file: the upload was damaged") from None
    return detect_kind(body.filename, data)


class UploadIn(BaseModel):
    filename: str
    content_base64: str
    kind: Literal["courses", "professors"] | None = None
    mapping: dict[str, str] | None = None   # header -> field, from the person's fixes in the preview


def _sig(headers: list[str]) -> str:
    return "|".join(sorted(h.strip().lower() for h in headers))


def _ask_llm(req: Request, ws: dict, headers: list[str], shapes: dict[str, str]) -> dict:
    msg = [{"role": "system", "content":
            "You map the columns of a university spreadsheet. Decide if it lists COURSES (an offering: course "
            "codes, sections, who teaches) or PROFESSORS (a faculty list). Course fields: "
            + ", ".join(COURSE_FIELDS) + ". Professor fields: " + ", ".join(PROF_FIELDS) + ". "
            "'instructor' = one cell with a person's full name; first_name/last_name = separate columns; "
            "'section' = a section number per row; 'sections' = how many sections a course has. You see only "
            "headers and a description of each column's values, never the values. Put any column you are not "
            "sure about in 'unsure'. Return JSON: {\"kind\": \"courses\"|\"professors\", "
            "\"columns\": {\"<header>\": \"<field>\"}, \"unsure\": [\"<header>\"]}"},
           {"role": "user", "content": str({h: shapes[h] for h in headers})}]
    llm = app_llm(req.app)
    out = llm.chat_json(msg, step="upload_mapping")
    out["columns"] = dict(out.get("columns") or {})
    out["unsure"] = list(out.get("unsure") or [])
    from api.workspace import add_usage
    add_usage(ws, llm)
    return out


def _normalize(kind: str, mapping: dict[str, str], headers: list[str], rows: list[list[str]], ws: dict):
    col = {f: headers.index(h) for h, f in mapping.items() if h in headers and f != "ignore"}
    get = lambda r, f: r[col[f]].strip() if f in col and col[f] < len(r) else ""  # noqa: E731
    known = {c["id"] for c in ws["courses"]}
    out, problems = [], []
    for i, r in enumerate(rows, 1):
        p = person(get(r, "first_name"), get(r, "last_name"), get(r, "instructor") or get(r, "name"))
        if kind == "courses":
            raw = get(r, "course")
            code = course_code(raw)
            if not code:
                problems.append({"row": i, "issue": f"no course code in {raw!r}" if raw else "no course code"})
                continue
            n = get(r, "sections")
            if n and not n.isdigit():
                problems.append({"row": i, "issue": f"number of sections {n!r} is not a number"})
                n = ""
            out.append({"course": code, "title": get(r, "title"), "section": get(r, "section"),
                        "sections": int(n) if n else None, "person": p, "type": get(r, "type")})
        else:
            if not p:
                problems.append({"row": i, "issue": "no name"})
                continue
            teach, bad = [], []
            for x in [t for t in get(r, "can_teach").replace(",", ";").split(";") if t.strip()]:
                c = course_code(x)
                (teach if c in known else bad).append(c or x.strip())
            if bad:
                problems.append({"row": i, "issue": f"not in the offering, left out: {', '.join(bad)}"})
            out.append({"person": p, "rank": get(r, "rank"), "can_teach": teach})
    return out, problems


def _courses_summary(rows: list[dict]) -> dict[str, dict]:
    by: dict[str, dict] = {}
    for r in rows:
        c = by.setdefault(r["course"], {"title": "", "rows": 0, "sections": None, "section_ids": set(), "people": []})
        c["rows"] += 1
        c["title"] = c["title"] or r["title"]
        if r["sections"]:
            c["sections"] = max(c["sections"] or 0, r["sections"])
        if r["section"]:
            c["section_ids"].add(r["section"])
        if r["person"] and r["person"] not in c["people"]:
            c["people"].append(r["person"])
    for c in by.values():
        c["n"] = c["sections"] or len(c["section_ids"]) or c["rows"]
    return by


def _read(body: UploadIn):
    try:
        return read_table(body.filename, base64.b64decode(body.content_base64))
    except Exception as e:  # noqa: BLE001 - any parse failure is the user's file
        raise HTTPException(422, f"Could not read this file: {e}") from None


@router.post("/preview")
def preview(body: UploadIn, req: Request) -> dict[str, Any]:
    headers, rows, skipped = _read(body)
    shapes = {h: shape([r[i] for r in rows if i < len(r)]) for i, h in enumerate(headers)}
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        code = guess(headers)
        remembered = (ws.get("mappings") or {}).get(_sig(headers))
        unsure: list[str] = []
        if body.mapping:
            mapping, kind, source = body.mapping, body.kind or (remembered or {}).get("kind"), "your fixes"
        elif remembered:
            mapping, kind, source = remembered["columns"], remembered["kind"], "remembered from an earlier file"
        else:
            try:
                ans = _ask_llm(req, ws, headers, shapes)
                mapping = {h: ans["columns"].get(h, "ignore") for h in headers}
                kind, source = ans.get("kind"), "proposed by the agent"
                same = lambda a, b: a == b or {a, b} == {"instructor", "name"}  # noqa: E731 - one person per cell either way
                unsure = [h for h in headers if h in ans.get("unsure", []) or (code[h] != "ignore" and not same(code[h], mapping[h]))]
            except (LLMError, ValueError, KeyError, TypeError) as e:
                mapping, kind, source = code, None, f"guessed from the header words (agent unavailable: {str(e)[:80]})"
                unsure = [h for h in headers if code[h] == "ignore"]
        kind = body.kind or kind or ("professors" if "can_teach" in mapping.values() or "rank" in mapping.values()
                                     else "courses")
        allowed = COURSE_FIELDS if kind == "courses" else PROF_FIELDS
        unsure += [h for h, f in mapping.items() if f not in allowed and h not in unsure]
        norm, problems = _normalize(kind, mapping, headers, rows, ws)
        s.save()
    summary = ({c: {"title": v["title"], "sections": v["n"], "taught by": [f"{first} {last}".strip() for last, first in v["people"]]}
                for c, v in _courses_summary(norm).items()} if kind == "courses"
               else {f"{p['person'][1]} {p['person'][0]}".strip(): {"rank": p["rank"], "can teach": p["can_teach"]}
                     for p in norm})
    return {"kind": kind, "headers": headers, "shapes": shapes, "mapping": mapping, "unsure": unsure,
            "source": source, "skipped_above_header": skipped, "rows": len(rows), "problems": problems,
            "summary": summary, "fields": list(allowed)}


@router.post("/apply", response_model=m.Workspace)
def apply(body: UploadIn, req: Request):
    if not body.mapping or not body.kind:
        raise HTTPException(400, "Preview the file and approve its columns first.")
    headers, rows, _ = _read(body)
    s = req.app.state.store
    with s.lock:
        ws = s.ws
        norm, _problems = _normalize(body.kind, body.mapping, headers, rows, ws)
        # People: one name per person on screen (initials only for duplicate last names).
        old = {(p["last"], p["first"]): n for n, p in (ws.get("people") or {}).items()}
        new = [r["person"] for r in norm if r.get("person")]
        shown = display_names(list(old) + new)
        from api.routes import _apply_renames
        _apply_renames(ws, {n: shown[k] for k, n in old.items() if shown.get(k) and shown[k] != n})
        ws["people"] = {shown[k]: {"last": k[0], "first": k[1]} for k in dict.fromkeys(list(old) + new) if k in shown}
        ws["instructors"] = list(dict.fromkeys(ws["instructors"] + [shown[k] for k in new]))
        if body.kind == "courses":
            courses = {c["id"]: c for c in ws["courses"]}
            for cid, v in _courses_summary(norm).items():
                pool = [shown[p] for p in v["people"]]
                if cid in courses:
                    c = courses[cid]
                    c["pool"] = list(dict.fromkeys((c.get("pool") or []) + pool))
                    c["title"] = c.get("title") or v["title"]
                else:
                    ws["courses"].append({
                        "id": cid, "title": v["title"], "pool": pool,
                        "components": [{"kind": "lecture", "name": "lecture", "teacher": "section",
                                        "slot_kinds": [k for k in ("lecture_MWF", "lecture_TR") if k in ws["slot_kinds"]]
                                        or list(ws["slot_kinds"])[:1]}],
                        "sections": [{"id": f"{cid}-{i}"} for i in range(1, v["n"] + 1)]})
            if not ws["slot_kinds"]:
                ws["slot_kinds"] = dict(AUB_SLOTS)
        else:
            ranks = {person_key(*r["person"]): r["rank"] for r in norm if r["rank"]}
            fac = {person_key(f["last"], f["first"]): f for f in ws.get("faculty", [])}
            for r in norm:
                k = person_key(*r["person"])
                if r["rank"]:
                    fac[k] = {"last": r["person"][0], "first": r["person"][1], "rank": ranks[k]}
                for cid in r["can_teach"]:
                    c = next(x for x in ws["courses"] if x["id"] == cid)
                    c["pool"] = list(dict.fromkeys((c.get("pool") or []) + [shown[r["person"]]]))
            ws["faculty"] = list(fac.values())
        ws.setdefault("mappings", {})[_sig(headers)] = {"kind": body.kind, "columns": body.mapping}
        normalize_offering(ws)
        s.save()
        return view(ws)

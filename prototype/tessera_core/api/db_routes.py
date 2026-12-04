"""Database endpoints (prefix /api/db). Thin: every read and write goes through the db/ package.

Errors: a refused value -> 422 with the reason, an unknown record -> 404.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api import models as m
from db import documents as docs
from db import catalogue, changes, history, imports, llm_log, planning, schedules
from db import rules as dbrules
from db import start_term
from db import workspace as dbw
from db import reference as ref
from db.engine import ensure_ready, transaction
from db.errors import NotFound, Refused
from db.store import REQUEST, RequestInfo
from db.workspace import Stale

router = APIRouter(prefix="/api/db", tags=["database"])


@contextmanager
def errors() -> Iterator[None]:
    try:
        yield
    except Stale as e:
        raise HTTPException(409, str(e)) from None
    except NotFound as e:
        raise HTTPException(404, str(e)) from None
    except Refused as e:
        raise HTTPException(422, str(e)) from None
    except IntegrityError as e:
        raise HTTPException(422, f"refused by the database: {e.orig}") from None


@contextmanager
def tx():
    """One transaction on the database (created/upgraded on first use), with errors as HTTP answers."""
    with errors(), transaction(ensure_ready()) as s:
        yield s


# ------------------------------------------------------------------ reference data


@router.get("/terms")
def list_terms(req: Request):
    """Every term, oldest first; `current` marks the one the app shows, `has_workspace` the ones with an entry."""
    current, _ = req.app.state.store.current()
    with tx() as s:
        return [{"id": t.id, "name": t.name, "season": t.season, "academic_year": t.academic_year,
                 "status": t.status, "approved_version_id": t.approved_version_id, "current": t.id == current,
                 "has_workspace": dbw.has_entry(s, t.id)} for t in ref.list_terms(s)]


@router.post("/terms")
def add_term(body: dict):
    """Create a term (refused with 422 if it exists or the season/year is wrong); it starts with no workspace."""
    with errors(), tx() as s:
        t = ref.add_term(s, str(body.get("season", "")), str(body.get("academic_year", "")),
                         str(body.get("status") or "planning"))
        return {"id": t.id, "name": t.name}


@router.get("/settings")
def app_settings(req: Request):
    """What the header needs: the deployment mode (`local` / `cloud`) and the current term."""
    term, version = req.app.state.store.current()
    with tx() as s:
        t = ref.get_term(s, term)
        return {"mode": req.app.state.mode, "current_term": {"id": t.id, "name": t.name}, "version": version}


@router.put("/terms/current")
def set_current_term(body: dict, req: Request):
    """Switch the term the app shows and edits (refused while a solve or a card reading runs)."""
    with errors():
        req.app.state.store.switch(str(body.get("term_id", "")).strip())
    term, version = req.app.state.store.current()
    return {"id": term, "version": version}


@router.get("/terms/{term_id}/export-file")
def export_workspace_file(term_id: str, req: Request):
    """The term's workspace entry as a JSON file (a backup; solver results included in full)."""
    with errors():
        ensure_ready()
        data, version = req.app.state.store.entry_for(term_id)
    if data is None:
        raise HTTPException(404, f"term {term_id} has no workspace yet")
    return Response(json.dumps(data, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="workspace_{term_id}_v{version}.json"'})


@router.post("/terms/{term_id}/import-file")
async def import_workspace_file(term_id: str, req: Request, file: UploadFile = File(...), replace: bool = False,
                                confirm_no_real_data: bool = False):
    """Load a workspace JSON file into a term with no entry yet (or replace its entry with replace=true).
    In cloud mode the file must hold fake data only: confirm_no_real_data=true is required."""
    if req.app.state.mode == "cloud" and not confirm_no_real_data:
        raise HTTPException(422, "Cloud: fake data only. Confirm the file holds no real data (confirm_no_real_data=true).")
    raw = await file.read()
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise HTTPException(422, f"this file is not JSON: {e}") from None
    with errors():
        ensure_ready()
        version = req.app.state.store.put_entry(term_id, data, replace)
    return {"term_id": term_id, "version": version, "replaced": replace}


@router.post("/terms/{term_id}/start-from/{source_term_id}")
def start_term_from(term_id: str, source_term_id: str, req: Request, replace: bool = False):
    """Build a term's workspace from another term's (normally last year's same term): the offering's structure,
    permanent rules, cards to re-approve, proposed teachers, the term's core plan. Refused if the term already
    has a workspace, unless replace=true."""
    store = req.app.state.store
    with errors():
        ensure_ready()
        source, _ = store.entry_for(source_term_id)
        if source is None:
            raise NotFound(f"term {source_term_id} has no workspace to start from")
        with transaction(ensure_ready()) as s:
            if source_term_id == term_id:
                raise Refused("a term cannot start from itself")
            dbw.term_status_for_import(s, term_id, replace)
            entry = start_term.build_entry(s, source, source_term_id, term_id)
        version = store.put_entry(term_id, entry, replace)
    rep = entry["start_report"]
    return {"term_id": term_id, "version": version, "from_term": source_term_id,
            "changed_structure": rep["changed_structure"], "proposed": rep["proposed"], "notes": rep["notes"],
            "rules_copied": rep["rules_copied"]}


@router.post("/workspace/proposed-teachers", response_model=m.Workspace)
def decide_proposed_teacher(body: dict, req: Request):
    """Approve (joins the can-teach list) or reject a teacher proposed when the term was started."""
    from api.routes import _out
    store = req.app.state.store
    with errors(), store.lock:
        start_term.decide_teacher(store.ws, str(body.get("course_id", "")), str(body.get("name", "")),
                                  bool(body.get("approve", True)))
        store.save()
        return _out(store)


@router.post("/workspace/cards/{name}/keep", response_model=m.Workspace)
def keep_card_value(name: str, body: dict, req: Request):
    """A card's rank or full/part time differs from the faculty list and is newer: keep `faculty` (the
    faculty list's value) or `card` (the card's value; the person in the database is updated). Logged."""
    from api.routes import _out
    from api.workspace import now
    from db import cards as dbcards
    store = req.app.state.store
    info = REQUEST.get()
    with errors(), store.lock:
        ws = store.ws
        try:
            store.save(during=lambda s: dbcards.choose(s, ws, name, str(body.get("field", "")), str(body.get("keep", "")),
                                                       info.client if info else "server", now(), store.term_id))
        except (NotFound, Refused):
            store.reload()  # nothing was saved: drop any half-made change
            raise
        return _out(store)


@router.get("/course-formats")
def course_formats():
    with tx() as s:
        return start_term.list_formats(s)


@router.put("/course-formats/{code}")
def set_course_format(code: str, req: Request, body: dict | None = None):
    """Make a course's format the usual one: from the body's `format`, else from the current term's course."""
    fmt = (body or {}).get("format")
    if fmt is None:
        store = req.app.state.store
        with store.lock:
            course = next((c for c in store.ws["courses"] if c["id"] == code), None)
            fmt = start_term.format_of(course) if course else None
        if fmt is None:
            raise HTTPException(404, f"the current term has no course {code}")
    with tx() as s:
        row = start_term.set_format(s, code, fmt)
        return {"course_code": row.course_code, "format": row.format, "updated_at": row.updated_at}


@router.get("/ranks")
def list_ranks():
    with tx() as s:
        return ref.list_ranks(s)


@router.post("/ranks")
def add_rank(body: dict):
    with tx() as s:
        return {"name": ref.add_rank(s, str(body.get("name", ""))).name}


@router.get("/ranks/table")
def rank_table():
    """Every rank with its required teaching load per term (courses; empty = not given)."""
    with tx() as s:
        return dbrules.rank_table(s)


@router.put("/ranks/{name}")
def set_rank_required(name: str, body: dict):
    """Set (or clear with null) a rank's required load: the default target of "full-timers first"."""
    with tx() as s:
        r = dbrules.set_courses_required(s, name, body.get("courses_required"))
        out = {"name": r.name, "courses_required": r.courses_required}
    dbrules.forget_targets()
    return out


@router.put("/rules/{rule_id}/scope", response_model=m.Workspace)
def set_rule_scope(rule_id: str, body: dict, req: Request):
    """A rule's scope: `permanent` (copied to the next term) or `this_term`. Answers the workspace."""
    from api.routes import _out
    store = req.app.state.store
    with errors(), store.lock:
        dbrules.set_scope(store.ws, rule_id, str(body.get("scope", "")))
        store.save()
        return _out(store)


@router.get("/people")
def list_people(active_only: bool = False):
    with tx() as s:
        return [{"id": p.id, "last": p.last, "first": p.first, "display_name": p.display_name, "rank": p.rank,
                 "kind": p.kind, "active": p.active} for p in ref.list_people(s, active_only)]


@router.get("/courses")
def list_courses():
    with tx() as s:
        return ref.list_courses(s)


# ------------------------------------------------------------------ documents


@router.post("/documents")
async def upload_document(file: UploadFile = File(...), kind: str = Form(...), term_id: str | None = Form(None),
                          catalogue_year: str | None = Form(None)):
    data = await file.read(docs.MAX_BYTES + 1)
    with errors():
        ensure_ready()
        doc, again = docs.upload(file.filename or "", data, kind, term_id or None, catalogue_year or None)
    return {**docs.as_dict(doc), "already_stored": again}


@router.get("/documents")
def list_documents(kind: str | None = None, term_id: str | None = None):
    with tx() as s:
        return [docs.as_dict(d) for d in docs.list_documents(s, kind, term_id)]


@router.get("/documents/{document_id}/file")
def download_document(document_id: int):
    with tx() as s:
        doc = docs.get(s, document_id)
        path = docs.path_of(doc)
    if not path.exists():
        raise HTTPException(404, "the stored file is missing from the files folder")
    return FileResponse(path, filename=doc.filename.replace("/", "_").replace("\\", "_") or path.name)


@router.delete("/documents/{document_id}")
def remove_document(document_id: int):
    with tx() as s:
        return docs.as_dict(docs.remove(s, document_id))


@router.post("/documents/{document_id}/preview")
def preview_document(document_id: int):
    """What reading this document would save, and every problem found. Saves nothing."""
    with errors():
        return imports.preview(document_id, ensure_ready())


@router.post("/documents/{document_id}/import")
def import_document(document_id: int):
    """Read the document and save it, all or nothing."""
    with errors():
        return imports.save(document_id, ensure_ready())


# ------------------------------------------------------------------ history questions


@router.get("/people/{person_id}/history")
def teaching_history(person_id: int):
    with tx() as s:
        return history.teaching_history(s, person_id)


@router.get("/people/{person_id}/terms/{term_id}")
def courses_taught(person_id: int, term_id: str):
    with tx() as s:
        return history.courses_taught(s, person_id, term_id)


@router.get("/courses/{code}/taught")
def who_taught(code: str):
    with tx() as s:
        return history.who_taught(s, code)


# ------------------------------------------------------------------ catalogue


@router.get("/catalogue/expected")
def expected_courses(program: str, cohort: str, term_id: str):
    """The catalogue's courses for a program cohort in a term (or 'catalogue YYYY-YY not loaded')."""
    with tx() as s:
        return catalogue.expected_courses(s, program, cohort, term_id)


@router.get("/terms/{term_id}/core-plan-check")
def core_plan_check(term_id: str):
    """The department's core plan vs the catalogue: courses on only one side, per season/cohort/program."""
    with tx() as s:
        return planning.core_plan_check(s, term_id)


# ------------------------------------------------------------------ saved schedules


def _workspace(req: Request) -> dict:
    """A copy of the live working copy (read only: the database never changes it)."""
    store = req.app.state.store
    with store.lock:
        return copy.deepcopy(store.ws)


@router.post("/terms/{term_id}/versions")
def save_version(term_id: str, req: Request, body: dict | None = None):
    """Save the workspace's last solver result as a Tessera draft version of this term."""
    ws = _workspace(req)
    with tx() as s:
        v = schedules.save_from_result(s, term_id, ws, note=(body or {}).get("note"))
        return {"id": v.id, "number": v.number, "status": v.status}


@router.post("/terms/{term_id}/versions/department")
def department_version(term_id: str, body: dict | None = None):
    """Build a `department` draft version from the term's history."""
    with tx() as s:
        v = schedules.build_department_version(s, term_id, note=(body or {}).get("note"))
        return {"id": v.id, "number": v.number, "status": v.status}


@router.get("/terms/{term_id}/versions")
def list_versions(term_id: str):
    """The term's versions. `in_use`: the timetable in use is this version; `slots`: where the term's
    workspace points to it (result, draft_result, compare.a, compare.b); `has_result`: it can be Used."""
    from db.store import pointers
    with tx() as s:
        out = schedules.list_versions(s, term_id)
        row = dbw.get_entry(s, term_id)
        ptr = pointers(row.data if row else None)
        stored = set(s.scalars(select(schedules.ScheduleVersion.id).where(
            schedules.ScheduleVersion.term_id == term_id, schedules.ScheduleVersion.result.is_not(None)))) if out else set()
        for v in out:
            v["slots"] = sorted(k for k, vid in ptr.items() if vid == v["id"])
            v["in_use"] = ptr.get("result") == v["id"]
            v["has_result"] = v["id"] in stored
        return out


@router.post("/versions/{version_id}/use", response_model=m.Workspace)
def use_version(version_id: int, req: Request):
    """Use a saved draft (or an approved version): it becomes the timetable in use, shown on the Timetable
    tab. Only a version of the current term saved with its whole answer (a solve) can be used."""
    from api.routes import _out
    store = req.app.state.store
    with errors(), store.lock:
        term_id, _ = store.current()
        with tx() as s:
            v = s.get(schedules.ScheduleVersion, version_id)
            if v is None or v.term_id != term_id:
                raise NotFound(f"the current term {term_id} has no version {version_id}")
            if v.result is None:
                raise Refused(f"version {v.number} was not saved from a solve here: it can be exported, not used")
            res = copy.deepcopy(v.result)
        ws = store.ws
        ws["result"], ws["explanation"] = res, None
        cmp_ = ws.get("compare")
        if cmp_:
            from db.store import result_hash
            h = result_hash(res)
            cmp_["used"] = next((k for k in ("a", "b") if isinstance(cmp_.get(k), dict) and result_hash(cmp_[k]) == h), None)
            cmp_["shown"] = None
        store.save()
        return _out(store)


@router.get("/versions/compare")
def compare_versions(a: int, b: int):
    with tx() as s:
        return schedules.compare(s, a, b)


@router.get("/versions/{version_id}")
def version_rows(version_id: int):
    with tx() as s:
        return schedules.version_rows(s, version_id)


@router.post("/versions/{version_id}/approve")
def approve_version(version_id: int):
    with tx() as s:
        v = schedules.approve(s, version_id)
        return {"id": v.id, "number": v.number, "status": v.status, "approved_at": v.approved_at}


@router.delete("/versions/{version_id}")
def delete_version(version_id: int):
    from db.store import pointers
    with tx() as s:
        v = s.get(schedules.ScheduleVersion, version_id)
        row = dbw.get_entry(s, v.term_id) if v else None
        used = sorted(k for k, vid in pointers(row.data if row else None).items() if vid == version_id)
        if used:
            raise Refused(f"the term's workspace still shows this draft ({', '.join(used)}): use or solve another first")
        schedules.delete_draft(s, version_id)
        return {"deleted": version_id}


@router.post("/terms/{term_id}/export")
def export_version(term_id: str, req: Request, body: dict | None = None):
    """Excel in the department layout. Export saves first: without a version id, the workspace's last result
    is saved as a draft, then exported."""
    version_id = (body or {}).get("version_id")
    with tx() as s:
        if version_id is None:
            store = req.app.state.store
            ws = _workspace(req)
            if store.current()[0] == term_id:   # the result on screen was saved when it was solved: reuse it
                version_id = store.version_of(schedules.shown_result(ws))
            if version_id is None:
                version_id = schedules.save_from_result(s, term_id, ws, note="saved by export").id
        elif s.get(schedules.ScheduleVersion, int(version_id)) is None or \
                s.get(schedules.ScheduleVersion, int(version_id)).term_id != term_id:
            raise NotFound(f"term {term_id} has no version {version_id}")
    with tx() as s:
        data = schedules.export_xlsx(s, int(version_id))
        name = schedules.export_filename(s, int(version_id))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                             "X-Version-Id": str(version_id)})


# ------------------------------------------------------------------ logs


@router.get("/log")
def change_log(term_id: str | None = None, document_id: int | None = None, limit: int = 100):
    """Latest changes first (add-only log)."""
    with tx() as s:
        return changes.recent(s, term_id, document_id, limit)


@router.get("/llm/calls")
def llm_calls(term_id: str | None = None, limit: int = 100):
    with tx() as s:
        return llm_log.calls(s, term_id, limit)


@router.get("/llm/metrics")
def llm_metrics(term_id: str | None = None):
    """Cost and calls per term and step, average and slowest seconds per step, failure and retry rates."""
    with tx() as s:
        return llm_log.metrics(s, term_id)


# ------------------------------------------------------------------ workspace version (every /api request)


WRITES = ("POST", "PUT", "PATCH", "DELETE")
WORKSPACE_DB_PATHS = ("/api/db/rules/", "/api/db/workspace/")  # /api/db writes that edit the workspace


async def workspace_headers(request: Request, call_next):
    """Stale saves are refused: a write carrying X-Workspace-Version (and X-Workspace-Term) older than a save
    made by another tab answers 409 before anything runs; every /api answer carries the current term's
    X-Workspace-Version and X-Workspace-Term. /api/db/... writes are not checked here (they do not edit the
    workspace; import-file and start-from check the entry themselves)."""
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)
    store = request.app.state.store
    h = request.headers
    seen = h.get("x-workspace-version")
    check = request.method in WRITES and (not path.startswith("/api/db/") or path.startswith(WORKSPACE_DB_PATHS))
    info = RequestInfo(client=h.get("x-tessera-client") or f"anon-{uuid.uuid4().hex[:8]}",
                       seen=int(seen) if check and seen and seen.isdigit() else None,
                       term=(h.get("x-workspace-term") or None) if check else None)
    token = REQUEST.set(info)
    try:
        why = store.stale(info)
        if why:
            return _versioned(JSONResponse({"detail": why}, status_code=409), store)
        return _versioned(await call_next(request), store)
    finally:
        REQUEST.reset(token)


def _versioned(response, store):
    try:
        term, version = store.current()
    except Exception:  # noqa: BLE001 - a broken database must not hide the answer itself
        return response
    response.headers["X-Workspace-Version"] = str(version)
    response.headers["X-Workspace-Term"] = term
    return response

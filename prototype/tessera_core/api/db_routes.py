"""Database endpoints (prefix /api/db). Thin: every read and write goes through the db/ package.

Errors: a refused value -> 422 with the reason, an unknown record -> 404.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import copy
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.exc import IntegrityError

from db import documents as docs
from db import catalogue, changes, history, imports, llm_log, planning, schedules
from db import reference as ref
from db.engine import ensure_ready, transaction
from db.errors import NotFound, Refused

router = APIRouter(prefix="/api/db", tags=["database"])


@contextmanager
def errors() -> Iterator[None]:
    try:
        yield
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
def list_terms():
    with tx() as s:
        return [{"id": t.id, "name": t.name, "season": t.season, "academic_year": t.academic_year,
                 "status": t.status, "approved_version_id": t.approved_version_id} for t in ref.list_terms(s)]


@router.post("/terms")
def add_term(body: dict):
    with tx() as s:
        t = ref.add_term(s, str(body.get("season", "")), str(body.get("academic_year", "")),
                         str(body.get("status") or "planning"))
        return {"id": t.id, "name": t.name}


@router.get("/ranks")
def list_ranks():
    with tx() as s:
        return ref.list_ranks(s)


@router.post("/ranks")
def add_rank(body: dict):
    with tx() as s:
        return {"name": ref.add_rank(s, str(body.get("name", ""))).name}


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
    with tx() as s:
        return schedules.list_versions(s, term_id)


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
    with tx() as s:
        schedules.delete_draft(s, version_id)
        return {"deleted": version_id}


@router.post("/terms/{term_id}/export")
def export_version(term_id: str, req: Request, body: dict | None = None):
    """Excel in the department layout. Export saves first: without a version id, the workspace's last result
    is saved as a draft, then exported."""
    version_id = (body or {}).get("version_id")
    with tx() as s:
        if version_id is None:
            version_id = schedules.save_from_result(s, term_id, _workspace(req), note="saved by export").id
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

# Tessera database

SQLite + SQLAlchemy 2.x + Alembic (batch mode). It keeps everything that spans terms or must be kept:
reference data, uploaded documents, history of past terms, planning inputs, saved schedules and logs.
The live working copy of a term (`api/workspace.py` `Store`, `workspace.json`) is **not** stored here yet.

Rules the package keeps:
- Every write goes through the functions in `db/` (inside `db.engine.transaction()`: all or nothing).
- Foreign keys are ON for every connection; allowed values are CHECK constraints; required fields are NOT NULL.
- Every import: preview first (writes nothing), then save in ONE transaction, with one change-log row.
- Real department data never goes to GitHub: `*.db` and `files/` are gitignored.

Choices made while building it: [`DECISIONS.md`](DECISIONS.md).

## Setup

From `prototype/tessera_core/`, after `pip install -r requirements.txt` (adds SQLAlchemy, Alembic, python-multipart):

```
alembic -c db/alembic.ini upgrade head      # create or upgrade the database file
python -m pytest -q tests/test_db_*.py      # the database tests (invented data only)
```

The backend also upgrades the database to the latest version the first time a `/api/db/...` endpoint is
used, so starting the app as in the main README is enough.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TESSERA_DB` | `tessera.db` in this app folder | the database file |
| `TESSERA_FILES` | `files/` in this app folder | uploaded files, saved as `<document id>.<ext>` |
| `TESSERA_COMMIT` | `git rev-parse HEAD` | code version stored with a saved Tessera schedule |

New schema change: edit `db/models.py`, then
`alembic -c db/alembic.ini revision --autogenerate -m "..."`, review the file (add triggers by hand),
and `alembic -c db/alembic.ini check` must say "No new upgrade operations detected".

## Tables (one line each)

| Table | What it holds |
| --- | --- |
| `term` | a term by Banner code (`202710` = Fall 2026-27): name, season, academic year, status, approved version |
| `rank` | academic ranks (seeded with 6; editable) |
| `person` | faculty: last, first, unique display name, rank, full/part time, active (never deleted) |
| `course` | every course code, lecture or lab (lab exactly when the code ends in L) |
| `lecture_course` / `lab_course` | prefix, number, title, credits, department; 435 and 435L are never linked |
| `cross_list` | two codes that are one class in a term (one pair, smaller code first) |
| `user` | app users with a role (admin / scheduler / viewer); not used yet |
| `document` | an uploaded .csv/.xlsx: kind, term or catalogue year, original name, sha256, status |
| `section` | a section of a term from the department's schedule: CRN, course, caps, major, restriction, note |
| `meeting` | a weekly meeting of a section: lecture / recitation / lab, days, start, end, building, room |
| `teaching` | who taught a section (lecture instructor or lab-course instructor), as written + linked person |
| `catalogue_plan` | a program's study plan per catalogue year: term I-XI, course or elective wording, credits |
| `projection` | projected students per term, cohort E1-E4 and program |
| `dept_core_plan` | the department's core plan: courses per season, cohort and program |
| `other_demand` | other departments' students in our courses; courses offered only to other departments |
| `lab_category` | lab lists of a term (core, restricted per program, elective) |
| `schedule_version` | a saved timetable (numbered per term): origin, mode, status, inputs, checker result |
| `schedule_row` | one meeting of a saved version in the department's Excel layout |
| `change_log` | every change with before/after, written in the same transaction; add-only |
| `llm_call` | every LLM call: step, model, time, tokens, cost, ok/error, retries, masked text sent; add-only |

Approved schedule versions and their rows, `change_log` and `llm_call` are protected by SQLite triggers.

## Readers (one per document kind)

Upload a file, preview it, then import it (the HTTP API is under `/api/db`):

```
POST /api/db/terms                     {"season": "fall", "academic_year": "2026-27"}
POST /api/db/documents                 multipart: file, kind, term_id or catalogue_year
POST /api/db/documents/{id}/preview    what would be saved + every problem (saves nothing)
POST /api/db/documents/{id}/import     save, all or nothing
GET  /api/db/documents[?kind=&term_id=]    GET /api/db/documents/{id}/file    DELETE /api/db/documents/{id}
```

From Python: `db.documents.upload(...)`, `db.imports.preview(id)`, `db.imports.save(id)`.

| Kind | File | Reader | Saves |
| --- | --- | --- | --- |
| `faculty_list` | .xlsx with Last Name, First Name, Rank, full/part time | `readers/faculty_list.py` | people (adds, updates, sets missing ones inactive), then links teaching rows |
| `dept_schedule` | the department's term schedule .xlsx (two known layouts) | `readers/dept_schedule.py` | sections, meetings, teaching, new courses, cross-lists (header names: `HEADERS` at the top) |
| `registrar_export` | registrar CSV (term, crn, ..., seat_cap, ...) | `readers/registrar_export.py` | `section.seat_cap` only, matched by term + CRN |
| `catalogue_plan` | CSV: program, term_no, season, course_code / placeholder, credits | `readers/catalogue_plan.py` | the plan of each program in the file for that catalogue year (replaces it) |
| `planning_workbook` | .xlsx, sheet "Projection" | `readers/planning_workbook.py` | projections, core plan, other demand, lab lists (replaces the term's) + core plan vs catalogue |
| `draft_timetable` | .xlsx | (none yet) | stored only |

Other endpoints: `GET /people`, `/ranks`, `/courses`, `/people/{id}/history`, `/people/{id}/terms/{term}`,
`/courses/{code}/taught`, `/catalogue/expected?program=&cohort=&term_id=`, `/terms/{term}/core-plan-check`,
saved schedules (`POST /terms/{term}/versions` saves the workspace's last result, `POST
/terms/{term}/versions/department`, `GET /terms/{term}/versions`, `GET /versions/{id}`, `POST
/versions/{id}/approve`, `DELETE /versions/{id}` (drafts only), `GET /versions/compare?a=&b=`, `POST
/terms/{term}/export` (saves first)), and logs (`GET /log`, `/llm/calls`, `/llm/metrics`).

To record LLM calls: `OpenRouterLLM(on_call=db.llm_log.recorder(term_id))`, always wrapped in `PrivateLLM`.

## Not done yet

- Rules and preferences, professor cards, per-term working data (offering, pools, seats): still only in
  the workspace file.
- Moving `Store` / `workspace.json` onto the database: to be agreed with the teammate who owns the working copy.
- The app does not pass `db.llm_log.recorder` to its LLM client yet (one line in the app's LLM factory).
- No reader for `draft_timetable` files; no level column on `section`; users and roles exist but nothing
  checks them (no login).
- The department schedule reader is built on invented sheets in the two known layouts; the official files
  may need new header names in `HEADERS`.

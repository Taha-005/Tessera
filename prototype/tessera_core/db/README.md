# Tessera database

SQLite + SQLAlchemy 2.x + Alembic (batch mode). It keeps everything that spans terms or must be kept:
reference data, uploaded documents, history of past terms, planning inputs, saved schedules and logs, and
the live working copy of each term (the `workspace` table, through `db/store.py` `DbStore`). The app no
longer reads or writes `workspace.json`.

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
| `TESSERA_MODE` | `local` | `local` or `cloud`. `cloud` shows a "fake data only" banner and makes a file import send `confirm_no_real_data=true`; any other value stops the app |

Moving an existing `workspace.json` into the database (once; the file is only read):

```
python scripts/import_workspace.py --term 202720 path/to/workspace.json [--replace]
```

It reports every instructor that matches no person (their cards stay under the name).

New schema change: edit `db/models.py`, then
`alembic -c db/alembic.ini revision --autogenerate -m "..."`, review the file (add triggers by hand),
and `alembic -c db/alembic.ini check` must say "No new upgrade operations detected".

## Tables (one line each)

| Table | What it holds |
| --- | --- |
| `term` | a term by Banner code (`202710` = Fall 2026-27): name, season, academic year, status, approved version |
| `workspace` | one term's working copy (the app's entry as JSON) with its version number, who and when |
| `app_setting` | one row: the current term |
| `rank` | academic ranks (seeded with 6; editable) and how many courses each must teach (`courses_required`) |
| `person` | faculty: last, first, unique display name, rank, full/part time, active (never deleted) |
| `course` | every course code, lecture or lab (lab exactly when the code ends in L) |
| `lecture_course` / `lab_course` | prefix, number, title, credits, department; 435 and 435L are never linked |
| `cross_list` | two codes that are one class in a term (one pair, smaller code first) |
| `user` | app users with a role (admin / scheduler / viewer); not used yet |
| `document` | an uploaded .csv/.xlsx: kind, term or catalogue year, original name, sha256, status |
| `section` | a section of a term from the department's schedule: CRN, course, level, caps, major, restriction, note |
| `meeting` | a weekly meeting of a section: lecture / recitation / lab, days, start, end, building, room |
| `teaching` | who taught a section (lecture instructor or lab-course instructor), as written + linked person |
| `catalogue_plan` | a program's study plan per catalogue year: term I-XI, course or elective wording, credits |
| `projection` | projected students per term, cohort E1-E4 and program |
| `dept_core_plan` | the department's core plan: courses per season, cohort and program |
| `other_demand` | other departments' students in our courses; courses offered only to other departments |
| `lab_category` | lab lists of a term (core, restricted per program, elective) |
| `course_format` | a course's usual parts and number of sections (copied when a new term is started) |
| `schedule_version` | a saved timetable (numbered per term): origin, mode, status, inputs, checker result, and for a solve the whole answer (`result`) |
| `schedule_row` | one meeting of a saved version in the department's Excel layout |
| `change_log` | every change with before/after, written in the same transaction; add-only |
| `llm_call` | every LLM call: step, model, time, tokens, cost, ok/error, retries, masked text sent; add-only |
| `llm_call_code` | for calls before 2026-12-04 (names were sent as P01... codes then): which code a call held and the person it stood for; add-only, no new rows |

Approved schedule versions and their rows, `change_log`, `llm_call` and `llm_call_code` are protected by SQLite triggers.

## The working copy of a term

`DbStore` (db/store.py) has the same interface as the old `Store` (`ws`, `lock`, `save()`, `replace()`) and
holds the CURRENT term's entry. Each save writes the entry in one transaction with its change_log row and
bumps its version.

- Version check: every answer carries `X-Workspace-Version` and `X-Workspace-Term`; the page sends back the
  version it last saw (and its tab id, `X-Tessera-Client`). A write based on an older version that someone
  else changed is refused with 409 "someone else changed this term; reload". The page saves typing one
  request at a time (newest wins), so a long solve never blocks it.
- Current term: `GET /api/db/terms` (with `current`, `has_workspace`), `PUT /api/db/terms/current`, the term
  picker in the header. `GET /api/db/settings` gives mode, current term and version.
- Files: `GET /api/db/terms/{term}/export-file`, `POST /api/db/terms/{term}/import-file` (refused over an
  existing entry unless `replace=true`).
- New term: `POST /api/db/terms/{term}/start-from/{source}` copies the offering, the permanent rules and the
  cards, proposes who can teach (3 years of history + the can-teach list, pending), flags courses whose
  structure differs from `course_format`, and checks the term's core plan against the catalogue.
- Rules carry a scope: `permanent` (copied to the next term) or `this_term` (`PUT /api/db/rules/{id}/scope`).
  Rank numbers: `GET /api/db/ranks/table`, `PUT /api/db/ranks/{name}`.
- Cards carry `person_id`; the faculty file wins for rank and full/part time, a newer card value is flagged
  until someone chooses (`POST /api/db/workspace/cards/{name}/keep`).
- Every solve (A, B, the assistant's draft) is saved as a draft `schedule_version`; the entry points to it
  and the API answers the full result. The last 10 automatic drafts are kept (never approved ones).
  `POST /api/db/versions/{id}/use` puts a saved draft back on the Timetable tab.
- AI usage shown in the app is computed from `llm_call`.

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
/versions/{id}/approve`, `POST /versions/{id}/use`, `DELETE /versions/{id}` (drafts not in use only), `GET
/versions/compare?a=&b=`, `POST /terms/{term}/export` (reuses the draft of the result on screen, else saves
first)), course formats (`GET /course-formats`, `PUT /course-formats/{code}`), and logs (`GET /log`,
`/llm/calls`, `/llm/metrics`).

The app builds every LLM client with `db.llm_log.app_llm(app)`: each call recorded in `llm_call` for the current
term, with exactly the text sent (professor names included since 2026-12-04; `llm_call_code` holds the codes of
earlier calls only).

Department schedule files may use a 12-hour clock: hours 1-7 are read as afternoon and listed in the
preview under `converted` ("converted, please check").

## Not done yet

- Login and roles: users and roles exist but nothing checks them. Needed before the app goes online.
- Cloud deployment (the `cloud` mode only adds the banner and the import confirmation).
- Option B, step 2: rules, cards, the offering and results moved out of the JSON entry into their own tables.
- No reader for `draft_timetable` files.
- The department schedule reader is built on invented sheets in the two known layouts; the official files
  may need new header names in `HEADERS`.

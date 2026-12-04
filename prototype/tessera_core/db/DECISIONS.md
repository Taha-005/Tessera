# Database: decisions made without asking

One line each: the choice, then why. Newest stage last.

## Stage 1: setup
- Python 3.13 venv in this container (README asks 3.12): only version available here; nothing used is 3.13-only.
- Baseline (before any change): 181 pass, 7 fail (`test_assistant.py`), 2 skipped, 3 modules fail to import; `pytest -q tests` stops at collection, so the baseline is measured with `--ignore` on the 3 broken modules (or `--continue-on-collection-errors`).
- Pinned SQLAlchemy 2.0.58, Alembic 1.20.1 and python-multipart 0.0.34 (FastAPI needs it for the file upload form): the versions installed and tested here.
- Foreign keys are switched OFF while a migration runs and checked with `PRAGMA foreign_key_check` before commit: SQLite batch mode rebuilds tables, and dropping a referenced table with FKs on would cascade-delete children.
- The API upgrades the database to head on first use (`db.engine.ensure_ready`): the app works without a manual Alembic step; Alembic stays the only way the schema changes.
- Test fixtures live in `tests/db_helpers.py` (imported by each `test_db_*.py`), not in `tests/conftest.py`: existing files stay untouched.
- Each test copies one database upgraded once per session: same schema as Alembic produces, much faster than upgrading per test.
- `files/` is ignored only at this folder's top (`/files/`); `*.db` everywhere.

## Stage 2: reference tables
- `term` checks its Banner code against season and academic year in SQL (CHECK), so a wrong code can never be stored.
- `person.key` added (folded last name + first word of the first name, as `core/registrar.person_key`): finds the same person across files and makes a duplicate person impossible (UNIQUE).
- `person.first` is NOT NULL with default '' (some lists may have only a last name).
- display names are recomputed for everyone (active or not) after each new person, in two steps so a swap never trips the UNIQUE index.
- `course.kind` must agree with the code: lab exactly when the code ends in L (CHECK). Lecture/lab details reference `(code, kind)` so lab details can never hang off a lecture code.
- `credits` stored as whole numbers (nullable); `department` defaults to the code's prefix.
- A bare number means EECE (`310` -> `EECE 310`), as `core/planning.norm_code` does.
- `find_lab` / `find_lecture` return a list (e.g. 503 and 503P are two lectures with one number).
- `cross_list` keeps the smaller code first (CHECK `course_code < also_code`), so both orders are one pair and UNIQUE refuses duplicates.
- No "courses required per term" column on `rank` yet: adding a nullable column later is one small migration.
- A `changes.log()` hook is called by every write function from the start; it writes rows once `change_log` exists (stage 9).

## Stage 3: documents library
- `api/main.py` gets an import line plus the `include_router` line (2 lines): clearer than an inline import.
- The stored path must be exactly `<id>.csv` or `<id>.xlsx` (CHECK), so no stored path can point elsewhere; the uploaded name is data only.
- Content is sniffed too: an `.xlsx` must be a zip workbook, a `.csv` must not contain NUL bytes; empty files are refused.
- What a kind belongs to (CHECK + function): catalogue plans -> a catalogue year; dept schedule, planning workbook, draft timetable, registrar export -> a term; faculty list -> optionally a term.
- Uploading a removed document's exact content again brings the same document back (status `stored`): there is one row per content.
- Removing a document deletes the rows that were read from it (sections, plans, people links...; each stage registers its tables), keeps the document row and the file: otherwise a wrong file could never be replaced.
- Row and file are written in one transaction; if the row fails, the file is deleted again.
- `uploaded_at` is ISO-8601 UTC text.

## Stage 4: faculty list -> people
- The history tables (`section`, `meeting`, `teaching`) are created in the stage 4 migration, because the stage 4 functions (`courses_taught`, `teaching_history`, `who_taught`, linking) need them; stage 5 adds their reader.
- Faculty header row: the first row (within 20) naming Last Name and First Name, any sheet; header names have a few aliases (one dict at the top of `db/readers/faculty_list.py`).
- full/part values accepted: Full Time / full-time / FT / F and Part Time / part-time / PT / P (case and punctuation ignored); anything else is reported for that row.
- Rank must match a stored rank ignoring case and spaces; new ranks are added with `POST /api/db/ranks` first (not created from the file, so a typo cannot become a rank).
- A person listed twice in one file: the second row is reported and not saved.
- A person who reappears in a later list is set active again.
- Name matching for teaching rows: 'Last, First', 'First Last', 'Dr. First Last', the display name, or a lone last name only when one person has it; initials alone ('A. Testperson') are never matched.
- Preview runs in a session that is always rolled back (`db.engine.look`), so it can never write.
- A failed import rolls back, then marks the document `failed` with the reason in a second small transaction.
- `section.number` is text (as written: '1', '01', 'L1' are not guessed into numbers).
- A meeting may have no time (all of days/start/end empty together): project courses and TBA rows still keep their section.

## Stage 5: department schedule files -> history
- Every sheet with a CRN + Course # + Time header is read (one sheet per level is possible); sheets without one are listed in the notes.
- Header row: the first row (within 20) naming CRN, Course # and Time; the days column is `Day` or, when there is none, the unnamed column right before Time.
- `EECE 210R` (capital R) is read as a recitation too, like `EECE 210r`: no course code ending in R is known.
- A recitation / lab-session row attaches to: the section with the same CRN and course, else the same course + Sec., else the section right above it of the same course; if it has its own CRN this is noted (it stays a meeting of the section).
- A second row with the same CRN and course adds a meeting (and any new instructor) to that section; the same CRN with another course is reported and skipped.
- An active-learning row adds its day to the first lecture (or lab-course) meeting of: the course + Sec. it names, else the section right above it. A different time on the AL row is noted; only its day is used.
- Several instructors in one cell (split on `/`, `&`, `;`, `and`, new line) each get a teaching row; commas are not split (they separate last and first name).
- Times must be 24-hour ranges between 07:00 and 23:00 (`8:00-8:50`, `17:00-18:45`); `2:00-3:15` is reported, not read as afternoon. A meeting whose time cannot be read is kept without a time and reported.
- Rows with no course code but other data are reported; empty and heading-only rows are skipped silently.
- Room cell `RGB 101` is split into building `RGB` and room `101`; a single word is the room.
- Bad credits / caps are reported and left empty; the section is still saved. A bad CRN skips the whole row and its recitation/lab/AL rows (reported).
- A CRN already stored for the term from another document is reported and skipped (remove that document first to replace it).
- New courses get title and credits from the row; an existing course only has empty title/credits filled, never overwritten. A cross-listed partner course gets the same title.
- Cross-lists are kept when a document is re-read or removed (a pair is a fact about the term; it has no document column).
- Level column is read for nothing yet (the section table has no level).
- Registrar export: the CSV's `term` column, when present, must equal the document's term (other rows are reported); a CRN with two different seat caps keeps the first and reports the second.

## Stage 6: catalogue plans
- `catalogue_plan.season` must agree with `term_no` (CHECK: term_no % 3), and course code XOR placeholder is a CHECK.
- `course_code` in a plan is text, not a foreign key (plans name non-EECE courses like INDE 301 that the course table may not have); it is still normalised (`inde 301` -> `INDE 301`) and must look like a code.
- Terms in the CSV may be Roman (I-XI) or numbers (1-11); `season` and `catalogue_year` columns are optional but, when given, must agree.
- The same course twice in one program term is reported and the second row skipped (UNIQUE on year+program+term+course).
- E4 has no summer term in a plan (XII does not exist): `expected_courses` returns an empty list, not an error.

## Stage 7: projections and planning inputs
- Reading a planning workbook replaces ALL planning inputs of its term (projection, core plan, other demand, lab lists), whichever document they came from: the latest workbook is the term's plan.
- `other_demand.only_other_dept` (boolean) added for the "Courses ONLY to other Dep" list; those rows have no department, cohort or students (CHECK: ordinary demand rows need a department and a number).
- The projection label may be "Fall Projection" or "Spring Projection"; it is stored for the uploaded term, with a note when the season differs. A projection cell must be one whole number (`100+20` sums only in "Other Dep Proj").
- The "Fall regis so far" table is read only to mark its cells as placed; nothing from it is stored.
- Table columns are contiguous program (and Total) cells right of the label, so side-by-side tables never mix.
- Core plan: a row with exact "Fall" and "Spring" cells; the program columns are the contiguous CCE/CSE/ECE cells starting under each label; the cohort is the nearest E1-E4 cell to the left.
- "Other Dep Proj" columns are cohort, course, department, students in that order unless a header row under the label names them; department is stored in capitals.
- Lab list labels match "Core Lab(s)", "CCE/CSE/ECE Restricted Lab(s)", "Elective Lab(s)"; the lists are the cells under each label until the first empty one.
- Every filled cell not used by a block is reported as `not_placed` (with its A1 address).
- The core-plan check runs per season block in the workbook, against the catalogue for the same academic year and that season.

## Stage 8: saved schedules
- `schedule_row` gets two extra columns, `base_course` and `part` (lecture/recitation/lab): `course` keeps the shown code (EECE 210r, EECE 230 lab), and compare needs to know which section and part a row is without guessing from text (Tessera writes a lecture course's lab part as `EECE 230L`, which would collide with lab course 230L).
- Rows from a solver result are made by `core/export_xlsx.offering_rows` (one row per section and meeting, the department's order), so saved rows match the existing Excel export.
- `inputs` = the offering and rules rebuilt as the app builds them for a solve (`api/routes._inputs`: department defaults that apply, full-timer targets), kept to the result's `rules_used`, plus relaxed preferences, the core plan, the solve mode, passes and goals; if the offering has errors now, the approved rules as stored. The workspace is only read.
- `mode`: `students` -> A, `professors_first` -> B, as `core/export_xlsx.MODE_NAMES` and the Solve tab name them; `students_profs` (one-pass), `weights` and `preferences_first` -> null.
- The version saved (and exported) is the result on screen: the A or B draft picked with the switch, else the timetable in use, the same one the app's own Excel export uses; `time_limit` comes from the comparison when the result is one of its drafts.
- `solver_commit` = `TESSERA_COMMIT` if set, else `git rev-parse HEAD`, else null.
- Triggers also refuse inserting a version directly as approved, adding rows to an approved version, moving rows into one, and pointing `term.approved_version_id` at a draft or another term's version.
- Approving sets the term's status to `approved` only when it was `planning` (a `history` term stays history).
- Department version rows: lecture/lab-course meetings carry the instructor (FK only when exactly one linked teacher); recitation and lab-session rows carry none; room = building + room.
- compare: cohorts come from the term's department core plan for the version's season, else from the version's solved inputs. A cohort's "clashing section pairs" counts pairs of sections of two different courses that overlap; "clash-free combination" searches one section per course with no overlap (courses with no timed rows are listed as not scheduled). Instructor load = lecture rows + lab-course rows per name. Rows are matched by course, section, part and order to find moves and teacher changes.
- Export: the Fall 202710 column order (`core/export_xlsx.LAYOUTS["fall"]`) for every term; times written like the registrar (` 8:00-8:50 `), days with commas; file name `<term name> v<number>.xlsx`. The export is returned, not stored as a document.
- `POST /api/db/terms/{term}/export` without `version_id` saves the workspace's result as a draft first; with one, it must belong to that term.

## Stage 9: logs
- `change_log.term_id` is nullable (ranks, people and faculty lists belong to no term).
- An import writes exactly ONE summary row (`what` = the document kind, `action` = import, `after` = the counts); the per-record rows of the functions it calls are skipped while it runs (`changes.summary_only`). Every change outside an import gets its own row with before/after.
- A failed import still leaves one row: the document's status set to `failed`, written after the rollback in its own transaction (it records the failure, not the change).
- `llm_call` is add-only as well (same triggers as `change_log`): it is a log too.
- `seconds` of an LLM call = wall time from the first attempt to the end, retries and backoff included (what the person waited); `retries` = attempts after the first.
- An answer that is not JSON is recorded as a failed call (tokens and cost kept) and still raises as before.
- `sent_text` = every message of the call, `[role]` then content, as handed to `OpenRouterLLM` (behind `PrivateLLM` that is already masked). Without `PrivateLLM` it would hold what was sent unmasked, so the app must keep wrapping the client.
- The callback is wrapped so a failing recorder never changes the LLM call's outcome; with `on_call=None` (the default) behaviour is unchanged.
- The app is not wired to the recorder yet (that touches `api/` files owned by the teammate); `db.llm_log.recorder(term_id)` is ready for `OpenRouterLLM(on_call=...)`.

## After rebasing onto main (with PR #16)
- `api/main.py` keeps both the assistant router and the db router.
- Stage 8 re-checked against the new `core/solve.py` result (`solve_mode`, `passes`, `goals`, `_start`, `e_classroom`/`fixed` on rows) and `core/export_xlsx.py`: mode names and the A/B switch updated; the version list read the checker's result as `ok`, but the checker returns `passed` (fixed: `check_passed`).
- PR opened and branch pushed on the user's explicit request after the rebase.

## Finish
- First pass: nothing pushed, no PR (the hard rules said not to); both were done later when asked explicitly.
- Commit author for this branch: "Claude <noreply@anthropic.com>" (local git config only), so no personal address goes into the history.
- One example name in a docstring (`'Rizzo A.'`, already used in `agent/names.py`) was replaced by an invented one in new code.

## Part D: CI for the prototype (PR 3)
- CI uses Node 22, not 20: `npm test` runs `.ts` test files directly (Node 22.18+) and Vite 8 needs Node 20.19+ / 22.12+, so Node 20 fails the test step.
- The Alembic step is a TODO comment on `main` (no `db/` there yet) and switched on in the data-foundation branch.
- `TESSERA_DB` / `TESSERA_FILES` in CI point outside the checkout, so no `.db` file can appear in the tree.
- Decision records under `docs/` that name files of the removed `backend/` scaffold are kept as history; the root README says so.

## Data foundation B1: the workspace in the database
- `workspace.version` counts saves (1 on the first); the old `"version": 1` inside the workspace dict (a format number nobody reads) stays in the stored JSON untouched, and the API's `version` field now carries the entry's save count.
- The store keeps one in-memory copy of the current term's entry (one process, as the app runs today); a save from another process is still caught by `UPDATE ... WHERE version = read` and refused, and the copy reloads.
- Stale check: a write is refused (409) only if ANOTHER tab saved after the version it sent. Tabs name themselves with `X-Tessera-Client` (random per page load); saves made outside a request (background card reading) never count. Without this, a page's own background job or its own overlapping saves would give it a 409.
- A page also sends `X-Workspace-Term`: a write from a page that still shows another term (switched in another window) is refused with 409, never written into the new current term.
- `/api/db/...` writes are not version-checked by the middleware (they do not edit the workspace); import-file refuses to overwrite an entry without `replace=true` instead.
- Every workspace save writes one change_log row (`what` = workspace, before/after = versions, `changed` = top-level keys that changed), not the whole entry: an autosave every pause in typing would otherwise copy the entry each time.
- First start on an empty database: the current term is the term of today's date (Aug-Dec fall, Jan-May spring, Jun-Jul summer), created if missing, so the app opens on something; the picker changes it.
- The term cannot be switched (or replaced by an import) while a solve or a card reading runs (422): those jobs write into the store they started on.
- `create_app(workspace_path)` keeps its parameter so callers (tests) need no change, but ignores it: the app never reads or writes workspace.json. `Store` stays in `api/workspace.py` for `tests/test_slots.py`.
- Every test runs on its own database copy (autouse fixture in `tests/conftest.py`), so no test can touch the real `TESSERA_DB`; all existing API tests now run against the database store unchanged.
- `TESSERA_MODE` other than `local` / `cloud` stops the app from starting (a typo must not silently mean local).
- Export-file returns the entry as the app holds it (solver results in full), so a backup restores on any database.
- The import script creates the term if missing, refuses a term that has an entry unless `--replace`, reads the source with `read_text` only, and matches instructors by the entry's `people` map (last, first) first, then by `match_person`.
- Frontend: only the boxes that save while typing (notes, card notes, the offering) go through the one-save-in-flight queue with latest-pending-only per box; clicks (Solve, Read notes, imports) run as before, so a 30-300 s solve never holds back typing. They cannot conflict with each other because the backend never counts a tab's own saves.
- The page takes the version from every successful answer and only moves it forward (an old answer arriving late cannot move it back); it never takes it from a 409 (that would let the next save overwrite the other change).
- The time-limit picker now sends the current `solve_mode` too: the regenerated types showed it is required, and without it a time-limit change silently reset the solve mode.

## Data foundation B2: rule scope and the required load
- Scopes are stored as `permanent` / `this_term`; the assistant's older value `term` is accepted on input and stored as `this_term` (API models accept all three so old entries still load).
- Defaults by origin, then type: department defaults and card fields -> permanent; cohort rules (`origin` plan, types `no_clash_group` / `cohort_overlap`) -> this_term; rules read from notes or answers (`agent`, `answer`, `card_other`) -> this_term; course structure (types `course_days`, `clash_exception`) made by hand -> permanent; everything else (one-off rules by hand, assistant rules, imported take-together groups) -> this_term.
- Course structure that is not a rule (shared lecture, sections taught together, parts and formats) lives in the offering and is copied by B3 through `course_format`, not by rule scope.
- A rule gets its scope when the entry is loaded or saved (`db.rules.ensure_scopes`), so every place that creates a rule (Mohamad's routes, cards, assistant, planning) gets one without being changed; an explicit scope is never overwritten.
- Scope is edited with `PUT /api/db/rules/{id}/scope` (a click on the badge on the Rules tab); it is version-checked like every workspace write.
- `rank.courses_required` is a whole number 0-20 or empty (CHECK); `GET /api/db/ranks` keeps its list-of-names shape and the numbers are at `GET /api/db/ranks/table`.
- Units: one course required = one taught meeting in the solver's count. A lecture section the person teaches counts 1 (a shared lecture once, as the solver counts it); a lab COURSE section (e.g. EECE 901L) the person teaches counts 1; a lab, recitation or tutorial PART of a lecture course is TA-run and counts 0, so it is never part of the required number. `db.rules.required_meetings` is that one function.
- Target order for "full-timers first": the card's own target load (the department's number for that person), else the rank's required load, else last year's load as an estimate (flagged as before). The card's `max_load` is untouched: a cap, never filled from the rank.
- The person's rank comes from the `person` table (the faculty file wins); for an instructor with no person row, the entry's own faculty list.
- The rank lookup is cached 5 seconds (the view asks for targets on every answer) and cleared when a rank's number changes; any database error means "no rank numbers", so solving never depends on it.
- One existing test (`tests/test_assistant.py`) expected the assistant's rule scope `"term"`; B2 renames it, so that one assertion now expects `"this_term"`.

## Data foundation B3: starting a new term from the previous one
- `start-from` is refused when the term already has a workspace unless `replace=true` (same rule as import-file), and a term cannot start from itself; the source entry is only read.
- The report lives in the new entry as `start_report` (from term, changed structure, proposed teachers, notes, core-plan check, rules copied / not copied), returned in the workspace response as a new optional field; nothing else in the response changes.
- `course_format.format` = `{"components": [the parts: kind, name, slot kinds, teacher, groups], "sections": n}`. A course with no record gets one from the source term the first time a term is started from it; `PUT /api/db/course-formats/{code}` makes the current term's course the usual one (or sets a given format).
- When a record exists, the new term takes its parts from the record; "changed structure" lists a course whose parts or number of sections differ between the source term and the record (the record's parts are used; the section count is left to the planning step, as today).
- Sections keep their ids; who teaches (instructor, named part teachers) and the can-teach lists are cleared: the proposals decide them.
- Who can teach = everyone the history tables show lecturing the course (or teaching the lab course) in terms of the last 3 calendar years before the new term, plus the source term's can-teach list; each with its reason, all `pending`. Approving adds the name to the course's can-teach list (and to the professors); rejecting removes it.
- Card-field rules are not copied as rules: the card's fields are copied with `from` = "notes", and the card's own rule sync makes them `pending` (the existing approve chips on the card re-approve them). Other permanent rules keep their status.
- Copied: settings, time slots, professors, people and faculty lists, approved column mappings, id counters (rule ids are never reused), defaults already added, cards (notes box, dated history, answers, fields, rank, employment, target load). Not copied: notes, questions, the result and drafts, the assistant chat and log, the conflict-fix history, relaxed preferences.
- Planning: the term's own department core plan (planning workbook in the database) wins; without one the source term's core plan is copied and the report says so. Projections are only taken from the term's own upload, never copied (last year's numbers would give wrong section counts silently). Other-department demand and "outside" come with the source plan.
- Seats: the inputs (`seats`, `max_seats`, `e_classrooms`, `take_rate`) are copied; this term's decisions (`plan_override`, `borderline`) are not.
- Seat edit history: every save compares the seat inputs and overrides of courses that existed before and after the save, and adds one history line per changed value with who (the tab id, or "server"), when, before and after. A whole new offering (an import) is not logged as seat edits. The lines go into the entry's `history`, which the Seats table's "Edits" column already reads.
- UI: an empty term shows "Start from another term" on the Courses tab (last year's same term preselected); the report (⚑ changed structure, teachers to approve) sits at the top of the Courses tab; the core plan vs catalogue differences sit at the top of the Planning tab.

## Data foundation B4: professor cards
- `person_id` is set on a card the first time it is saved (and on import / start-from); a card that matched nobody (`null`) is tried again each time the term is loaded, so a person added later by a faculty import is found. The display-name key stays.
- "Newer than the last faculty import" = the card's value was set at or after the person's latest create/update in `change_log` (faculty import or edit), at second precision ("at or after", because both can land in the same second); a card value's time is when a save first saw it, else the latest dated note in its history.
- The faculty file wins while a choice is open: the card shows the faculty value, and the card's newer value waits in `faculty_check` with both dates. An older card value is replaced without a flag; every replacement writes a change_log row (`what` = card).
- Keeping the card's value updates the person (rank must be a known rank, else 422 and nothing changes); keeping the faculty value only closes the flag. The choice and the person update are saved in ONE transaction with the workspace (`DbStore.save(during=...)`), with who (tab) and when on the card (`faculty_decisions`) and in change_log.
- Stale fields: `resolve_stale` (api/cards.py) also appends `{field, decision: keep|remove, who, at}` to the card's `stale_decisions` (3 added lines in Mohamad's file).

## Data foundation B5: solve results saved as drafts
- Every solved result that reaches the workspace (`result`, the assistant's `draft_result`, `compare.a`, `compare.b`) is saved as a Tessera draft `schedule_version` when the entry is saved, in the same transaction; the entry stores `{"$version": id}` in that place and the loader puts the full result back, so every API answer keeps its fields and shape.
- The whole solver answer is kept in a new nullable column `schedule_version.result` (migration 0012, a plain ADD COLUMN so the approval triggers are not rebuilt); the rows, inputs, seed, time limit and checker are saved as stage 8 already did.
- A result is recognised by a hash of its JSON: the same answer moved from one place to another (Use A, Use the assistant's draft) or saved again points to the same version; no duplicates.
- Only solved results with a timetable are saved; a failed solve (no solution, invalid input) stays in the entry as it is. A result the offering can no longer turn into rows is kept in the entry too (savepoint), rather than failing the save.
- Pruning: after a new automatic draft, only the newest 10 automatic drafts of the term are kept. Never deleted: approved versions, department versions, drafts a person saved by hand (Save version / export without a matching draft), and any draft the entry points to. Each deletion is logged (stage 8 `delete_draft`).
- A pointer to a version that is gone or belongs to another term reads as "nothing" (null); deleting a draft the workspace still shows is refused (422).
- `POST /api/db/versions/{id}/use` makes a saved draft (or approved version) of the current term the timetable in use; if it is A or B of the current compare, `compare.used` follows. A version saved without its answer (by hand, department) cannot be used (422).
- `GET /api/db/terms/{id}/versions` adds `in_use`, `slots` (where the entry points to it) and `has_result` to each row; the old fields are unchanged.
- Export without a version id reuses the draft already saved for the result on screen; `POST .../versions` (Save version, with a note) still always makes a new version, as before.
- UI: "Saved drafts" (collapsed) on the Timetable tab: Use, Approve (with a confirm: approval locks it).

## Data foundation B6: the assistant and AI call records
- The assistant chat and the applied-changes log stay in the term's workspace entry (they are the term's working history, shown in the app); nothing about them moves to tables.
- Every place the app builds its LLM client (notes reading, card reading, the explanation, column mapping on upload, the assistant through `routes._llm`) now calls one function, `db.llm_log.private_llm(app, names)`: it always returns the client behind `PrivateLLM` and attaches `db.llm_log.recorder(current term)` as `on_call`. That is a one-line change at each of the five sites in Mohamad's files (plus the import).
- The recorder is attached only when the client takes one (`on_call`, as `OpenRouterLLM` does); a test double without it is still wrapped by `PrivateLLM` and simply not recorded.
- New table `llm_call_code` (`call_id`, `code`, `person_id`; migration 0013), add-only through triggers like `llm_call`: one row per professor code that appears in the call's masked text, with the person it stood for (found through the term's people map, else the name as written; `null` when no person matches). A code the call did not contain is not listed.
- The code-to-person mapping is written in the same small transaction as the call's own row, after the call; it is never part of what is sent. The text sent holds only codes (checked by `PrivateLLM`, which refuses to send a leak, and by the test).
- Each call is recorded in its own transaction (a log, written even when the call fails), not inside the workspace save; no `change_log` row for it, as for `llm_call` itself (stage 9: logs are not logged).
- The stage 9 line "the app is not wired to the recorder yet" is superseded by this section.

## Data foundation B7: department file times and levels, AI usage from the call records
- Department files: an hour from 1 to 7 is read as afternoon (+12 h), for the start and the end separately (12:30-1:45 -> 12:30-13:45); 8 to 12 and 13 to 23 are read as they are. The rule assumes no class starts before 8:00, as in every file seen so far.
- A converted time that still makes no sense (7:30-8:45 -> 19:30-08:45) is reported as a problem and the meeting is kept without a time, as for any bad time; it is never guessed.
- Every converted time is listed in the preview (and in the save report) under `converted`: sheet, row, the cell as written, the time read, "converted, please check". The app has no screen for the department-file preview yet, so it is in the API answer only.
- `db.readers.dept_schedule.parse_time` stays strict 24-hour (stage 8 uses it to read the solver's own times); department files go through the new `read_time`.
- `section.level` (migration 0014) is the Level column as written ("Sophomore", "First", ...), not mapped to a code; `null` when the file has no Level column. It fills `schedule_row.level` of department versions and so the Level column of the export; Tessera versions keep the level the export code works out, as before.
- `usage`, `llm_log` and `llm_sent` are no longer stored in new entries. An entry stored before keeps those keys exactly as they were stored (the old totals are history), even when it is saved again; the in-memory counters the app still updates are never written.
- The usage the app shows (`Workspace.usage`, same fields and shape) is computed from `llm_call` for the term: calls and seconds of the calls that answered, tokens and cost of all calls (a failed call costs nothing but may have used tokens), plus an old entry's stored totals. Any database error shows the in-memory counters instead (the view never fails on that line).
- `llm_log` and `llm_sent` were never part of the API response; their content is in `llm_call` (step, model, seconds, tokens, cost, masked text) from B6 on.

## Finishing Part B (PR 2)
- CI also runs on pull requests whose base is a `feat/**` branch, so PR 2 (base `feat/database` while PR 1 is open) gets the same `backend` and `frontend` checks; pushes still only run on `main`.

## Professor names are sent to the AI as written (2026-12-04)
- Team decision in code review: professor names are no longer replaced by codes (P01...) before AI calls.
  `PrivateLLM` and the masking in `agent/names.py` are removed; `agent/names.py` keeps only name matching
  (`NameMatcher`, used to split a pasted text by professor).
- `db.llm_log.private_llm(app, names)` is replaced by `app_llm(app)`: the same recorder for the current term,
  no wrapper. `llm_call.sent_text` is exactly what was sent, names included.
- `llm_call_code` stays (migration 0013, add-only) with the codes of calls made before; new calls add no rows.
  `add_codes` / `codes` stay so those rows can still be read.
- Notes and card reading no longer stop to ask about unclear names before calling the AI; the AI sees the names
  and asks through its own questions when a note is unclear. Column mapping on upload sends headers as written.
- The B6 bullets above about `PrivateLLM` and codes describe the setup before this decision.


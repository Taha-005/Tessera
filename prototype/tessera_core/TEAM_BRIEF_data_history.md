# Team brief: data and history (layers 1 + 3)

Written for a teammate (and their Claude) who wasn't in the earlier sessions. Read this, then
`README.md`, `PROGRESS.md` and the specs (`SPEC.md`, `SPEC_v2.md`, `SPEC_v3.md`) in this folder.

## 1. The project in one paragraph

**Tessera** schedules the EECE department's courses at AUB (course: EECE 503P Agentic Systems).
The department enters what to offer and its rules; an **LLM agent** turns messy input (notes, emails,
files) into structured rules; **OR-Tools CP-SAT** builds a clash-free timetable and chooses who teaches
each section; an **independent checker** re-verifies it; the **department approves** everything.
Key principle: *the LLM never places a section and never changes anything without human approval.*

## 2. What already works (all in this folder, `prototype/tessera_core/` in the repo)

- **Core (`core/`)**: term model with multi-meeting sections, shared lectures, TA parts, cross-listing;
  solver (`solve.py`, `translate.py`) with instructor pools, loads, counts, preferences, "take together"
  cohort groups; minimal conflict sets; independent checker (`checker.py`); registrar CSV importer
  (`registrar.py`); any-format table reader (`table_reader.py`); projections → sections needed (`planning.py`).
- **Agent (`agent/`)**: OpenRouter client (`llm.py`), notes → rules (`extract.py`), professor cards
  read in batches (`cards_read.py`), failure explanations with proven fixes (`explain.py`), name hiding
  (`names.py`: real professor names become P01, P02… before every LLM call).
- **API (`api/`, FastAPI)** and **UI (`frontend/`, React + TypeScript + Tailwind)**: tabs Planning,
  Courses, Professors, Rules, Timetable.
- **Tests (`tests/`)**: 155 pass, using a fake LLM (no key needed).
- **Real results**: real Fall and Spring 2026-27 terms solve in about 3–7 s with the checker passing.

## 3. How data is stored TODAY (what you'll replace)

Everything for one term is a single JSON document saved by `api/workspace.py` (`Store`):
`workspace.json` (Fall) or `workspace_spring.json` (Spring). It holds the offering (courses, parts,
sections, pools), professors and cards, rules (with status and source), planning data (projections,
core plan, seats), the last result and LLM usage. Read `api/workspace.py` and `api/models.py` first:
they show every field the app uses. There's no history and no multi-term support.

## 4. Rules everyone follows

- **Real department data never goes to GitHub** (the repo is public): `data/real/`, `workspace*.json`,
  `.env` and any database file must stay gitignored. Before every push, scan the staged files for real
  professor names, CRNs and API keys.
- **Never print or commit the `.env` key.**
- **The agent only proposes**; every change it suggests is shown and approved by a person.
- **Every rule goes through `core/input_check.py`**, whoever creates it.
- **Keep all tests green**, add tests for new work, make a **local commit after each finished step**.
- **Ask instead of assuming** when a decision isn't covered here.

## 5. Department context (from the meeting, Dec 1)

- Focus on **core courses** first; electives and concentrations later.
- Each term the department gives **projections** (students per cohort: E1–E4 × CSE/CCE/ECE, plus INDE/MECH
  demand for 210 and 231) and a **core plan** (which courses each cohort takes that term).
- **Course settings**: format (lecture/lab/recitation, lengths) and max seats per section.
- **Sections needed** = students ÷ seats. The **cohort rule**: every cohort must be able to take all its
  courses together. These are already built (Planning tab).
- Wanted next: a **database with history** (past semesters: courses, who taught what, enrollment), so the
  system can **link professors to courses** and **learn constraints** from the past, saved for future terms.

## 6. Your tasks (in order)

### Layer 1: data foundation
1. **Design the database tables** (one page) and agree them with Mohamad before coding. Suggested:
   - `term` (id, name e.g. "Spring 2026-27", season, year, status: history / planning / approved)
   - `course` (code, title, credits, cross-listed codes) and `course_settings` per term (parts, lengths,
     allowed time patterns, seats per part)
   - `section`, `meeting` (per term; days, start, end; for history: real times; for planning: solver output)
   - `professor` (name, rank, full/part-time) and `teaching` (term, section, professor, part) for history
   - `enrollment` (term, section, seat cap, enrolled = cap − seats left from the export)
   - `projection` (term, cohort, program, students), `other_demand`, `core_plan` (term, cohort, course)
   - `pool` / who-can-teach (term, course, professor, exact/max count)
   - `professor_card` (term, professor, notes, fields, field status)
   - `constraint` (id, type, params, hard/soft, weight, **source**: history / card / notes / chat,
     **status**: proposed / approved / rejected, **scope**: this term / permanent, **change**: new /
     changed / relaxed, term, created/approved by + when)
   - `schedule` (term, version, status, result JSON) and `change_log` (who, what, before, after, when)
2. **SQLite + SQLAlchemy + Alembic** (the team repo already has an SQLite + Alembic baseline under
   `backend/`; reuse the same approach). Database file gitignored.
3. **History import**: load past terms from registrar exports (format: see `core/registrar.py` and the
   CSVs Mohamad will send you privately: `eece_fall_2026-27.csv`, `eece_spring_2026-27.csv`, plus older
   ones if found). Store courses, sections, real meeting times, who taught (primary instructor = main part;
   labs/recitations are TA unless stated), enrollment.
4. **Move the app onto the database**: replace `Store`/workspace files, keep the API responses the same
   shape so the UI keeps working; add a **term switcher** (pick or create a term; a new term can start
   from the same term last year).
5. **API actions** for every edit (projections, core plan, seats, pools, cards, constraints, approve /
   reject, tags). Mohamad's screens and the future chat agent will call these, so agree names and inputs
   with him.

### Layer 3: learning from history (agent)
6. **Professors linked to courses from history**: for a new term, propose each professor's courses
   (who taught it in past same-season terms), with counts as hints; staff approve. No real names to the LLM
   (use `agent/names.py`).
7. **Constraints learned from history**: analyse past terms and **propose** rules, e.g. "X always teaches
   TR", "X never before 10:00", "321L only at 11:00 or 14:00", "440 and 640 always meet together". Prefer
   code (counting patterns) for detection and use the LLM only to phrase/explain if useful. Each proposal
   shows its evidence ("TR in 6 of 6 past terms"); approved ones are saved as **permanent** and reused.

## 7. Contract with Mohamad (agree before coding)

- The **table list** (section 6, task 1).
- The **API actions** (names, inputs, outputs).
- Mohamad owns: solver logic (soft cohort rule, take rates), new rule types, screens (constraints per term,
  cohort view, history view, chat panels), README run steps. Layer 4 (catalogue PDF reading, chat agent)
  goes to whoever finishes first.

## 8. Open questions (department)

- Do projections mean "students in that year" or "students who will take these courses"?
- Is EECE 502's 200-seat cap real?
- INDE 301/410/412: does INDE set their times? What are their seat caps?

## 9. Running it

Backend: `python -m uvicorn api.main:create_app --factory --port 8010` (from this folder, venv active).
Frontend: `cd frontend && npm install && npm run dev` with `TESSERA_BACKEND=http://127.0.0.1:8010`.
Tests: `python -m pytest -q tests`. LLM calls need `OPENROUTER_API_KEY` in `.env` (ask Mohamad privately).

# Tessera core: structured constraints in, timetable out

> **Where the app is:** in the repository, the app lives in `prototype/tessera_core/` (this folder). The
> `frontend/` folder at the repository root is an old scaffold and is not used.

## Run

Needs **Python 3.12** and **Node.js 20+** (check with `python --version` / `python3 --version` and `node -v`).
All commands run from this folder (`prototype/tessera_core/`).

### 1. Install once

Windows (PowerShell):
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
cd frontend; npm install; cd ..
```
Mac (Terminal):
```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cd frontend && npm install && cd ..
```

### 2. The LLM key (optional)

Create a file named `.env` in this folder (next to `README.md`). It is in `.gitignore`: never commit or share it.
```
OPENROUTER_API_KEY=sk-or-...
OPENROUTER_MODEL=anthropic/claude-sonnet-4.5
```
Without it the app still works; rules are then added by hand (no notes reading, no card reading).

### 3. Start the backend (port 8000)

Windows:
```
.venv\Scripts\python -m uvicorn api.main:create_app --factory --port 8000
```
Mac:
```
.venv/bin/python -m uvicorn api.main:create_app --factory --port 8000
```
The workspace (everything you see in the app) is saved to `workspace.json` here. To work on another term,
point the backend at another file before starting it, e.g. the Spring core plan:

- Windows: `$env:TESSERA_WORKSPACE="workspace_spring.json"` then the command above
- Mac: `TESSERA_WORKSPACE=workspace_spring.json .venv/bin/python -m uvicorn api.main:create_app --factory --port 8000`

`workspace*.json` files are never committed (they hold real data). `workspace_spring.json` is made by
`scripts/spring_core.py`, which needs the real exports in `data/real/` (local only, never committed).
If port 8000 is busy, use e.g. `--port 8010` and give the frontend the same address (step 4).

### 4. Start the frontend

For development (second terminal, reloads on every change), then open http://localhost:5173:
```
cd frontend
npm run dev
```
If the backend is not on port 8000: Windows `$env:TESSERA_BACKEND="http://127.0.0.1:8010"; npm run dev`,
Mac `TESSERA_BACKEND=http://127.0.0.1:8010 npm run dev`.

As one program instead (no second terminal): build once, then start only the backend and open
http://localhost:8000.
```
cd frontend
npm run build
```

### 5. Tests

Windows `.venv\Scripts\python -m pytest -q tests` · Mac `.venv/bin/python -m pytest -q tests`

The LLM is faked in the tests (no key, no cost). After changing `api/models.py` or adding an endpoint,
refresh the frontend types with the backend running: `cd frontend` then `npm run generate:api`.

## Using the app

**Starting a real term:** press **Import faculty list** (the `.xlsx`), then **Import registrar export** with
last year's export for the *same* term (Fall from Fall). Each course becomes one row: parts (e.g. "Lecture
MWF/TR (shared) + Lab 2h45"), number of sections and **Taught by** (`Rizzo` or `Nassar 4 · Farah 3`; the
row turns orange if the numbers don't add up or would split a shared lecture). **Edit** opens the course's
parts, shared groups ("1+8, 2+9") and, under Advanced, section by section. The **Import report** lists
skipped courses, shared lectures, cross-listings and odd time patterns to check. Real times are never used
for solving. Professor names are sent to the LLM as written (until 2026-12-04 they were replaced by P01… codes).

Scale test on the real data (local only): `.venv\Scripts\python scripts\real_term.py fall --groups data\real\no_clash_groups.csv`

| Folder | Job |
| --- | --- |
| `api/` | FastAPI: workspace file, endpoints for offering, imports, notes, rules, solve, explain, fix, export |
| `core/registrar.py` | Registrar export -> term (parts, shared lectures, cross-listing, slot grid) + import report |
| `agent/names.py` | Finds which professor a text is about (e.g. to split a pasted text by professor) |
| `frontend/` | React + TypeScript + Tailwind UI (`src/components/`: Offering, Rules, Solve, Timetable) |

Safety rules the app keeps: the LLM only proposes; nothing is solved until you approve it; every rule
(agent or form) passes `core/input_check.py`; fixes are only options the solver proved; the key is never shown.

The deterministic part of Tessera. No LLM in here.

```
term.json + constraints.json  ->  input check  ->  translate  ->  CP-SAT  ->  checker  ->  result.json
```

## Command-line core (no web app)

```
pip install ortools pytest
python3 examples/make_e2_example.py                     # writes the example inputs
python3 run.py examples/e2_term.json examples/e2_constraints.json          # -> NO_SOLUTION, blames C2-k
python3 run.py examples/e2_term_fixed.json examples/e2_constraints.json    # -> timetable, checker PASS
python3 -m pytest -q tests                              # all tests (agent and API tests use a fake LLM: no key, no cost)
```

## The agent (LLM) part

Put your key in `.env` in this folder (never commit or share it):
```
OPENROUTER_API_KEY=sk-or-...
OPENROUTER_MODEL=anthropic/claude-sonnet-4.5
```
Then:
```
python agent_run.py examples/e2_term.json examples/e2_notes.txt
python agent_run.py examples/e2_term_fixed.json examples/e2_notes_with_prefs.txt
```
1. The agent reads the notes and proposes constraints. They are shown in plain English written by code
   (not by the LLM), with the note each came from, plus questions for vague notes.
2. Every proposal goes through the input checker. Wrong ones get one repair round, then are rejected.
3. You approve. The solver runs (preferences first).
4. If it is impossible, code computes the facts (e.g. "k has 5 labs, only 4 open slots") and the LLM explains
   them and recommends one fix, chosen only from fixes the solver proved. You approve, it solves again.

`agent_log.json` records every LLM call: tokens, cost, seconds. `--yes` approves automatically (demo only).

| File | Job |
| --- | --- |
| `agent/llm.py` | OpenRouter client: retries, timeout, token and cost tracking |
| `agent/extract.py` | notes -> constraints, with the repair round and safety rules |
| `agent/describe.py` | constraint -> plain English (deterministic) |
| `agent/explain.py` | facts + LLM explanation + guarded fix recommendation |
| `agent_run.py` | the whole loop with approvals |

## Two ways to handle preferences (soft constraints)

**`--mode preferences_first` (default).** Every preference is first treated as a hard rule.
- All fit -> timetable with every preference met.
- Some can't fit -> `PREFERENCES_CLASH`: lists each group of preferences that clash and the options
  to relax. Nothing is relaxed automatically. Pick one and rerun:

```
python3 run.py examples/e2_term_fixed.json examples/e2_constraints_with_prefs.json              # -> P1 and P2 clash
python3 run.py examples/e2_term_fixed.json examples/e2_constraints_with_prefs.json --relax P1,P2  # -> timetable
```

A relaxed preference is still tried as much as possible; the report says how many sections break it.

**`--mode weights`.** One run, automatic compromise: each broken preference costs its weight.

```
python3 run.py examples/e2_term_fixed.json examples/e2_constraints_with_prefs.json --mode weights
```

If the real hard rules clash (not the preferences), both modes return `NO_SOLUTION` with the culprits.

## Files

| File | Job |
| --- | --- |
| `core/term.py` | Loads what the department offers: courses, sections, instructors, slot grid. No times. |
| `core/input_check.py` | Rejects bad input (unknown course, bad time, unknown type, missing weight...) before solving. This is where LLM mistakes stop. |
| `core/translate.py` | One function per constraint type: JSON -> CP-SAT rules. Deterministic. |
| `core/solve.py` | Builds the model, runs CP-SAT, finds the smallest conflicting set when impossible, returns the result. |
| `core/checker.py` | Re-checks the timetable independently (no shared code with translate.py). |
| `run.py` | Command line + week-grid printout. |

## Constraint types supported

| Type | Params | Hard/soft |
| --- | --- | --- |
| `instructor_days` | `instructor_id`, `allowed_patterns` (e.g. `["TR"]`) | both |
| `instructor_time_window` | `instructor_id`, `earliest`/`latest` (HH:MM), optional `days` | both |
| `component_time_window` | `component`, optional `course_id`, `earliest`/`latest` | both |
| `course_days` | `course_id`, `allowed_patterns` | both |
| `no_clash_group` | `cohort_id`, `course_ids`, `mode`: `every_section` (default) or `at_least_one` | hard |
| `clash_exception` | `a`, `b` (course or section ids), `reason` | hard |
| `teach_count` | `instructor_id`, `course_id`, `exact` or `max` (sections) | hard |
| `max_load` | `instructor_id`, `max` (taught meetings; a shared lecture once, TA parts 0) | hard |
| `instructor_blocked` | `instructor_id`, `days`, `start`, `end` | both |
| `fixed_section` | `section_id`, `instructor_id` | hard |
| `cohort_overlap` | `cohorts` [{`id`, `students`, `course_ids`}], optional `apart`; made from the core plan | soft (own level) |
| `unsupported` | anything; reported, never solved | - |

Built-in rule, always on: no instructor teaches two things at once.

Every constraint: `{"id", "type", "hard", "weight" (soft only), "params", "source"}`.

## Result statuses

`INVALID_INPUT` (with errors), `SOLVED`, `SOLVED_TIME_LIMIT` (valid, maybe not best),
`NO_SOLUTION` (with `conflict`: the smallest set of constraint ids that clash), `PREFERENCES_CLASH` (preferences_first mode only), `UNKNOWN` (time ran out).

## Not in yet

Rooms (capacity, labs, parallel rooms), lecture-lab coupling inside one section, major restrictions,
external blocks, stay-close-to-previous-schedule.

# Tessera UI: first release spec (agreed 2026-11-29)

Build the UI for the Tessera EECE scheduling system on top of the existing, working core in this folder.
Do NOT change what the core does or add new scheduling features. Extensions come later, after the
department sees this release.

## What already exists (read it first)

- `core/`: term loading, input check, translator to CP-SAT, solve (incl. `solve_preferences_first`),
  minimal conflict sets, independent checker. Run `python run.py ...` to see it.
- `agent/`: OpenRouter LLM client (`llm.py`), notes -> constraints (`extract.py`), constraint -> plain
  English (`describe.py`), failure explanation + proven fix options incl. reassignments (`explain.py`).
- `agent_run.py`: the full flow in the terminal. The UI must offer the same flow.
- `tests/`: 42 tests. They must keep passing. `README.md` explains everything.
- Formats: term = `examples/e2_term.json`; constraints = list of `{id, type, hard, weight?, params, source}`.
- `.env` holds `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. Never print, log or commit the key.

## Decisions

| Topic | Decision |
| --- | --- |
| Who / where | Built in this local folder (not pushed to the repo yet) |
| Stack | Team stack: React + TypeScript + Tailwind (Vite), FastAPI backend. Match the repo scaffold (`github.com/Taha-005/Tessera`, folder `frontend/`: React 19, Tailwind 4, @tanstack/react-query, openapi-fetch with types generated from FastAPI's OpenAPI) so it moves into the repo later without a rewrite |
| Layout | ONE workspace. Left: offering, notes, rules. Right: timetable or conflict. Bottom bar: LLM calls, cost, time, checker status |
| Style | Professional admin tool, not "vibe coded". Inspired by AUB's registration site theme (https://sturegss.aub.edu.lb/StudentRegistrationSsb/ssb/term/termSelection?mode=search): colors, header feel, typography, density. Theme only: do not copy its content, logo or text |
| Start | App opens EMPTY; the user fills everything |
| Offering | Editable table: add/remove courses and sections, set who teaches each section (exact split only, no instructor pools yet) |
| Notes | Text box -> "Read notes" -> agent proposes rules |
| Rules | Each proposed rule shown in plain English (from `describe.py`) with the note it came from; approve / reject each. Agent questions shown with an answer box (answer goes back to the agent). Rejected-by-checker items shown. ALSO: add/edit rules by hand with a structured form (type, professor/course, days, times, hard or preference + weight), validated by `core/input_check.py` |
| Solve | Preferences-first by default. If preferences clash: show the explanation and options, user picks which to relax; also an "Automatic compromise" button (weights mode). If hard rules clash: explanation + fix buttons (drop rule / proven reassignment like "move 310L-5 from k to l"), click re-solves |
| Timetable views | (1) whole week grid with filter by course or professor, (2) per-professor view, (3) list/table view with export to Excel/CSV |
| Saving | Auto-save to a local file: offering, notes, rules (with status), last result; restored on reopen |
| Login | None in this release (roles later) |
| Out of scope | Rooms, instructor pools, catalogue import of "take together" groups, real 214-section data, login, deploy |

## Must hold

- The LLM never places a section and nothing reaches the solver without user approval.
- Every rule, from the agent or the form, goes through `core/input_check.py`.
- Clear states: loading, errors (LLM down -> say so, user can still solve with approved/hand-made rules), empty states.
- Keep the core importable and the 42 tests green; add tests for the API endpoints.
- README: how to install and run (backend + frontend) on Windows.

## Open questions: ASK the user before building

1. Time slots: since the app starts empty, are they pre-filled with AUB's standard grid
   (MWF 50 min, TR 75 min, labs 2h45 at 11:00/14:00), editable, or truly empty for the user to enter?
2. Professors: added automatically when typed into the offering, or managed as a separate list?
3. Add a "Load example" button (the 2nd-year example) for demos, even though the app starts empty?
4. Anything in this spec that needs a decision you would otherwise assume: ask, don't assume.

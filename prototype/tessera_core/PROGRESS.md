# Tessera progress (2026-12-03)

Local commits only since the last push; `data/real/`, `workspace*.json` and `.env` are never committed.
Dev servers (.claude/launch.json): `backend` (Fall, workspace.json) or `backend-spring` (workspace_spring.json) on
port 8000, Vite on 5173. How to run on Windows/Mac: README "Run".
Tests: `.venv\Scripts\python -m pytest -q tests` (215 pass, fake LLM; frontend `npm test` 4 pass). Real scale test: `scripts/real_term.py fall|spring --pools --groups data/real/no_clash_groups.csv`.

## Done
- **Release 1** (SPEC.md): UI, agent flow, conflict panel with proven fixes, exports.
- **Release 2** (SPEC_v2.md): meetings, shared lectures, TA parts, cross-listing, registrar importer + report,
  name hiding (P01…, unclear names asked before any LLM call), take-together groups import.
- **Release 3 core** (SPEC_v3.md): instructor pools. The solver picks who teaches each teaching unit.
  - New rules: `teach_count`, `max_load`, `instructor_blocked`, `fixed_section`.
  - Balance tie-breaker: smallest gap between the largest and smallest share.
  - The checker verifies assignments independently.
  - Explainer: per-course capacity facts and the "taught in pairs" wording; proven fixes "raise X's max load"
    and "let X also teach C" (max 2 of each kind).
  - Real Fall and Spring with pools + confirmed groups: SOLVED in 5–7 s, checker PASS.
- **Release 3 UI, slice 1:** four tabs with counters (`frontend/src/App.tsx`); "who can teach" pool editor
  with last-year hints (`Offering.tsx` CourseRow); imports produce pools; "no teacher" shown in the
  timetable, exports and tab counter.

- **Course side panel in plain words** (2026-11-30): one sentence per part by default; "Edit format" opens
  Part / Who runs it / When (readable labels) / Sections (each own or shared N, groups made automatically);
  exact groups and the section table under Advanced; one-line help per field.
- **Professor cards** (`api/cards.py`, `frontend/src/components/Professors.tsx`): notes plus fields marked
  from notes / edited by hand / approved. Each field becomes a rule with source "professor card: X". Hand
  edits are approved at once; "can teach" edits `course.pool`.
- **Read all + review** (`agent/cards_read.py`): background batches of 5, 3 in parallel, a repair round, a
  failed batch retried card by card, unclear names asked first, per-card status and retry, review list
  (Needs you / Ready / Approve all ready), contradiction check by code. One real run: 2 cards in 1 call,
  about $0.006, no names sent. 134 tests.

- **Paste one big text** (`POST /api/cards/paste`): split by code, sentence by sentence (carry-over for
  "He also…", shared sentences go to each person named, sentences about nobody go to the general notes,
  unclear names to Needs you). Read-all hardened: field shapes checked; any error marks a card "failed",
  never stuck "reading". New check: a days field that allows every weekday goes to Needs you.
- **Real end-to-end** (Fall, real LLM, 9 professors): split → Read all (6 s) → review → approve → solve
  SOLVED 1.2 s, checker PASS; 3 calls, $0.030 (+$0.004 re-read). No real name in any sent text.

- **Pushed** to `feat/TESS-54-core-and-agent` (commit 179cb46) under `prototype/tessera_core/`, after a scan
  of the staged files for real names, CRNs and keys (clean). This folder now has its own local git; make a
  local commit after each finished step.
- **Any-format upload** (`core/table_reader.py`, `api/upload.py`, `frontend/src/components/Upload.tsx`):
  title and blank rows skipped, the LLM sees only headers + value shapes, code makes its own guess, and
  disagreements are flagged "please check". A preview lets the person fix columns, rows are checked by code,
  and mappings are remembered by header set. On 5 made-up files the real LLM mapped all 5 correctly
  ($0.013); code's guess alone also got all 5 right. 147 tests.

- **Core planning** (2026-12-02, `core/planning.py`, `api/planning.py`, `Planning.tsx`): Planning tab (projections,
  other departments, core plan grid, outside list, Make cohort rules, cohort check); Courses tab "Seats and sections
  needed" (seats per section and per part from last year's caps, students, needed vs now, overrides, Apply).
  Real Spring core (`scripts/spring_core.py`, meeting data in `data/real/spring_plan.json`): last year's counts
  SOLVED 2.8 s / 98 sections; computed counts SOLVED 5.3 s / 125 sections; checker PASS both; all 12 cohorts OK.
  INDE seats = 40 (TEST VALUE). App on Spring: launch config `backend-spring` (workspace_spring.json).

- **Soft cohort overlaps** (2026-12-03): rule `cohort_overlap` from the core plan; pair cost = students /
  (sections X x sections Y), summed over cohorts taking both. One objective, strict levels computed from the data
  (preferences > overlaps > spread > balance). Real Spring, computed counts: 144 overlaps (172.8 expected
  students) -> 0 at 60 s (10 at 10 s, 3 at 30 s); hard-only solve 5 s; checker PASS. No unavoidable overlap
  on Spring core. Spring workspace time limit = 60 s.
- **Take rates** (2026-12-03): last year's enrollment (cap - seats left) from the export; suggested rate =
  (enrollment - other depts) / our cohort students, max 1, "no rate" when undefined; ESTIMATE, default not
  applied, per course: don't use / suggested / own. Spring: 107 sections with rates vs 98 last year vs 125
  without; both SOLVED (time limit 60 s), checker PASS, 0 overlaps, all cohorts OK.
  `scripts/spring_core.py --soft` / `--rates` print the reports.

- **Normal / max seats + borderline questions** (2026-12-03): max seats per part (lectures +10% rounded,
  labs/recitations = normal, editable); counts use normal seats; a lecture part that also fits in one meeting
  fewer with max seats becomes a question (last year's count + enrollment shown), default round up, answer
  saved per course; overflow warning on applied counts. Spring asks 4: 210 (9 or 8 lectures), 321 (8/7),
  338 (2/1, last year 1 with 46 enrolled), INDE 410 (6/5).
- **Cohort view** (Timetable -> By cohort): a cohort's courses, number of clash-free combinations, the 20 most
  compact (fewest days, then shortest span) with Previous/Next, and remaining overlaps. From the cohort check.
- **Agent vocabulary**: teach_count, max_load, instructor_blocked, fixed_section; KNOWN lists section ids.
- **README Run** for Windows and Mac + `requirements.txt`.

- **210 fixes** (2026-12-03): the importer now calls a single-day 1h45 session starting 17:00+ a recitation
  (EECE 210 and 290; 230/231 at 14:00 stay labs). Approved rule for 210: recitation earliest 17:00 (history +
  interview). A shared lecture never keeps one section alone: like past terms (Fall 230: 2,2,2,2,3) the last
  group takes it, so 210 at 17 sections has 8 lectures (2 x 7 + 3) and shows the overflow warning.
- **Realistic Spring** (2026-12-03): labs/recitations default to last year's start times per course part
  (editable, "use the full grid"); soft day spread for labs/recitations; soft teaching caps = last year + 1
  (editable; a note when the pool's caps don't cover the sections); a cap-respecting teacher hint.
- **Professor day pattern** (soft): each professor's lectures all on MWF or all on TR. Spring: 15 mixed ->
  0 at 120 s (5 left at 60 s, where balance and overlaps are not fully reached either).
  Objective order: hard > preferences > balance > cohort overlaps > day pattern > day spread > same-time spread.
- **Auto-saved text boxes** keep a local draft (src/draft.ts, `npm test`): a save's answer never
  overwrites newer typing (notes, cards, term name, paste box).
- **Unified assistant** (side panel, every tab; from a card it is focused on that person). One tool list
  (`api/tools.py`, 31 tools: read / edit / run) over the existing API logic. Reads answer at once; edits are
  proposals with before/after, ticks and all-or-nothing Apply (dependencies found by dry runs); solve makes
  a draft only (Use / Discard on the Timetable tab). Chat + applied-change log saved per term; last 6 turns
  sent; names hidden. Real-LLM trial (`scripts/assistant_trial.py`, 10 requests): about $0.015 per request.
- **Assistant: documents, every field** (2026-12-04):
  - **Documents:** "Attach file" or drop on the panel: PDF, Word, PowerPoint, Excel, CSV, text, .eml, HTML
    (`core/doc_reader.py`, code only, 10 MB; first 40k characters).
    Sent as untrusted data; the assistant proposes only where the document differs from the term, copies
    values exactly, asks about sums like "100+20" and disagreements, never re-proposes earlier documents.
  - **Every field:** new tools `edit_part` (parts, kind, length, lecturer/TA, sharing), `rename_course`,
    `edit_sections`, `slot_grid`, `set_slot_kind`, `remove_slot_kind`, `set_term_name`, `set_planning_lists`,
    `remove_professor`, `set_notes`, `set_relaxed`, `set_solve_mode`; `edit_course` also/e_classrooms;
    `edit_card` notes/rank/employment/target load. Rule types listed in the prompt (test: none missing).
  - **Fixes:** a failed dry run goes back to the LLM once (repair round); plain-text answers shown as the
    reply; `set_sections` keeps fixed teachers (like the Courses tab); `set_core_plan` accepts any cohort of
    the plan; removing absent other-department demand changes nothing; no-effect changes left out; titles and
    case ignored for professors ("Dr k"); the chat shows a sent message at once.
  - **Real-LLM check** on the 2nd-year example: 6 invented documents all correct; a department planning
    workbook, 3 runs: 18/18 proposed changes correct, "100+20" asked every time.

- **Professor names sent as written** (2026-12-04, team decision in code review): the P01... masking is removed
  (`PrivateLLM`, mask/unmask, the leak check). `agent/names.py` keeps only name matching (`NameMatcher`, used to
  split a pasted text by professor). AI clients come from `db.llm_log.app_llm(app)` (recorded as before;
  `llm_call.sent_text` holds the real text; `llm_call_code` keeps earlier calls' codes, no new rows). Notes and
  card reading no longer stop to ask about unclear names first; upload column mapping sends headers as written.
- **Timetable and professor cards** (2026-12-04): the Timetable tab has one scrollbar (the page); the grid is no
  longer squeezed into a small inner box, and the day header stays pinned. Professor cards have a rename box (✎ by
  the name) and list the rules about that professor made on the Rules tab or by the assistant. Renaming now moves
  the card (notes, fields, rank), can-teach lists, card rules, the faculty link and solved timetables; before, the
  card was lost and a name left in a can-teach list came back as a second professor (`tests/test_rename_professor.py`).
- **Card rules on the card** (2026-12-04): a rule about one professor that a card field can hold (days, slots,
  blocked, mornings/afternoons/days preference, max load, sections of a course on the card) goes on the card: the
  assistant's add_rule fills the card instead (`api/cards.py` card_patch), and older rules get "move to card" on
  the card. Rules the card can't hold ("not before 10") stay rules. edit_card also takes rank/employment sent
  inside fields ("Eid is full time" was refused), and the professor read shows rank and employment.
- **Assistant proposals start unticked** (2026-12-05): a person ticks each change to apply; with more than one,
  "Tick all (n)" at the bottom ticks every change that can be applied ("Untick all" clears them).

- **Department feedback** (2026-12-03):
  - **Take rates:** off (`TAKE_RATES = False`; the column is hidden, the code and tests are kept).
  - **EECE 210:** each section has its own lecture and recitation, 36 seats each (importer `OWN_PARTS`). 230 and 330 keep their shared lectures.
  - **Seats table:**
    - "Add lab / recitation / e-classroom" ticks change the course's format.
    - Max room capacity is shown under each part; the section seats box is gone.
    - New columns: "Needed number of sections", Override button, "After override", Edits (from the term history; "history comes with the database" when empty).
    - A Summary dialog per course.
  - **E-classrooms:**
    - An e-classroom lab holds 40 students, a normal lab 18. A course can put 0–2 of its labs in one.
    - Labs needed: normal labs × 18 + e-classroom labs × 40 ≥ students. Lectures follow their labs.
    - The solver picks which labs go in an e-classroom. Hard rule: at most 3 e-classroom labs at the same time.
    - Marked in the timetable.
- **Professor page feedback** (2026-12-03):
  - **Notes overwrite:** already fixed by the draft boxes. Checked by editing a card after Read and during one; a regression test was added.
  - **Available slots:**
    - A card has any number of windows (days + start–end); an empty list means available any time. "Blocked" stays for exceptions.
    - New rule `instructor_windows`: a class fits entirely inside one window. It is in the input check, translator, checker, describe and the agent's vocabulary.
    - Old "not before / after" fields become one window on load.
    - Real LLM: "he gives tr only, 9.30 till 10.45 or 2 till 3.15" gives two TR windows and no questions.
    - A re-read drops note fields the notes no longer say.
    - Code check: a slot on a day the Days field excludes.
  - **Rank list and Full-time / Part-time** on the card header (saved on the card).
  - **Max students per section, per course** ("Can teach" row):
    - Sections the person teaches are capped at that number.
    - The seat math assumes they teach their max sections (else their soft cap) at that size, so the course may need more.
    - The course shows "N sections of X capped at M because of …".
  - **Answering questions:**
    - Reply box under each card question: the answer is saved next to the question, and the card is re-read with notes + answers. Fields come back "from notes" for approval.
    - "Reply in assistant" opens the unified assistant (built) with the question, note and professor filled in, on cards and on the Rules tab. The Rules-tab answer box already sends answer + note to the agent.
  - **Fewer questions:**
    - The prompt says to ask only about what the notes say.
    - A code guard drops questions about max load or courses when the notes (and answers) never mention them.
  - **Name hiding:** a possessive ("X's") no longer breaks a multi-word name. Found when a reply went to the wrong person; it was dismissed, not applied.

## Next (in order)
0. Ask the department: can we get last year's projections, so take rates can be computed properly?
   Also: INDE times (taught by INDE, we may not control them); 502 needs 2 sections at 200 seats
   for 266 E4 students (is the cap real for a project course?).
1. "Learned from history": propose rules like "210 recitations at 17:00 or later" automatically from last
   year's export (part times that never vary), for the department to approve. Done by hand for 210 for now.
2. Cards: an exact count (not only max) in the UI, and preferred days in the preference field.
3. Upload: test on a real department file when one arrives; the course-type column is read but not used yet.
4. Cross-page checks on both tabs (only "days vs. course days" exists so far); a progress state for slow
   proven fixes (about 2.5 min on real data).
5. Spring is set to 120 s (every goal level reached); at 60 s balance and overlaps are not fully reached.

## Decisions
- Load unit = taught meetings (a shared lecture counts once, TA parts count 0).
- Pools: three levels (pool, exact/max count, fixed section). One shared list, edited mainly on Courses.
- Imported people = pool + grey "last year N" hint (never a rule). Lab-only courses get an empty pool (TA).
- An empty pool on a lecture: solve anyway and flag "no teacher" everywhere.
- Name matching: a typo is 1 edit and the same first letter (2 edits only for 8+ letters). "skip" turns an
  unknown name into "(unknown person)".
- `course_days` applies to the lecture unless `component` is given.

- **Failure demo fixed** (2026-12-05): Explain crashed on any impossible term with the department defaults on
  (the "max 3 lecture sections per slot" count rule was not prepared for the fix checks: `agent/explain.py`).
  Applying a fix after Solve re-solved preferences-first, which hardened the soft-only defaults (INVALID_INPUT) and
  then failed on a preference clash; it now re-runs A and B like Solve (`api/routes.py` apply_fix), and
  preferences-first leaves soft-only types soft (`core/solve.py`). Test: `tests/test_demo_flow.py` (defaults on).

## Half-finished / known gaps
- The old taught-by parser in `frontend/src/offering.ts` is unused now (kept for reference).
- Unsupported rules still show an Approve button (harmless).
- The local `workspace.json` holds the imported real Fall term plus test rules from the real-LLM run.
- Frontend tests: only the draft logic (`npm test`).

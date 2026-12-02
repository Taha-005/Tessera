# Tessera progress (2026-12-03)

Local commits only since the last push; `data/real/`, `workspace*.json` and `.env` are never committed.
Dev servers (.claude/launch.json): `backend` (Fall, workspace.json) or `backend-spring` (workspace_spring.json) on
port 8000, Vite on 5173. How to run on Windows/Mac: README "Run".
Tests: `.venv\Scripts\python -m pytest -q tests` (177 pass, fake LLM). Real scale test: `scripts/real_term.py fall|spring --pools --groups data/real/no_clash_groups.csv`.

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

## Next (in order)
0. Ask the department: can we get last year's projections, so take rates can be computed properly?
   Also: INDE times (taught by INDE, we may not control them); 502 needs 2 sections at 200 seats
   for 266 E4 students (is the cap real for a project course?).
1. Real-LLM check of the new vocabulary on a few notes (only fake-LLM tests so far).
2. Cards: an exact count (not only max) in the UI, and preferred days in the preference field.
3. Upload: test on a real department file when one arrives; the course-type column is read but not used yet.
4. Cross-page checks on both tabs (only "days vs. course days" exists so far); a progress state for slow
   proven fixes (about 2.5 min on real data).
5. The importer calls EECE 210's evening 1h45 session a "lab" (rule: one day and 100+ min = lab); the
   department can change it with the Part dropdown. 210 in the local workspace has an extra "lab 3" part
   added by hand earlier (not from the import).

## Decisions
- Load unit = taught meetings (a shared lecture counts once, TA parts count 0).
- Pools: three levels (pool, exact/max count, fixed section). One shared list, edited mainly on Courses.
- Imported people = pool + grey "last year N" hint (never a rule). Lab-only courses get an empty pool (TA).
- An empty pool on a lecture: solve anyway and flag "no teacher" everywhere.
- Name matching: a typo is 1 edit and the same first letter (2 edits only for 8+ letters). "skip" turns an
  unknown name into "(unknown person)".
- `course_days` applies to the lecture unless `component` is given.

## Half-finished / known gaps
- The old taught-by parser in `frontend/src/offering.ts` is unused now (kept for reference).
- Unsupported rules still show an Approve button (harmless).
- The local `workspace.json` holds the imported real Fall term plus test rules from the real-LLM run.
- No frontend unit tests yet.

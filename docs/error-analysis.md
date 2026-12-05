# Error analysis

Every incorrect result found while building and evaluating Tessera on real data: what went wrong, what it would
have cost, whether the AI or something else caused it, and the evidence that the fix works. Grouped by
consequence, worst first.

## Summary

| # | Error | Consequence | Cause | Found by | Fixed, and how we know |
|---|---|---|---|---|---|
| E1 | A timetable that failed the checker could be approved as the term's official schedule | **Severe, silent:** a broken timetable published as official | Tool / logic (`db/schedules.approve` ignored the checker) | Building the Failure Matrix | Yes: `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` fails on the old code (approved, HTTP 200) and passes with the fix (refused, 422) |
| E2 | The planning workbook reader read **no core plan and no lab lists** from the department's real workbook | **Severe, silent:** no cohort rules, so cohorts' required courses could clash with no warning | Data format (the real layout stacks the Fall and Spring blocks; the reader had only seen an invented layout) | Running the evaluation on the real 202720 workbook | Yes: on the real workbook, core-plan rows 0 → 61, lab lists 0 → 38, unplaced cells 62 → 16; `test_planning_real_layout.py` holds the real layout with invented numbers |
| E3 | The default "labs end by 18:15" made the term impossible (graduate labs; EECE 433's 16:00-18:45 lab) | **Blocking, visible:** no timetable at all | Rule versus data: a department default that its own timetables do not follow. The department's real **Fall 2026-27** timetable runs 5 undergraduate labs 16:00-18:45 (EECE 433 and four EECE 435L sections): the checker's only objection to it | Tessera's conflict report: `NO_SOLUTION`, with that one rule as the whole conflict; then scoring the department's own timetable | Handled by a person's fix (rule limited to courses below 500; EECE 433's lab given its usual starts), recorded in every evaluation report. **Open question for the department:** is "labs end by 18:15" a real rule, or should 16:00 labs be allowed? |
| E4 | The registrar names a lab **coordinator**, not the lab instructor | **Moderate:** wrong who-can-teach and loads for lab courses | Data (Banner) | Comparing the registrar with the department's Fall 2026-27 sheet | Mitigated: lab courses taken only from the department's sheets. Measured: the coordinator differs from the real instructor on 54 of 72 lab sections |
| E5 | One person listed on every final-year project section (EECE 501/502) | **Moderate:** one professor appears to teach ~50 sections a term | Data (coordination, not teaching) | A profile with 111 sections | Mitigated: 501/502 left out of loads and preferences (97 sections) |
| E6 | Names written "First Last", "Last First", or two people in one cell, split one person into two profiles | **Moderate:** a professor's history split, preferences weaker or wrong | Data (inconsistent name formats) | Spot-checking profiles against a separate count | Fixed in `scripts/history.py`: 72 → 66 people after merging; 5 professors checked against an independent count |
| E7 | Our own analysis first said the registrar's lecturer was wrong on 43 of 190 rows | **Low, but it shaped a decision** (whether the older registrar years can be trusted) | Human analysis error: recitation, lab and active-learning rows were counted as lectures | Rechecking on lecture rows only | Corrected: the registrar matches the department on **228 of 231** lecture sections; the two older years are kept |
| E8 | "Try every preference as a hard rule" also hardened the two rules that can only be soft (full-timers first; MWF/TR balance), so with the department defaults approved that solve stopped with *invalid input* | **Blocking, visible:** the assistant's "run a solve" and the Fix button's fallback gave no timetable | Tool / logic (`core/solve.solve_preferences_first` hardened every soft rule, ignoring the soft-only list) | The browser check (`eval/ui_check.py`): the screenshot showed "Fix these first: D1 … is always soft" instead of a timetable | Yes: soft-only rules stay soft. `test_failures.py::test_F_found_preferences_first_keeps_soft_only_defaults_soft` fails on the old code (INVALID_INPUT) and passes with the fix; the rerun browser check shows a solved, checker-passed timetable |
| E10 | The AI evaluation script counted a question only if it was marked as a name question; since PR #32 the AI asks about unclear names itself and questions carry no such mark, so every question was missed | **Moderate, silent:** a correct question on an unclear name ("Novak", two professors) would have been scored wrong, and an unwanted question not penalised, understating or overstating the AI against the parser | Tool / logic in our own evaluation (`eval/agent_eval.py`, behind the app after PR #32) | Writing a test with a scripted AI before the paid run (2026-12-05) | Yes, before any AI run used it: any open question counts. `test_agent_eval.py::test_agent_eval_grades_right_wrong_and_questions_and_traces_the_timetable_before_and_after` fails on the old code (the question is not seen) and passes with the fix |
| E11 | The frontend's generated API types were not refreshed after PR #40 added `/api/upload/detect`, so the screen called it with its type check switched off (`as never`) | **Low, but silent:** a change to that endpoint's request or answer would not have been caught when compiling the frontend | Process: generated types not regenerated with the API change | The new contract test, 2026-12-05 | Yes: types regenerated. `test_api_contract.py::test_the_frontend_types_match_the_api` fails on the old `schema.d.ts`, naming the endpoint, and passes now |
| E9 | After PR #32 removed name masking, the failure matrix and threat model cited 5 tests that no longer existed | **Low, but silent:** evidence pointing at proof that is gone | Process: the documents were not updated with the code | `test_docs_references.py`, on the first run after rebasing onto PR #32 | Yes: the rows were rewritten for the new behaviour (F4, F5, T4) and the test passes |

## By cause

- **AI (agent) mistakes:** none found yet. The AI has not yet been run on the department's real notes; that
  run (with its traces and cost) is pending and will be added here, with each wrong reading traced to its cause.
- **Tool and logic faults:** E1 (approval), E2 (reader), E8 (soft-only rules hardened).
- **Data faults:** E4, E5, E6. They come from how the registrar records people, so the fix is in how Tessera
  reads the data, not in the data.
- **Rule versus data conflicts:** E3. Neither is wrong on its own; Tessera's job is to show the conflict
  precisely, and it did.
- **Our own analysis:** E7.
- **Process (documents, scripts and generated types behind the code):** E9, E10, E11 (an evaluation script still expected the
  questions of the masking design).

## After the fix: regression tests and what remains

Checked on `main` at PR #35 (2026-12-05), full suite 537 passed, 2 skipped. "Not measured" means nobody has counted it.

| # | Regression test | Passes today | What remains, and how often |
|---|---|---|---|
| E1 | `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` (fails on the old code) | Yes | Nothing observed |
| E2 | `test_planning_real_layout.py::test_the_real_layout_reads_every_block` | Yes | 16 cells of the real workbook are still not placed in any table; what they hold is not checked yet |
| E3 | None: a question for the department, not a code fault | - | Every evaluation run applies the person's fix. The department's own Fall 2026-27 timetable has 5 labs ending after 18:15 |
| E4 | `test_history_scripts.py::test_history_merges_name_formats_takes_labs_from_the_department_and_drops_projects` (fails if registrar lab courses are kept) | Yes | Lab courses come only from the department's sheets, which exist for 2026-27 only: 107 registrar lab sections of the older terms are left out of who-can-teach |
| E5 | Same test (fails if EECE 501/502 are kept) | Yes | 97 project sections left out of loads and preferences; nothing else known |
| E6 | Same test (fails if two people in one cell are not split) | Yes | Checked on 5 professors; the other merges are not measured |
| E7 | None: an analysis error | - | 3 of 231 lecture sections still name a different lecturer in the registrar than in the department's sheet; not examined |
| E8 | `test_failures.py::test_F_found_preferences_first_keeps_soft_only_defaults_soft` (fails on the old code) | Yes | Nothing observed; the browser check after the fix shows a solved timetable that passes the checker |
| E9 | `test_docs_references.py::test_every_test_cited_in_the_evidence_documents_exists` | Yes | 0 missing citations |
| E10 | `test_agent_eval.py::test_agent_eval_grades_right_wrong_and_questions_and_traces_the_timetable_before_and_after` (fails on the old code) | Yes | Found before the AI run, so no reported result was affected |
| E11 | `test_api_contract.py::test_the_frontend_types_match_the_api` (fails on the old types) | Yes | The screen still calls `/api/upload/detect` with `as never`; the types now exist, so the casts can go |

**Note on E4-E6:** the fixes live in the scripts that build the history baseline, `scripts/history.py` (E6: name
formats merged) and `scripts/profiles.py` (E4: lab courses only from the department's sheets; E5: EECE 501/502
left out), in the app folder. The test runs both scripts as the evaluation does, on invented terms and people, and
was checked to fail when each of the three fixes is undone (2026-12-05).

## What this changed

- Approval now requires the independent checker to pass (E1).
- Rules that can only be soft are never turned into hard rules (E8); the browser check now runs a real solve as
  part of its setup, so a solve that stops with invalid input is seen on screen.
- Every reader is tested on the department's real layout, with invented numbers, not only on a layout we made
  up (E2).
- The history baseline uses lecture rows only, takes lab courses from the department's sheets, and leaves out
  project courses (E4, E5); names are matched across formats (E6).
- Evaluation reports record every fix a person applied (E3), so the results can be reproduced and judged.

# Failure Matrix

How Tessera behaves when something goes wrong: what triggers each failure, how it is detected, what the system
does (retry, fallback or stop), what the user sees, and what is left in storage afterwards. Every row is backed
by a test that checks the final state, not just the error.

- **Verified on:** branch `docs/failure-matrix` (from `main` at `da6eb29`), 2026-12-04.
- **Rerun every test cited here** (from `prototype/tessera_core/`; test paths below are relative to that folder):
  `python -m pytest -q tests/test_failures.py` plus the tests named in each row, or the full suite
  `python -m pytest -q tests` (429 passed, 2 skipped: the 2 need real department data that is never committed).
- **Data:** all tests use invented names and courses. The AI provider is replaced by a fake client: no key, no cost.

## The matrix

| # | Failure | Trigger | Detection | Handling | User sees | Final state | Evidence (tests) |
|---|---|---|---|---|---|---|---|
| F1 | The AI's proposed rules are invalid | Unknown rule type, unknown professor or course, wrong parameters | `core/input_check.py` validates every proposal | One repair round: the errors go back to the AI. Still invalid: rejected, never stored | Rejected proposals listed with the reason ("unknown instructor") | No invalid rule stored; approved rules untouched | `test_agent.py::test_bad_output_gets_one_repair_round`, `::test_still_bad_after_repair_is_rejected_not_used`; `test_api.py::test_checker_rejected_proposals_are_shown_not_stored` |
| F2 | The AI service is down, or answers with something unreadable | No key, provider outage, HTTP error, prose instead of JSON | `OpenRouterLLM` raises `LLMError`; `parse_json` rejects non-JSON | Stop the AI step. Everything else keeps working: rules by hand, solving, deterministic explanations | HTTP 503: "The language model … You can still add rules by hand and solve." | Rules, notes and timetable unchanged | `test_api.py::test_llm_down_still_solves_and_explains_without_it`; `test_failures.py::test_F2_ai_unreadable_answer_is_handled_like_a_failure`; **harder variation:** `::test_F2_hard_ai_fails_midway_through_a_reread_and_nothing_changes` |
| F3 | Temporary network problem or rate limit at the AI provider | Connection reset, timeout, HTTP 429 / 5xx | The client catches the error per attempt | Retried up to 2 more times, waiting 1 s then 2 s (3 tries in all). A wrong key or bad request (400/401/402/403) is not retried | Nothing if a retry succeeds; otherwise the F2 message | Every call recorded in `llm_call`, failures included, with the retry count | `test_failures.py::test_F3_temporary_network_errors_are_retried_then_succeed`, `::test_F3_rate_limit_is_retried_but_a_bad_key_is_not` |
| F4 | A professor named in the notes is unclear | A shared surname ("Rizzo"), a typo, a lone first name | `NameMatcher` (`agent/names.py`) never guesses: ambiguous or misspelt names are left unmatched; the AI sees the note as written | The AI returns a question instead of a rule; a rule naming someone not on the professor list is rejected by the input check (F1) | A question under the note | No rule stored for the unclear professor; the notes are kept | `test_names.py::test_ambiguous_name_is_unclear_and_the_full_name_is_not`, `::test_a_typo_is_never_guessed`, `::test_reading_notes_no_longer_stops_to_ask_about_names` |
| F5 | A message names someone who is not on the professor list | "Dr Khoury" written in the assistant chat, no such professor | The names written after a title are checked against the professor list | The AI is told the name is not on the list, so it cannot map it to a similar professor | "not on the professor list: Khoury" | Nothing assigned to an unknown person | `test_documents_chat.py::test_a_name_not_on_the_list_is_told_to_the_llm_and_shown` |
| F6 | An AI proposal is wrong in meaning but valid in form | E.g. the right professor with the wrong days | Not detectable by code: this is what human approval is for | Every AI proposal is pending; only approved rules reach the solver | The proposal waits in the review list | Solving ignores pending rules | `test_api.py::test_agent_proposals_are_pending_and_not_solved` |
| F7 | No timetable satisfies the approved rules | Conflicting rules, or an impossible offering | CP-SAT proves infeasibility | The smallest conflicting set of rules is computed; the AI explains it; only fixes the solver has proven are offered | "No solution", the conflicting rules, proven fixes | Previous drafts kept; nothing approved | `test_api.py::test_llm_down_still_solves_and_explains_without_it`, `::test_proven_reassignment_fixes_and_resolves`; `test_core.py::test_prefs_first_hard_conflict_is_still_no_solution`; with the department defaults on (Explain crashed here before PR #44): `test_demo_flow.py::test_impossible_demo_is_explained_and_fixed` |
| F8 | The solver's timetable breaks a hard rule | A solver or translation bug | The independent checker (`core/checker.py`, shares no code with the solver) | Shown as FAIL with the problems. **A FAIL (or never-checked) timetable cannot be approved** | "checker FAIL" and up to 5 problems; approval refused with the reason | Draft stays a draft; the term's approved timetable unchanged; no approval logged | `test_core.py::test_checker_catches_a_bad_timetable`; **harder variation:** `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` |
| F9 | The term or a rule is malformed | Duplicate ids, unknown references, bad parameters | Input check before solving | Nothing is solved | `INVALID_INPUT` with the list of errors | Nothing changed | `test_core.py::test_bad_input_is_rejected_before_solving`, `::test_duplicate_ids_rejected` |
| F10 | The solver runs out of time before finding any timetable | Time limit too short for the term | CP-SAT status UNKNOWN | Stop; suggest a longer limit. No empty draft is saved | "time limit reached before any timetable was found; try a longer limit" | The last good timetable stays in Saved drafts; one click (Use) restores it | `test_failures.py::test_F10_solver_time_out_is_shown_and_the_last_good_timetable_can_be_restored`; `test_db_drafts.py::test_a_failed_solve_stays_in_the_entry` |
| F11 | Two people edit the same term | A second tab saves from an older version | Version number on every save | The stale save is refused; a tab's own rapid autosaves never conflict | HTTP 409 "someone else changed this term; reload" with a Reload button | The other person's change is kept | `test_db_workspace.py::test_second_tab_with_an_old_version_gets_409_and_nothing_changes`, `::test_twenty_rapid_saves_from_one_tab_never_conflict` |
| F12 | A department file is wrong or an import fails halfway | Missing column, nonsense time, an error mid-import | The reader validates before saving; one transaction per import | Refused with the column or row named; a failure rolls everything back | The problem list in the preview, or HTTP 422 naming the column | Nothing half-written; only the document's "failed" status is kept | `test_db_faculty.py::test_missing_column_refuses_the_file`; `test_db_catalogue.py::test_wrong_columns_refused`; `test_db_b7.py::test_a_converted_time_that_makes_no_sense_is_refused`; `test_db_logs.py::test_failed_import_leaves_only_the_failed_status`, `::test_failed_change_leaves_no_log_row` |
| F13 | A crafted or unsuitable upload | Wrong type, over 10 MB, a name like `../../x.csv` | Checked on upload | Refused; files are stored under an id, never under the uploaded name | HTTP 422 with the reason | No file written outside the files folder; no row for a refused file | `test_db_documents.py::test_wrong_type_refused`, `::test_too_big_refused`, `::test_path_in_name_cannot_escape`, `::test_failed_row_leaves_no_file` |
| F14 | The term is switched while a solve or card reading runs | Picking another term mid-job | The store knows a job is running | Refused until the job ends | HTTP 422 | The job writes into the term it started on | `test_db_workspace.py::test_term_cannot_switch_while_solving` |
| F15 | An attached document cannot be read, or is very long | A photo or scan with no text, a damaged upload, an unknown type, over 10 MB, over 40,000 characters | `core/doc_reader.py` before anything reaches the AI | Unreadable: refused with the reason. Long: only the first 40,000 characters are kept, and the AI and the person are told | HTTP 422 "Could not read photo.png: images can't be read …"; for a long file, a warning on the attachment | Nothing sent to the AI for a refused file; the chat and term unchanged | `test_documents_chat.py::test_unreadable_files_get_a_plain_reason`, `::test_too_large`, `::test_long_document_is_cut_and_says_so`, `::test_attach_errors_and_chat_validation` |
| F16 | A cohort cannot get a clash-free week | A section with no fitting section of another required course of the cohort (e.g. a lab whose every section clashes with the lecture) | `core/planning.cohort_report`, from the timetable alone | The solver first minimises these forced conflicts, then other overlaps; the timetable is still produced | The Solve headline: "N students without a clash-free week (M conflicting pairs)", per cohort in the details | A valid timetable with the remaining conflicts counted, not hidden | `test_forced.py::test_solver_avoids_forced_conflicts_first`, `::test_own_lab_pair_counts_only_when_no_lab_section_fits` |
| F17 | The professors' preferences cannot all hold (option B) | Two approved preferences that contradict each other, or too many for the slots | The preferences-first solve returns `PREFERENCES_CLASH`; the clash search has its own time budget | B never ends empty: it re-solves with the preferences as strong wishes, lists which clash and offers Relax; if B still finds nothing, it shows A's timetable. Relax re-solves with the full time limit | "B (preferences as strong wishes): N not met", the clashing preferences and a Relax button | A and B both hold a timetable; no preference is relaxed without a person | `test_forced.py::test_b_never_ends_empty_strong_wishes_and_clash_list`, `::test_b_empty_still_shows_and_switch_and_relax_resolve_get_the_full_limit`, `::test_clash_search_has_its_own_budget_and_reports_steps` |
| F18 | A count rule or "at most N at once" cannot fit, or its formula is wrong | "At most 1 at a time" for 4 sections and 3 slots; a formula such as `sections ** 2` or code in a formula | `core/input_check.py`, before solving | Refused before solving, with the numbers and the fix ("use auto"); formulas are read by a small whitelist, never run as code | `INVALID_INPUT`: "4 sections but only 3 slots …" | No failed solve; rules unchanged | `test_max_parallel.py::test_a_hard_max_that_cant_fit_is_said_before_solving`; `test_count.py::test_formula_errors_are_rejected` |
| F19 | Too many goals for the solver's number range | Many weighted goal levels whose combined weights would overflow 64 bits | `core/solve.py` checks the size before building the objective | The lowest tie-breakers are left out instead of failing with an invalid model | The timetable, with the dropped goals listed in the result | A valid timetable; nothing else changed | `test_forced.py::test_too_many_goals_drop_the_lowest_instead_of_an_invalid_model` |

## Harder variations (verified final state, safe recovery, no side effects)

**F2-hard: the AI fails in the middle of a re-reading.** The term already holds an approved rule (by hand), a
pending proposal from an earlier reading, and a solved timetable. A second reading fails at the provider (HTTP
500). The test checks that the user gets the 503 message; that **every rule (approved and pending), the
timetable, and the newly typed notes are exactly as before**; that the failed call is recorded in `llm_call` with
its error; and that the next reading works normally (recovery).

**F8-hard: a timetable the checker failed is approved.** A draft whose independent check failed (e.g. a solver
bug), and a draft that was never checked, are both refused with the reason. The test checks that **both stay
drafts, the term's approved timetable is unchanged, and no approval is written to the change log**. It also
checks the legitimate paths still work: a timetable that passed is approved, and the department's own schedule
(a reference, not solver output) can still be approved.

### Expected and actual behaviour of the harder variations

"Actual" is what the cited test (and, for F8-hard, the browser check) observed when run; each test fails if the
actual behaviour differs from the expected.

| | Expected | Actual | What the user sees | Final state checked |
|---|---|---|---|---|
| **F2-hard** (`test_failures.py::test_F2_hard_ai_fails_midway_through_a_reread_and_nothing_changes`) | The second reading fails at the provider (HTTP 500); nothing already in the term changes; the user can carry on; the next reading works | As expected: HTTP 503; approved and pending rules, timetable and the newly typed notes identical to before; the failed call recorded in `llm_call` with its error and the text sent; the next reading succeeds and adds its proposal | "The language model … You can still add rules by hand and solve." | Rules, timetable, notes, AI call record |
| **F8-hard, before the fix** | A timetable the checker failed is refused | **Not as expected:** approved as the term's official timetable (HTTP 200). This is bug E1 (`docs/error-analysis.md`), found by this test | Nothing warned: the FAIL timetable became the approved one | - |
| **F8-hard, after the fix** (`test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved`) | Both a FAIL draft and a never-checked draft are refused with the reason; a passing timetable and the department's own schedule can still be approved | As expected: HTTP 422 "the checker found problems: … teaches two meetings at once …" and "never checked"; both stay drafts; the approved timetable unchanged; no approval logged | In the browser (`eval/ui_check.py`, `reports/ui/approval-refused.png`): the refusal and its reason in the Saved drafts panel, the approved timetable unchanged | Draft status, the term's approved timetable, the change log |

## Found while building this matrix

**Approval ignored the checker (fixed).** Before this branch, `db/schedules.approve` locked any draft as the
term's official timetable without looking at the checker's result, so a timetable marked FAIL on screen could
be approved. The fix: a Tessera timetable is approved only if the checker passed. Regression proof: with the old
`db/schedules.py` restored, `test_F8_hard…` fails (the FAIL draft is approved, HTTP 200 instead of 422); with the
fix it passes.

**Soft-only rules were hardened (fixed).** The browser check's screenshot showed "Fix these first: D1
fulltime_first is always soft" instead of a timetable. "Try every preference as hard" (used by the assistant's
solve and by Fix when there is no A/B comparison) hardened the full-timers-first and MWF/TR-balance defaults,
which the input check accepts only as soft. `test_F_found_preferences_first_keeps_soft_only_defaults_soft`
fails on the old `core/solve.py` and passes with the fix. See error analysis E8.

**Two of the matrix rows were also checked in a real browser.** `eval/ui_check.py` drives the built app in
Chrome: a stale second tab gets "Your last change was not saved" with Reload (F11), and Approve on a draft the
checker failed is refused on screen while the approved timetable stays unchanged (F8-hard). Results and
screenshots: `reports/ui/`.

## Limits of this matrix

- **What the screen shows is checked in a browser only for F11 and F8-hard** (`eval/ui_check.py`, run by hand, not
  in CI); for the other rows, tests confirm the status code and message the UI displays, not the rendering.
- **Deliberate attacks** (prompt injection in notes, cards or the assistant chat, key leaks, unauthorised users)
  are in the threat model, [`threat-model.md`](threat-model.md), with their own tests in `tests/test_threats.py`.
- **Every test cited here must exist:** `tests/test_docs_references.py` fails CI if one is renamed or deleted.

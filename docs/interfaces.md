# Interfaces: contracts, validation, errors and state

Each boundary in Tessera, what crosses it, how it is checked, what the user sees when it fails and how they
recover, and the test that holds it. Paths are relative to the app folder (`prototype/tessera_core/`); tests are in
its `tests/` folder, and `tests/test_docs_references.py` fails if one cited here is renamed or deleted.

## Components and their contracts

| Boundary | Contract | Validation | Test |
|---|---|---|---|
| **Screen ↔ API** (`frontend/` ↔ `api/`) | JSON over HTTP; every request and response is a typed model (`api/models.py` and the routers' own models); the frontend's types are generated from the API's schema (`frontend/src/api/schema.d.ts`, `npm run generate:api`) | Pydantic on every request (HTTP 422 with the field); the generated types checked against the API | `test_api_contract.py::test_the_frontend_types_match_the_api` |
| **API ↔ AI provider** (`agent/llm.py`) | One chat call in, one JSON object out; 90 s timeout, at most 4,000 tokens per answer; every call recorded in `llm_call` (text sent, tokens, cost, time, error) | Non-JSON answers refused (`parse_json`); temporary errors retried twice, a bad key never | `test_failures.py::test_F2_ai_unreadable_answer_is_handled_like_a_failure`, `::test_F3_rate_limit_is_retried_but_a_bad_key_is_not` |
| **AI answer → rules** (`agent/extract.py`, `core/input_check.py`) | Proposals in Tessera's rule vocabulary (type, hard/soft, parameters), or questions; never a status | Known type, professor, course and parameters; one repair round, then rejected and listed; every proposal stored as pending | `test_agent.py::test_bad_output_gets_one_repair_round`, `::test_still_bad_after_repair_is_rejected_not_used` |
| **Rules → solver** (`core/solve.py`, `core/translate.py`) | The term and the approved rules in; a result out with a status: `INVALID_INPUT`, `SOLVED`, `SOLVED_TIME_LIMIT`, `NO_SOLUTION` (with the smallest conflicting set), `PREFERENCES_CLASH`, `UNKNOWN` | Input check before solving: nothing malformed is solved | `test_core.py::test_bad_input_is_rejected_before_solving` |
| **Timetable → checker** (`core/checker.py`) | Re-checks every hard rule on the result, sharing no code with the solver | The approval step requires a passing check | `test_core.py::test_checker_catches_a_bad_timetable`; `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` |
| **Assistant tools** (`api/tools.py`) | Three kinds: *read* answers at once; *edit* is a proposal applied only when a person ticks it and presses Apply (all ticked or none); *run* makes a draft timetable only | Each edit dry-runs on a copy first, and again on Apply | `test_assistant.py::test_all_or_nothing`, `::test_solve_makes_only_a_draft` |
| **Attached documents** (`core/doc_reader.py`) | PDF, Word, PowerPoint, Excel, CSV, text, e-mail, HTML turned into text by code; at most 10 MB read, 40,000 characters kept | Unreadable files refused with the reason before anything reaches the AI | `test_documents_chat.py::test_unreadable_files_get_a_plain_reason` |
| **Department files → database** (`db/readers/`, `api/upload.py`) | Preview first (writes nothing), then save in one transaction with one change-log row | Columns and values checked before saving; files stored under an id, never their name | `test_db_faculty.py::test_missing_column_refuses_the_file`; `test_db_documents.py::test_path_in_name_cannot_escape` |
| **Approved timetable → Excel** (`core/export_xlsx.py`) | One row per meeting of the approved version, plus the grid and legend | Only a saved version is exported | `test_export_xlsx.py::test_full_schedule_offerings_grid_and_legend` |

The whole route through these boundaries (note read by the AI, approved, solved, checked, approved, exported) is
one test: `test_user_route.py::test_the_users_route_from_notes_to_an_approved_exported_timetable`.

## Errors: what the user sees and how they recover

| Error | HTTP | What the user sees | How they recover | Test |
|---|---|---|---|---|
| Malformed request (a missing field, a bad value) | 422 | The field and the reason | Correct the input | `test_documents_chat.py::test_attach_errors_and_chat_validation` |
| AI down, bad key, or an unreadable answer | 503 | "The language model … You can still add rules by hand and solve." | Add rules by hand; solving, checking and explanations keep working | `test_api.py::test_llm_down_still_solves_and_explains_without_it` |
| Another tab saved the term first | 409 | "Your last change was not saved" with a Reload button | Reload, redo the change; the other person's change is kept | `test_db_workspace.py::test_second_tab_with_an_old_version_gets_409_and_nothing_changes` |
| The page shows another term than the one now current | 409 | The page is marked stale | Reload | `test_db_workspace.py::test_a_page_showing_another_term_cannot_write_into_the_current_one` |
| Term switched while a solve runs | 422 | The switch is refused | Switch after the solve ends | `test_db_workspace.py::test_term_cannot_switch_while_solving` |
| No timetable exists | 200, `NO_SOLUTION` | The smallest set of conflicting rules and fixes the solver has proven | Pick a proven fix, or change a rule; previous drafts are kept | `test_api.py::test_proven_reassignment_fixes_and_resolves` |
| Time limit reached with no timetable | 200, `UNKNOWN` | "Try a longer limit" | A longer limit, or Use the last good draft | `test_failures.py::test_F10_solver_time_out_is_shown_and_the_last_good_timetable_can_be_restored` |
| Approving a timetable the checker failed | 422 | The checker's problems | Solve again and approve a timetable that passes | `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` |
| A wrong department file, or an import failing halfway | 422 | The column or row named | Fix the file and import again; nothing was half-written | `test_db_logs.py::test_failed_import_leaves_only_the_failed_status` |

Every failure, with its final state, is in [`failure-matrix.md`](failure-matrix.md).

## State and memory: what is kept, where, and for how long

| State | Where | Scope and lifetime | Who can change it | Test |
|---|---|---|---|---|
| A term's working copy (offering, rules, notes, cards, drafts, the assistant chat) | `workspace` table, one entry per term, with a version number | Until changed; every write names the version it read (`X-Workspace-Version`) | The screens and Apply, through `db/store.py` | `test_db_workspace.py::test_second_tab_with_an_old_version_gets_409_and_nothing_changes` |
| Saved and approved timetables | `schedule_version` tables | Drafts until approved; an approved version is frozen by database triggers | Approve (a person), only after a passing check | `test_db_schedules.py::test_approve_freezes_and_keeps_old_approved` |
| Change log and AI call records | `change_log`, `llm_call` | Add-only, kept for good | Nobody: updates and deletes are refused | `test_db_logs.py::test_log_rows_cannot_be_edited_or_deleted`, `::test_llm_rows_are_add_only` |
| The AI's memory when reading notes | None | Each reading is one call with the notes and the term; nothing carries over | - | `test_agent.py::test_bad_output_gets_one_repair_round` |
| The assistant's memory | The chat in the term's working copy | The last 6 turns and their attached documents (60,000 characters per turn, newest first) are sent with each message | A new chat clears it | `test_documents_chat.py::test_follow_up_still_sees_the_document_and_more_rounds_are_allowed`, `::test_remove_before_sending_only_and_new_chat_clears` |
| A failed solve | The working copy | The result is shown; the last good timetable stays in Saved drafts | - | `test_db_drafts.py::test_a_failed_solve_stays_in_the_entry` |
| The AI provider key | `.env` on the server | Never in any answer to the browser | - | `test_threats.py::test_T6_the_api_key_appears_in_no_response` |

## Tested at the real interface

- **A malformed AI answer** at the real API: one repair round, then rejected and shown, never stored (failure matrix
  F1, F2).
- **Stale state** at the real API and in a real browser: a second tab's save is refused with Reload (F11;
  `eval/ui_check.py`, `reports/ui/stale-tab.png`).
- **A broken contract between the screen and the API**: the generated frontend types are checked against the API on
  every pull request. The check found a real drift: `/api/upload/detect` (PR #40) was missing from the frontend's
  types, so the screen called it unchecked (error analysis, E11).

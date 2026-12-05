# Testing: how a broken contract is caught

Every pull request runs the full backend suite and the frontend checks in CI (`.github/workflows/ci.yml`, jobs
`backend` and `frontend`); a red check blocks the merge. Tests use invented data and a fake AI: no key, no cost.
Tests cited here are in `prototype/tessera_core/tests/`; `tests/test_docs_references.py` fails if one is renamed
or deleted.

Run them from `prototype/tessera_core/`: `python -m pytest -q tests`.

## The user's route, end to end

`test_user_route.py::test_the_users_route_from_notes_to_an_approved_exported_timetable` follows the scheduler
through the whole task at the real API, checking each step before the next:

1. the term is entered and solves (checker passes);
2. a professor's note ("p can only come Tuesdays and Thursdays") is read by the AI; the proposal arrives pending
   and solving ignores it;
3. the scheduler approves it;
4. solving uses the approved rule, the independent checker passes, and p now teaches only on TR;
5. the timetable is saved as a draft that passed the check, and the scheduler approves it;
6. the export of that approved version has one row per meeting, with p's rows on T,R.

Any change that breaks a step of the route fails this test, so valid workflows are shown to still complete after
every change.

## Demonstrations: a targeted test catching a broken contract

| Contract | How it was broken | What caught it | Result after the fix |
|---|---|---|---|
| An approved rule is respected by the solver | Deliberately, on 2026-12-05: `instructor_days` in `core/translate.py` made to return `True` (rule ignored) | `test_user_route.py::test_the_users_route_from_notes_to_an_approved_exported_timetable` failed at step 4: the solver still said SOLVED, but the independent checker found the broken rule (`check passed` false) | Code restored; the test passes |
| A timetable the checker failed cannot be approved | A real bug (E1): approval ignored the checker | `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` fails on the old code (approved, HTTP 200) | Refused with the reason (HTTP 422); the test passes |
| Soft-only rules stay soft | A real bug (E8): "every preference as hard" also hardened two soft-only rules | `test_failures.py::test_F_found_preferences_first_keeps_soft_only_defaults_soft` fails on the old code (INVALID_INPUT) | The test passes |
| The frontend's types match the API | A real drift: PR #40 added `/api/upload/detect` without regenerating `frontend/src/api/schema.d.ts` | `test_api_contract.py::test_the_frontend_types_match_the_api` fails on the old types, naming the endpoint (E11) | Types regenerated; the test passes |
| The evidence documents cite tests that exist | A real change: PR #32 deleted tests the failure matrix and threat model cited | `test_docs_references.py::test_every_test_cited_in_the_evidence_documents_exists` failed on the first run after PR #32, naming the 5 citations | The rows rewritten (E9); the test passes |

## Valid workflows after real changes

Between 2026-12-04 and 2026-12-05 the evaluation branch was rebased onto eight merged pull requests (#26 and
#32 to #38: name masking removed, lecture blocks, A/B compare changes, unticked proposals). After each rebase the
full suite was rerun; the only failures were the citations above and two tests that assumed name masking, fixed in
the same branch. The last run: 557 passed, 2 skipped (before the user-route test was added).

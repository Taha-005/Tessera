# Agent design: what the AI decides, what code checks, what people approve

Tessera uses an AI model for one kind of decision: **reading what people write** (professors' constraints, notes on
professor cards, chat requests) and turning it into typed rule proposals. Everything after that, placing sections,
checking the timetable, and deciding what is official, is done by deterministic code or by a person.

Tests cited here are in `prototype/tessera_core/tests/`; `tests/test_docs_references.py` fails if one is renamed or
deleted.

## The decision the agent makes

A professor writes, in their own words, when they can or will not teach. The agent reads the note and proposes the
rules it contains, in Tessera's rule vocabulary, for example:

> "Please keep Takeda off Mondays and Fridays; Tue/Thu works best for her."
> → `instructor_days`, hard, Takeda, allowed patterns `TR`

When a note is unclear (a surname shared by two professors, a request that was later withdrawn), the agent asks a
question instead of guessing. It makes two other decisions of the same kind: it reads professor cards
(`agent/cards_read.py`), and when no timetable exists it explains why in plain words and picks one fix from the
options the solver has already proven to work (`agent/explain.py`).

## Why rules alone struggle

- **The constraints are not written anywhere.** In the department's current process the schedulers know each
  professor's preferences (comes early, comes late, MWF only), but nothing records them. They reach Tessera as
  notes in natural language. The current workflow, and how much changes from one year to the next:
  [`docs/evidence/current-workflow.md`](evidence/current-workflow.md).
- **They change every term and arrive in any wording.** After the first draft goes out, professors answer with new
  constraints ("this term, MWF only"). The same rule is written many ways: by naming the days, by excluding them
  ("not MWF"), with a reason attached, or as a correction of an earlier request.
- **Measured:** a parser of hand-written patterns, no AI (`eval/simple_parser.py`), gets **18 of 20** notes right
  on the cases it was written alongside, but only **3 of 15** on fresh notes written after it was frozen
  (`eval/notes_cases_fresh.json`). It misses days said by exclusion, times in words, two preferences in one
  sentence, and retracted requests. Results: `reports/agent-eval-parser.json`, `reports/agent-eval-parser-fresh.json`.
  The real AI, in a separate evaluation on 13 other invented notes, proposed exactly the expected rules for 13 of
  13 on the latest recorded version (`prototype/tessera_core/eval/RESULTS.md`; an earlier version dropped a note's
  condition, "unless there are more sections than the slots", and was fixed). Those are not the parser's notes, so
  the two scores are not yet a like-for-like comparison: the AI's score on the same 15 fresh notes is measured with
  `eval/agent_eval.py` and is added here when that run is made.

## Who decides what

| Who | Decides | Where | Test that holds it |
|---|---|---|---|
| **AI (agent)** | Which rules a note contains, or which question to ask | `agent/extract.py` | `test_agent.py::test_questions_pass_through` |
| | Which fields a professor card's notes imply | `agent/cards_read.py` | `test_threats.py::test_T2_injected_card_notes_stay_pending_until_a_person_approves` |
| | How to explain a failed solve, and which proven fix to suggest | `agent/explain.py` | `test_agent.py::test_explainer_cannot_pick_an_id_the_solver_did_not_offer` |
| | Which edits to propose in the assistant chat | `agent/assistant.py` | `test_threats.py::test_T3_a_compromised_assistant_can_only_propose_nothing_changes_without_a_person` |
| **Deterministic code** | Whether a proposal is valid (known rule type, professor, course, parameters); one repair round, then rejected | `core/input_check.py`, `agent/extract.py` | `test_agent.py::test_still_bad_after_repair_is_rejected_not_used` |
| | Where every section goes and who teaches it, or proof that no timetable exists, with the smallest conflicting set of rules | `core/solve.py`, `core/translate.py` (CP-SAT) | `test_api.py::test_approved_rule_is_enforced` |
| | Whether the timetable breaks a hard rule, re-checked by code that shares nothing with the solver | `core/checker.py` | `test_core.py::test_checker_catches_a_bad_timetable` |
| **A person** | Which proposed rules are approved; only approved rules reach the solver | Rules tab | `test_api.py::test_agent_proposals_are_pending_and_not_solved` |
| | Which assistant edits are applied | Assistant panel, Apply | `test_threats.py::test_T3_a_person_can_still_apply_a_legitimate_proposal` |
| | Which timetable becomes official; only one the checker passed can be approved | Timetable tab, Approve | `test_failures.py::test_F8_hard_a_timetable_the_checker_failed_can_never_be_approved` |

## Why the boundary is here

- **The AI never places a section.** Placing about 200 sections without clashes is a combinatorial problem with a
  checkable answer. The solver either finds a timetable that respects every hard rule or proves that none exists and
  names the smallest set of conflicting rules; a language model can do neither reliably, and its timetable could
  not be trusted without the same checks. On the held-out terms the solver leaves 0 overlapping pairs of required
  sections, against 57 (Spring 2026-27) and 34 (Fall 2026-27) in the department's own timetables
  (`reports/evaluation-results.md`).
- **The AI only proposes fixes the solver has proven.** When there is no solution, the options come from the
  solver; the AI explains them and picks one, and any other suggestion is thrown away.
- **A person approves every rule.** A reading can be valid in form but wrong in meaning (the right professor, the
  wrong days). No code can detect that, so every proposal stays pending, shown next to the note it came from,
  until a person approves it (`docs/failure-matrix.md`, F6). Approving is one click per rule; a wrong hard rule
  would shape the whole timetable.
- **Nothing the AI writes can approve anything.** Notes and chat text are untrusted: the tests assume the AI has
  been taken over by injected text and check that it still cannot approve rules, cards, edits or timetables
  (`docs/threat-model.md`, T1-T3).
- **Without the AI, Tessera still works.** If the AI service is down, rules are added by hand and solving and
  checking are unchanged (`test_api.py::test_llm_down_still_solves_and_explains_without_it`).

## A decision that changed the outcome

Added after the end-of-project AI run: one note traced from the AI's reading, through the person's approval, to the
timetable before and after.

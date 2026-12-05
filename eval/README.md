# Evaluation

Tessera is tested on real terms and compared with the timetable the department actually made for those terms,
using **the same scoring code for both**. Two development terms show how Tessera does on the terms it was built
with; one final case, declared before any run on it, is kept for a single run at the end.

## Cases

### Development terms: Fall and Spring 2026-27

- **Held out of the history baseline:** professor preferences and who-can-teach (`card_baseline.json`) come from
  Fall 2024-25 to Spring 2025-26 only, and the harness refuses a baseline that did not hold the term out.
- **Not untouched:** Spring 2026-27 has been the team's working data since PR #15; two fixes (below) were made
  after seeing results on these terms; development went on after the runs. Their results
  (`reports/evaluation-results.md`) are therefore **development results**.
- Chosen because they are the two most recent terms and the department's timetables for both are final.

### Final case: Spring 2025-26 (declared 2026-12-04, before any run on it)

- **Why this term:** the most recent term never used as a target: never solved, scored or compared, and no rule
  was changed because of it. The department's final timetable exists, and it is the same season as the main
  development term, so the results can be read side by side.
- **What it has been used for:** as an input only, as part of the history baseline for the development runs, and
  as "last year's term" for the Spring 2026-27 full task. Stated here so a reader can judge it.
- **How it is protected:**
  1. It is not a target during development: nobody solves, scores or compares it, or changes a rule because of
     its timetable (agreed by the team on 2026-12-04).
  2. The harness refuses it without `--final`; `--final` needs a committed version, with no uncommitted changes;
     every run's baseline must use only terms earlier than the one scored (for this case: Fall 2024-25, Spring
     2024-25, Fall 2025-26), and the harness refuses any other. The file with real names must be written outside
     the repository. `prototype/tessera_core/tests/test_eval_guards.py` checks every one of these refusals in CI.
  3. It is run once, at the end, on the final version. Any fix a person applies is recorded and reported, and the
     result is reported as it comes, accepted or not.
- **Inputs:** the term's timetable, Spring 2024-25 as last year's term, the department's planning workbook for
  Spring 2025-26 (projections; requested from the department), and the baseline from the three earlier terms.

## Other evaluation in the repository: notes read by the real AI

`prototype/tessera_core/eval/notes_eval.py` runs the real AI (a few cents) on department-style notes about an
invented term and scores each note: right when the agent proposes exactly the expected rules and asks no
question. Its results, by version, are in
[`prototype/tessera_core/eval/RESULTS.md`](../prototype/tessera_core/eval/RESULTS.md) (13/13 on the latest recorded
version). `eval/agent_eval.py` here is different: it runs notes through the app itself, records cost and traces,
and compares the AI with the no-AI parser on the same cases. The two folders are merged when the app moves to the
repository root.

## Data and where it comes from

| Input | Source | In the repository? |
|---|---|---|
| A term as offered (sections, times, lecturers), one CSV per term | AUB's public class search (Banner), subject EECE, retrieved 2026-11-14 by Mohamad El Ajouz. For every term the number of sections extracted equals the total the site reports | No (kept locally) |
| Last year's same term (structure, who taught) | As above | No |
| Projections, core plan per cohort, other departments' demand | The department's planning workbook for the term (for Spring 2026-27: sent to the team on 2026-12-01) | No |
| Professor preferences and who-can-teach | `card_baseline.json`, built by `scripts/history.py` then `scripts/profiles.py` (in the app folder) from earlier terms only | No |

Terms available: Fall and Spring from 2024-25 to 2026-27. Summer terms are left out: Tessera plans fall and
spring. Only totals go into `reports/` (no section ids); each report records the commit, a fingerprint (sha256)
of every input file, the seeds, time limits and the exact command.

## The two tasks

- **times:** the department's own sections and lecturers are kept; Tessera only chooses the times. This
  isolates the scheduling, and is a like-for-like comparison with the department's timetable.
- **full:** the term is planned as Tessera would plan it: last year's same term gives the structure, the
  projections give the section counts, and history gives who can teach; Tessera chooses lecturers and times.
  The department's timetable has different sections here, so it is a reference, not a like-for-like score.

Each runs in two solve modes (`students`: students first; `students_profs`: students, then professors) with
three seeds, at a 120 s time limit. A separate run varies the time limit (15, 30, 60, 120, 240 s).

## Fixes a person applies (both recorded in every report)

1. **Graduate labs.** The department's default "labs end by 18:15" makes graduate labs (e.g. EECE 661, 17:00-19:45)
   impossible. The rule is limited to courses below 500, like the lecture rule. Applied to **both** timetables
   before scoring, so the department is not penalised for a rule it never meant for graduate labs.
2. **EECE 433's lab (full task only).** Last year's structure keeps each lab's start times; EECE 433's lab ran
   16:00-18:45, which breaks the same default. Tessera reports the default as the whole conflict; the fix gives
   that lab its usual start times back, as a person would on the Courses tab.

## Operating constraints

Tessera runs on a staff member's laptop, used by people who have other work. What limits it, and how each limit is
measured:

| Constraint | Why it matters | Measured by | Where |
|---|---|---|---|
| **Re-solve time** | After each round of professor answers, staff solve again and wait; the process runs 2-3 months with several rounds | Seconds per solve; result quality at time limits from 15 to 240 s | `reports/evaluation-results.md` (time-limit table) |
| **AI cost** | Every note reading is a paid call to the AI provider, and a term has many notes and re-readings | Cost per correctly read note, with wrong readings and failed calls included | `reports/agent-eval*.json`, after the AI run |
| **AI latency and reliability** | Staff wait for each reading; the provider can be slow or down | Seconds per reading, failed calls and retries; the app keeps working without the AI | Same files; failure matrix F2, F3 |
| **One machine** | No server: timings depend on the laptop | System, processor, cores and solver threads, recorded in every results file | Provenance table of each results report |

Every results file also records the commit, the seeds, the time limits and a fingerprint of each input. The runs of
2026-12-04 did not yet record the machine; later runs do, and timing runs are made on a team laptop.

## Fair comparison: what differs between Tessera and the department

| Difference | Favours | How it is handled |
|---|---|---|
| **Information.** The department knew each professor's actual constraints for the term; Tessera has only preferences inferred from earlier terms | Department | Not corrected; Tessera is scored on what it could know. With real professor notes it would know more |
| **What is scored.** Preferences met and overlapping section pairs are what Tessera optimises; the department never saw the inferred preference list, and it accepts some conflicts on purpose | Tessera | Hard rules and the acceptance test weigh most; "cohorts clash-free" is reported beside the overlaps (12/12 for both on every term); preferences are read as a trade-off, not a failure |
| **Rules.** The same department defaults apply to both; the graduate-lab fix is applied to both | Neither | The department's Fall 2026-27 checker FAIL is only on "labs end by 18:15", a default its own timetable does not follow; reported, not hidden |
| **Time and tools.** Tessera: 120 s per solve on one machine, 3 seeds. The department: 2-3 months of staff time, with direct contact with professors | Department in time, Tessera in computing | The time limit is varied (15 to 240 s) to show the result does not depend on a large budget |
| **Sections (full task).** Tessera plans its own sections from the projections, so they differ from the department's | - | The department row is a reference there; like-for-like claims come only from the times task |
| **Case selection.** Two development terms from one year, one final case | - | Stated as a limit; 3 seeds per setting; the final case comes from a different year |

## Scoring (same functions for both timetables)

- **Hard rules:** the independent checker (`core/checker.py`).
- **Cohorts:** `core/planning.cohort_report`: whether each cohort (program and year) still has a clash-free
  combination of its required courses, how many section pairs overlap, and how many students are expected to be
  caught in a clash.
- **Preferences:** the history baseline's preferences, judged by the solver's own definitions.
- **Department rules:** lectures after 17:00, EECE 210 lecture end times, the MWF/TR split.

## Acceptance test (what "a usable timetable" means)

A timetable is **accepted** when all of these hold:

1. the checker passes (0 hard-rule violations);
2. every cohort has a clash-free combination of its required courses;
3. every section has a lecturer;
4. no undergraduate lecture ends after 17:00, and EECE 210 lectures end by 12:00.

It goes to **review** (usable, but a person checks the trade-off) when it is accepted but meets fewer
preferences than the department's timetable, or leaves more students in a clash. Preferences are compared as a
share, because the full task can have a different number of them.

**Why this threshold:** the department's own timetable for the same term is the result its staff already accept
and publish, so it is the bar a person would use. A run at least as good on both counts can be accepted as it is;
a run worse on either is not wrong, but trades something the department valued, and a person should decide.
Every run's verdict and its reason are in the **Verdict** column of `reports/evaluation-results.md`.

**Why these:** a clash in a cohort's required courses means students cannot register for a course they need
that term, which can delay graduation; a double-booked lecturer or room is found only after publication and
forces a change once students have registered. Those are the costly errors; preferences are a trade-off a
person decides.

**What the user does with each verdict, and where the app shows it:**

| Verdict | When | What the scheduler does | Where the app shows the facts |
|---|---|---|---|
| **Accept** | Passes the acceptance test, and is at least as good as the department's timetable on preferences met and on students expected in a clash | Approve it and send it out as the draft | Solve tab, A/B comparison: "students without a clash-free week" (0), department rules broken (none), preferences met, checker PASS |
| **Review** | Passes the acceptance test, but meets a smaller share of preferences, or leaves more students expected in a clash, than the department's timetable | Look at the trade-off before approving: which preferences are not met (B's "not met" list), which cohorts have conflicting pairs; relax a preference or approve as it is | Same comparison: "Preferences met", "Conflicts per cohort". The app counts conflicting pairs; the expected number of students in a clash is computed in the evaluation |
| **Reject** | Fails the acceptance test: no timetable (`NO_SOLUTION`, or the time limit reached with none), a hard rule broken, a cohort with no clash-free week, or a section with no lecturer | Do not use it. No timetable: read the conflicting rules and apply one of the proven fixes, or give a longer limit. A checker FAIL cannot be approved: the app refuses it (`docs/failure-matrix.md`, F8, F10) | The conflict report; "checker FAIL" with the problems; "no teacher" in the timetable |

**What an incorrect or incomplete result costs if it slips through:** a hard-rule break (a lecturer in two places)
is found after publication and forces a change once students have registered; a cohort with no clash-free week
means some students cannot take a required course that term; a section with no lecturer cannot run. A run
in review is not wrong: it trades preferences or clashes against the department's own result, which only a person
can weigh.

The rule above is applied by code, not by hand: `eval/summarize.py` writes each run's verdict and reason, and
`prototype/tessera_core/tests/test_acceptance_rule.py` checks it, including that preferences are compared as a
share and that a run failing any acceptance condition is rejected whatever its preferences. From 2026-12-05 the
results files also record the app's own headline, students without a clash-free week, so the final runs report it
beside the overlapping pairs and students expected in a clash.

## Operating constraints and how each is measured

| Constraint | Why it matters | Measured by | Where |
|---|---|---|---|
| **Re-solve time** | After each round of professor answers the timetable is solved again, and the rounds go on until registration; staff wait for each solve | Seconds per solve; the time-limit test (15 to 240 s) | `reports/evaluation-results.md`: the Seconds column and the time-limit table |
| **AI cost** | Every note read and every repair round is a paid call to the AI provider | Cost per correct note, counting every call: wrong readings and failed calls included (`eval/agent_eval.py`) | `reports/agent-eval*.json`, after the AI run |
| **AI latency** | Staff wait while notes are read | Seconds per note, mean and slowest | As above |
| **One laptop, no server** | The department runs Tessera on a staff computer | The machine is recorded in every results file: system, processor, cores, solver threads, versions | The Provenance table of `reports/evaluation-results.md` |
| **AI reliability** | The provider can be down or answer badly | Failed calls counted; without the AI, rules are added by hand and solving is unchanged | `docs/failure-matrix.md` (F2, F3); `failed_calls` in the AI results |

Every number is reported with its conditions: the commit, the machine, the seeds and the time limit.

## Run it

```bash
python eval/harness.py --term-label "Spring 2026-27" --season spring \
  --target <spring_2026-27.csv> --previous <spring_2025-26.csv> --workbook <planning_workbook.xlsx> \
  --baseline <card_baseline.json> --limits 120 \
  --private-out <outside the repo>/spring.json --public-out reports/eval-spring-2026-27.json
```

`--private-out` must be outside the repository (it holds real names); the harness refuses otherwise.
The final case is run once, with `--final` added, on a committed version.

Building the history baseline for a term (from the app folder; the outputs hold real names, so write them outside
the repository). The fourth argument lists the terms left out; for the final case, Spring 2025-26 and every later
term:

```bash
python scripts/history.py <registrar_all_terms.csv> <department_sheets.xlsx> <outside>/history.json \
  "Spring 2025-26,Fall 2026-27,Spring 2026-27"
python scripts/profiles.py <outside>/history.json <outside>/profiles.xlsx <outside>/card_baseline.json
```

### The AI run (once, at the end, on the final version)

`eval/agent_eval.py` reads each note through the app (the real prompt, input check, repair round and pending rules)
and grades it against a hand-written answer key: right when the proposed rules are exactly the expected ones and a
question is asked only where one is expected. The same cases go through the no-AI parser, so the two designs are
compared on the same notes. It needs `OPENROUTER_API_KEY` (in `prototype/tessera_core/.env`) and costs a few cents.
All notes are invented, so the outputs may be committed. From the repository root:

```bash
python eval/agent_eval.py --cases eval/notes_cases_fresh.json --out reports/agent-eval-fresh.json --traces reports/traces
python eval/agent_eval.py --out reports/agent-eval.json --traces reports/traces
```

The first file is the 15 fresh notes, written after the parser was frozen: the like-for-like comparison. The second
is the 20 original notes; a fault found in their traces is fixed and rerun there, so the fresh notes stay untouched.
Each run writes one trace of a right reading and one of a wrong one: what was sent to the AI and its reply, what
the input check rejected, the pending rules, and the professor's week before and after a person approves the rules
(`trace-right-<case>.json`, `trace-wrong-<case>.json`). `tests/test_agent_eval.py` checks the grading and the trace
with a scripted AI before the paid run; `--fake-ai` runs the whole path with an AI that proposes nothing.

# Evaluation

Tessera is tested on **real terms it has never seen**, and compared with the timetable the department actually
made for those terms, using **the same scoring code for both**.

## Held-out terms (declared before running)

- **Fall 2026-27 and Spring 2026-27** are held out. Nothing learned from them is used: the history baseline
  (`card_baseline.json`, professor preferences and who-can-teach) is rebuilt from **Fall 2024-25 to Spring
  2025-26 only**, and the harness refuses to run if the baseline did not hold the term out.
- They are the two most recent terms: the closest to how Tessera will be used next, and the department's
  timetables for both are final, so they are a fair reference.

## Data and where it comes from

| Input | Source | In the repository? |
|---|---|---|
| The held-out term as offered (sections, times, lecturers) | AUB registrar export (public course schedule), EECE, one CSV per term | No (real names, kept locally) |
| Last year's same term (structure, who taught) | Registrar export, as above | No |
| Projections, core plan per cohort, other departments' demand | The department's planning workbook for 202720 (sent to the team on 2026-12-01) | No |
| Professor preferences and who-can-teach | `card_baseline.json`, built by `history.py` / `profiles.py` from the four earlier terms | No (real names) |

Only totals go into `reports/` (no names, no section ids); each report records the commit, a fingerprint
(sha256) of every input file, the seeds, time limits and the exact command.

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

## Run it

```bash
python eval/harness.py --term-label "Spring 2026-27" --season spring \
  --target <spring_2026-27.csv> --previous <spring_2025-26.csv> --workbook <planning_workbook.xlsx> \
  --baseline <card_baseline.json> --limits 120 \
  --private-out <outside the repo>/spring.json --public-out reports/eval-spring-2026-27.json
```

`--private-out` must be outside the repository (it holds real names); the harness refuses otherwise.

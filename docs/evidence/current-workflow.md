# The department's scheduling workflow today

How the EECE department builds a term's timetable before Tessera, where the time goes, and why the problem comes
back every term. The workflow was described by Taha Fayed and confirmed by the department's head scheduler; the
six department rules Tessera seeds by default come from a meeting with her (PR #15). The figures are computed from
the department's offerings and planning workbook, which stay local (see "Sources").

## Who does it

| Who | Role | Time |
|---|---|---|
| Head scheduler | Builds the timetable; a main part of her job | **At least 2 months per term** |
| Two staff members | Support her, alongside their other duties | Part of the same period |
| Professors | Receive each draft; accept it or send new constraints | Every round |
| Students, in 12 cohorts (program CSE, CCE or ECE, years E1 to E4) | Need their required courses without a clash | At registration |

It happens twice a year, for Fall and for Spring. Summer terms are small and mostly untimed (39 and 40 sections in
2024-25 and 2025-26) and are not part of this workflow.

## The steps

1. **Start, 2 to 3 months before registration.** The timetable keeps changing until registration opens.
2. **Projections.** Estimate how many students each cohort will have (the planning workbook's Projection sheet).
3. **Sections.** Work out how many sections each cohort's core courses need.
4. **Hand-built draft.** Build a clash-free draft by hand, with core EECE courses mostly between 8:00 and 12:00
   (exceptions for professors' preferences). Preferences (comes early, comes late, MWF only) are known to the
   schedulers but are not written down anywhere.
5. **Professors reply.** The draft goes to the professors. Some accept; others send new constraints, for example
   "MWF only this term".
6. **Rebuild.** The draft is rebuilt by hand and sent out again. Steps 5 and 6 repeat, round after round, until
   registration.

**Outcome.** A timetable that is fully clash-free and meets every professor's constraints is usually not reached,
so some conflicts are accepted.

## Delay, cost and risk

- **Delay:** every round of professor replies means a rebuild by hand, and the rounds run until registration.
- **Cost:** at least 2 months of the head scheduler's time per term, twice a year, plus the two staff members'
  time. This is the time Tessera aims to free. No hours-per-week figure is available.
- **Risk:** preferences live only in the schedulers' heads, so nothing can check a draft against them and they
  cannot be handed over. Conflicts that are accepted reach students at registration.

## One term traced through the workflow: Fall 2026-27

| Step | What the records show |
|---|---|
| 2. Projections | The department's planning workbook (Projection sheet) projected 1,028 EECE students for Fall 2026-27: CSE 245, CCE 555, ECE 228. Registration so far: 1,006 (CSE 234, CCE 517, ECE 255). The largest gap is one cohort, ECE first year: 52 projected, 73 registered (+40%) |
| 3. Sections | The term as offered: 179 taught sections in 69 courses, graduate courses included (lectures, labs and multiple-session sections) |
| 4-6. The final timetable | Every cohort still has a clash-free combination of its required courses (12 of 12), but 34 pairs of required sections overlap, and about 74 students are expected to be caught in a clash. 5 undergraduate labs end at 18:45, after the department's own "labs end by 18:15" default (`docs/error-analysis.md`, E3) |

The last row is the department's own timetable scored by Tessera's code (`reports/evaluation-results.md`, recorded
2026-12-04, before the conflict counting changed in PRs #38 and #39; it is rerun on the final code).

## Why it comes back every term

Every input changes from one term to the next, so last term's timetable cannot be reused:

- **Projections change**, and so do the sections each cohort needs. The projections are estimates, and
  registration differs from them (above).
- **Professors' preferences and availability change.** They are not written down, and professors send new
  constraints for the term ("MWF only this term").
- **The offering changes:** electives rotate, and the lecturer of a course changes.

The department's own offerings for the same season, one year apart, show the size of the change:

| | Fall 2024-25 to Fall 2025-26 | Fall 2025-26 to Fall 2026-27 |
|---|---|---|
| Taught sections | 129 → 163 | 163 → 179 |
| Courses offered | 55 → 68 (27 new, 14 dropped) | 68 → 69 (15 new, 14 dropped) |
| Courses offered in both years with a different number of sections | 17 of 41 | 16 of 54 |
| Courses offered in both years with a different lecturer | 14 of 41 | 11 of 54 |
| Sections (same course and section number) at different times | 56 of 99 (57%) | 81 of 135 (60%) |
| Lecturers teaching in both years on a different set of days | 29 of 38 | 28 of 44 |

Each year more than half of the sections that existed the year before were moved, so each term the timetable is
rebuilt rather than copied. The last row also changes when a lecturer teaches different courses, so it shows how
much the timetable changes, not how much preferences change alone.

Spring is left out of this table on purpose: every year-on-year Spring comparison uses Spring 2025-26, which is
the final evaluation case and is kept out of any comparison until the final run (`eval/README.md`, "Final case").

## Sources

- The offerings: AUB's public class search (Banner), subject EECE, one CSV per term (`eval/README.md`, "Data and
  where it comes from"). Not committed. The table above is the output of
  `python eval/offering_changes.py <eece_fall_2024-25.csv> <eece_fall_2025-26.csv> <eece_fall_2026-27.csv>`
  (counts only; no names or section ids).
- The projections: the department's planning workbook for Spring 2026-27 (term 202720), sent to the team on
  2026-12-01, Projection sheet (Fall 2026-27's projection beside its registration so far). Not committed; only the totals above are quoted.
- The timetable scores: [`reports/evaluation-results.md`](../../reports/evaluation-results.md).
- Summer section counts: the registrar import of 2026-12-03 (local data-foundation report).

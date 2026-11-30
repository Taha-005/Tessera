# Tessera: release 2 spec (agreed 2026-11-29)

Two parts, in this order. Part A changes the core so it can represent the real EECE term; Part B changes
the offering screen so the department enters a term in minutes. Everything else in SPEC.md still holds
(safety rules, tests stay green, key never printed, ask instead of assuming).

## Real data (in `data/real/`, gitignored, NEVER commit or push it; the repo is public)

- `eece_fall_2026-27.csv`, `eece_spring_2026-27.csv`: registrar exports, one row per meeting
  (`crn, course, section, schedule_type, instructors, primary_instructor, days, start, end, building, room`).
- `EECE_Faculty.xlsx`: 40 faculty with rank.

What the data shows (Fall 2026-27; Spring is similar):
- 72 courses with a time, 182 sections, 51 teaching instructors. 32 more "courses" have no time
  (thesis, exams, projects): skip them.
- 56 of 72 courses are taught by ONE person; 53 have only 1-2 sections. ~15 courses (210, 230, 231,
  310L, 320, 330...) split sections between several people.
- 35% of sections have 2-3 meetings (e.g. EECE 230 = MWF lecture + one 1h50 lab; EECE 210 = lecture +
  evening recitation; EECE 330 = TR lecture + one 2h45 lab).
- 17 courses share one lecture between several sections (EECE 330 sections 1-3 share a TR lecture,
  each has its own lab).
- 24 cross-listed pairs always meet together (4xx/6xx, 503x/798x, e.g. EECE 440 / 640, 503P / 798S).
- Fall and Spring offer different courses, so a new term starts from the SAME term last year.

## Part A: core extension (do first)

Today a section is ONE meeting. Extend the model so that:
1. A course has a **structure**: a list of components (e.g. lecture MWF 50 min + lab 1 x 165 min),
   each with its allowed slot kind(s).
2. A component is either **per section** (each section has its own, e.g. labs) or **shared** by a group
   of sections (one lecture for sections 1-3).
3. A section = all the meetings it attends. Its meetings must not overlap each other.
4. **Cross-listed** courses (co-scheduled) are one set of meetings used by both course codes.
5. Every existing rule keeps working at meeting level: instructor days/time windows, no double-booking,
   no-clash groups (two sections clash if ANY of their meetings overlap), preferences, minimal
   conflict sets, the explainer's facts and proven reassignments.
6. The independent checker is extended the same way (still no shared code with the translator).
7. Keep all existing tests and examples working (a one-component course behaves exactly as today).
8. New tests per new concept (one where it holds, one broken on purpose), plus a test that loads the
   real Fall term with all times removed and solves it: report time, status and checker result.

## Part B: offering screen

1. **Import a registrar export** (CSV like the files above) as the starting point for a term. It
   becomes the offering: courses, structure, number of sections, who teaches. Real times are NOT used
   for solving. No-time courses are skipped; cross-listed courses are merged into one row.
2. **One row per course** (not per section): course (+ cross-listed code), title, structure summary
   (e.g. "Lecture MWF + Lab"), number of sections, and **taught by**, typed as `Rizzo` or
   `Nassar 4 · Farah 3 · ...`, with autocomplete from the instructor list. The row turns orange if
   the counts don't add up to the number of sections.
3. Editing a course's structure in a side panel; section-by-section view only under "Advanced".
4. Instructor list from `EECE_Faculty.xlsx` + anyone found in the import; add/rename/remove.
5. Keep: empty start, "Start over", the examples, auto-save, the rest of the workspace unchanged.

## Out of scope (later)

Rooms, paste-from-Excel, agent fills the offering from English, instructor pools, catalogue import of
"take together" groups, scoring the real schedule as the manual baseline, login, deploy.

## Open questions: ASK the user before building

1. Lab/recitation teachers: the export only gives one primary instructor per section (CRN). Who
   "teaches" the lab or recitation part for scheduling: the same person, or treat it as TA (no
   instructor rules) unless stated?
2. Shared lectures: infer the groups from the export (sections whose lecture has the same days, time
   and room). OK, or another rule?
3. Odd patterns: e.g. EECE 210's lecture is "M" in one room and "WF" in another at the same time. Treat
   same course + same start/end on different days as ONE MWF meeting (rooms are out of scope)?
4. Slot grid: keep the AUB standard grid, or build it from every pattern found in the export
   (e.g. 1h50 labs, 2h45 labs, 1h15 MW evening sessions)?
5. Privacy: real professor names would be sent to the LLM in the "known instructors" list. OK, or
   pseudonymize them (e.g. P01, P02) before any LLM call?
6. Anything else you would otherwise assume: ask.

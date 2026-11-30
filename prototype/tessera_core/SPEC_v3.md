# Tessera: release 3 spec (agreed 2026-11-30)

Replaces the input design of SPEC_v2 Part B. Everything else still holds: the v2 core (meetings,
shared lectures, TA parts, cross-listing), name hiding, safety rules (LLM only proposes, every rule
goes through the input check, nothing unapproved is solved), tests stay green, key never printed,
`data/real/` and `workspace.json` never committed. ASK instead of assuming.

## Why it changes

1. We don't know the department's file format. The CSVs in `data/real/` were made by us from the
   public website; real files may look different. So NO fixed-format importer as the main path.
2. The department may not decide who teaches which section. Often they only know "310L needs 10
   sections; k and l teach it", and the split depends on times and preferences. So the solver must
   decide WHO teaches each section as well as WHEN.

## Layout: four tabs (replaces the single workspace)

`Courses` | `Professors` | `Rules` | `Timetable`, in working order, each tab with a small counter of
what needs attention (e.g. "3 to review", "2 ?", "Solved"). Linked: a professor name in a course row
opens the card; a course on a card jumps to the course; cross-page problems show on both tabs with a
link to fix them. Keep the AUB look, auto-save, Start over, examples.

## Courses tab

One row per course: code (+ cross-listed code), title, **format** (parts, e.g. "Lecture MWF/TR
(shared by 3) + Lab 2h45", "Lab only 2h45"), **number of sections**, and read-only **who can teach**
(filled from the Professors tab). Format edited in a side panel (as built in v2). Optional exact
assignment ("x teaches section 1") stays possible under Advanced; it becomes a rule.

## Professors tab

One card per professor: name, rank / full-time or part-time, and:
- a **notes text box** (main input; can be pasted from an email);
- **fields** the agent fills from the notes, each showing "from notes" or "edited by hand", all editable:
  - can teach: list of courses, optionally an exact or max number of sections per course
  - days: MWF / TR / any / specific days
  - not before / not after (optionally on given days); blocked times
  - preference: mornings / afternoons / preferred days (soft, with weight)
  - max load per term (unit: see open questions)
- anything that doesn't fit a field becomes a normal rule in the Rules tab, or a question.

Card fields produce the SAME constraints as the notes would (one source of truth): they appear in the
Rules tab with source "professor card: <name>". Hand edits to a field apply instantly, no LLM call.

## Batch reading and review (no type-click-wait per professor)

- Users write notes in any number of cards, or paste ONE big text about many professors (the agent
  splits it by professor; name matching by code as in v2, unknown or ambiguous names become questions).
- One **Read all** button processes everything in the background; cards fill as results arrive; the
  user can keep working.
- A **review list** shows problems first ("Needs you": questions, ambiguous names, contradictions such
  as "only Fridays" for someone who can only teach TR courses), then "Ready" items with
  **Approve all ready**.

## Getting data in, any format

- **Upload any Excel/CSV** for courses or professors: the agent proposes a column mapping and a preview
  table ("read 58 courses; check these 3 rows"); the user corrects and approves; the mapping is
  remembered for files with the same columns. Code validates every row (input check), never the LLM.
- Typing directly in the tables, and English text, also work.
- The v2 registrar importer may stay as one recognised format (useful for tests), not the main path.

## Rules tab

General rules not tied to one professor ("no lectures after 4", "MECHE can't take TR recitations"),
the general notes box, take-together groups (import from `data/real/no_clash_groups.csv` as PROPOSED
for approval, season-filtered and deduped), and every card-generated rule with its source.

## Core change: instructor pools (the solver decides who teaches)

- Each section (its main part; TA parts as today) is assigned one teacher from the professors who can
  teach that course, unless fixed by a rule.
- Respect: per-course exact/max counts, max load, availability/time windows, no double-booking (a
  shared lecture counts once and all its sections get the same teacher), preferences as soft.
- Conflicts and explanations keep working: minimal conflict sets now can include pool/load rules;
  facts count sections vs. qualified professors' capacity; proven fixes can include "let <prof> also
  teach <course>" or "raise <prof>'s max load to N", tested by re-solving like reassignments today.
- Independent checker extended (assignment valid, loads respected), still no shared code.
- Old inputs (fixed instructor per section) still work: a fixed instructor = a pool of one.
- Tests: holds / broken on purpose for each new rule; real Fall and Spring scale tests again, now with
  pools built from the real data (each course's pool = people who taught it), report time and status.

## Cross-page checks (code, not LLM), shown on both tabs

Course nobody can teach; course whose sections exceed its professors' total capacity; professor with
nothing to teach; professor whose availability makes all their courses impossible; unknown names.

## Out of scope (later)

Rooms, login, deploy, scoring the real schedule as the manual baseline.

## Open questions: ASK the user before building

1. Max load unit: sections, courses, or credits? (A lab coordinator with 9 lab sections vs. a
   lecturer with 3 lecture sections are very different.)
2. Are the card fields enough (can teach, days, not before/after, blocked times, preference, max
   load)? Anything to add, e.g. "prefers back-to-back", "max N days on campus"?
3. Pool behaviour: should the solver try to spread sections evenly between qualified professors, or
   only respect the limits?
4. Read all: one LLM call per professor in parallel, or batched calls? (Cost vs. speed.)
5. Anything else you would otherwise assume.

"""The rule vocabulary the LLM sees, generated from the solver's own definitions (core.input_check.SCHEMAS,
HARD_ONLY, SOFT_ONLY), so a type the solver supports can never be missing from the prompt again.

DOCS adds, per type, what it means and ONE example (note -> params). A type without a DOCS entry fails
the tests; a DOCS entry for a type the solver does not know is refused at import.
"""

from __future__ import annotations

import json

from core.input_check import HARD_ONLY, SCHEMAS, SOFT_ONLY

# type -> (meaning and hints, example note, example params). "system" types are made by code, never proposed.
DOCS: dict[str, tuple[str, str, dict]] = {
    "instructor_days": ("a professor teaches only on these day patterns ('not on Fridays' -> [\"MTWR\"])",
                        "dr x comes TR", {"instructor_id": "x", "allowed_patterns": ["TR"]}),
    "instructor_time_window": ("earliest = meetings start at/after; latest = meetings end by; days limits it to those days",
                               "x not before 10", {"instructor_id": "x", "earliest": "10:00"}),
    "component_time_window": ("a kind of part (lecture, lab, recitation) within hours; below_number 500 = "
                              "undergraduate courses only; course_id narrows it to one course",
                              "no lectures after 4", {"component": "lecture", "latest": "16:00"}),
    "course_days": ("a course's lecture on these day patterns; give component only for its lab/recitation",
                    "EECE 230 lectures MWF only", {"course_id": "EECE 230", "allowed_patterns": ["MWF"]}),
    "no_clash_group": ("students must be able to take these together (mode every_section by default); "
                       "list every course the note means, separate lab courses included; leave cohort_id out "
                       "unless the note names the group",
                       "CCE juniors take 311, 321 and 321L together",
                       {"course_ids": ["EECE 311", "EECE 321", "EECE 321L"]}),
    "clash_exception": ("two course or section ids allowed to clash", "430 and 440 may clash, nobody takes both",
                        {"a": "EECE 430", "b": "EECE 440", "reason": "nobody takes both"}),
    "teach_count": ("sections of a course a person teaches: exact OR max; the person must be able to teach it",
                    "x teaches two sections of 310", {"instructor_id": "x", "course_id": "EECE 310", "exact": 2}),
    "max_load": ("classes a person teaches in total (a shared lecture counts once, labs 0)",
                 "x can't teach more than 3 classes", {"instructor_id": "x", "max": 3}),
    "max_parallel": ("rooms: at most N sections of the course meet at overlapping times. A plain 'one room / no two "
                     "at the same time' is max 1. Soft (with a weight) for 'try to avoid'. For 'unless there are more sections "
                     "than slots' use count per slot with min floor(sections/slots) and max ceil(sections/slots) instead: "
                     "every slot gets used before any slot gets a second section",
                     "321L: only one room, no two sections at the same time", {"course_id": "EECE 321L", "max": 1}),
    "count": ("the general building block: how many sections of a part per time slot / day / start time. min and "
              "max are numbers or formulas over sections, slots, days, starts with + - * / floor ceil. Prefer "
              "composing count over asking. No course_id = every course with that part. 'no more than 3 sections at once' -> per slot, max 3. Examples: 'unless there are more sections than slots' -> per slot, min "
              "\"floor(sections/slots)\", max \"ceil(sections/slots)\"; 'only one room' -> per slot, max 1; "
              "'at least 2 sections on Fridays' -> per day, days \"F\", min 2",
              "spread the 321L sections over all the slots, doubling up only when there are more sections than slots",
              {"course_id": "EECE 321L", "part": "lab", "per": "slot", "min": "floor(sections/slots)",
               "max": "ceil(sections/slots)"}),
    "few_blocks": ("preference: group a course's sections of a part into few parallel time blocks (each distinct "
                   "time costs the weight). Leave out course_id for every course. Pair it with count per slot max N "
                   "for 'no more than N sections at once'. Labs/recitations are not grouped unless the note says so",
                   "group the sections of 311", {"course_id": "EECE 311", "part": "lecture"}),
    "allowed_starts": ("a part of a course may start only at these times on these days. The length comes from "
                       "the course format: never ask for an end time. days: letters M T W R F; starts: HH:MM "
                       "(24h, '2' -> 14:00)",
                       "321L can be given MWFTR at 11 and at 2",
                       {"course_id": "EECE 321L", "part": "lab", "days": "MTWRF", "starts": ["11:00", "14:00"]}),
    "spread": ("preference: spread the part's sections evenly over its allowed days and start times "
               "('as much as you can' = weight 3)",
               "distribute the 321L sections on all the possible slots", {"course_id": "EECE 321L", "part": "lab"}),
    "instructor_blocked": ("a time a person can't teach (meeting, committee); hard or soft",
                           "x has a meeting Mondays 2-4", {"instructor_id": "x", "days": "M", "start": "14:00", "end": "16:00"}),
    "instructor_windows": ("available slots: each class the person teaches fits entirely inside ONE window",
                           "x gives TR only, 9:30 till 10:45",
                           {"instructor_id": "x", "windows": [{"days": "TR", "start": "09:30", "end": "10:45"}]}),
    "fixed_section": ("a person teaches one given section (a known section id)", "x teaches 310 section 2",
                      {"section_id": "EECE 310-2", "instructor_id": "x"}),
    "cohort_overlap": ("system: made from the core plan", "", {}),
    "fulltime_first": ("system: department default", "", {}),
    "day_balance": ("system: department default", "", {}),
}
_unknown = set(DOCS) - set(SCHEMAS)
if _unknown:
    raise ValueError(f"vocab: DOCS names types the solver does not know: {sorted(_unknown)}")


def _params(t: str) -> str:
    return "{" + ", ".join(f'"{k}"' + ("" if req else "?") for k, req in SCHEMAS[t].items()) + "}"


def build_vocab() -> str:
    lines = ["Constraint types (use ONLY these; params exactly as listed, ? = optional):"]
    for t in SCHEMAS:
        doc, note, params = DOCS.get(t, ("", "", {}))
        if doc.startswith("system"):
            lines.append(f"- {t}: {_params(t)}  (set by the system: never propose it)")
            continue
        only = " (HARD only)" if t in HARD_ONLY else " (SOFT only: give a weight)" if t in SOFT_ONLY else ""
        lines.append(f"- {t}: {_params(t)}{only}\n    {doc}\n    e.g. \"{note}\" -> {json.dumps(params)}")
    lines.append("- unsupported: params {} -- only after list_rule_types shows nothing that fits")
    lines.append('\nCommon fields on every constraint: "type", "hard" (true/false), "weight" (soft only: integer 1-5), '
                 '"params", "source" (the exact words from the notes this came from).')
    lines.append("\nDay letters: M T W R(Thursday) F. Times: 24-hour HH:MM (\"4pm\" -> \"16:00\", \"2\" in a teaching "
                 "context -> \"14:00\").")
    return "\n".join(lines) + "\n"


def rule_types() -> list[dict]:
    """list_rule_types(): every type the agent may propose, with params and one example."""
    return [{"type": t, "params": _params(t), "hard_only": t in HARD_ONLY, "soft_only": t in SOFT_ONLY,
             "meaning": DOCS[t][0], "example": {"note": DOCS[t][1], "params": DOCS[t][2]}}
            for t in SCHEMAS if t in DOCS and not DOCS[t][0].startswith("system")]

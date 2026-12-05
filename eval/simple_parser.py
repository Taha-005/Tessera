"""The simpler design, for comparison with the agent: hand-written patterns, no AI.

It reads the same notes and proposes the same kinds of rules. It is written to be reasonable, not weak: the
common phrasings for days, times, loads, course counts, blocked times and preferences are covered. What it
cannot do (unusual wording, corrections, several rules in one sentence) is what the agent is for.
"""

from __future__ import annotations

import re

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
SOFT = re.compile(r"\b(prefer|prefers|rather|would like|likes?|if possible|not a must|is fine)\b", re.I)


def hhmm(h: str, m: str | None, ampm: str | None) -> str:
    hour, minute = int(h), int(m or 0)
    if ampm and ampm.lower().startswith("p") and hour < 12:
        hour += 12
    elif not ampm and 1 <= hour <= 7:   # "12 to 2", "by 4": afternoon, as staff write it
        hour += 12
    return f"{hour:02d}:{minute:02d}"


TIME = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"


def people_in(text: str, instructors: list[str]) -> tuple[list[str], list[str]]:
    """Instructors named in the text, and surnames that match more than one instructor (unclear)."""
    found, unclear = [], []
    by_last: dict[str, list[str]] = {}
    for n in instructors:
        by_last.setdefault(n.split(" ")[0].lower(), []).append(n)
    for last, names in by_last.items():
        for n in names:
            if len(names) > 1 and re.search(rf"\b{re.escape(n)}", text, re.I):
                found.append(n)
        if not re.search(rf"\b{re.escape(last)}\b", text, re.I):
            continue
        if len(names) == 1:
            found.append(names[0])
        elif not any(re.search(rf"\b{re.escape(n)}", text, re.I) for n in names):
            unclear.append(last)
    return found, unclear


def parse(note: str, instructors: list[str]) -> dict:
    rules: list[dict] = []
    who, unclear = people_in(note, instructors)
    if unclear:
        return {"constraints": [], "questions": [f"which {u.title()}?" for u in unclear]}
    soft = bool(SOFT.search(note))
    t = note.lower()

    def add(rtype, params, hard=True):
        rules.append({"type": rtype, "hard": hard, "params": params})

    for p in who:
        days = None
        if re.search(r"\b(tr|tuesdays?\s+and\s+thursdays?|tue(s)?/thu(rs)?)\b", t):
            days = ["TR"]
        if re.search(r"\b(mwf|monday,?\s+wednesday,?\s+(and\s+)?friday)\b", t):
            days = ["MWF"] if days is None or not soft else days
        if days:
            add("instructor_days", {"instructor_id": p, "allowed_patterns": days}, hard=not soft)
        m = re.search(rf"(?:leave|finish|done)\w*\s+(?:\w+\s+)*?by\s+{TIME}", t)
        if m:
            add("instructor_time_window", {"instructor_id": p, "latest": hhmm(*m.groups())})
        m = re.search(rf"(?:can'?t|cannot|not|nothing)\s+(?:\w+\s+)*?before\s+{TIME}", t)
        if m:
            add("instructor_time_window", {"instructor_id": p, "earliest": hhmm(*m.groups())})
        if re.search(r"from noon|noon onwards", t):
            add("instructor_time_window", {"instructor_id": p, "earliest": "12:00"})
        m = re.search(r"(?:at most|not more than|no more than)\s+(\d+|\w+)\s+section", t)
        if m:
            add("max_load", {"instructor_id": p, "max": int(WORDS.get(m.group(1), m.group(1)))})
        m = re.search(r"exactly\s+(\d+|\w+)\s+sections? of\s+(eece\s*\d{3}l?)", t)
        if m:
            add("teach_count", {"instructor_id": p, "course_id": m.group(2).upper().replace("EECE", "EECE ").replace("  ", " "),
                                "exact": int(WORDS.get(m.group(1), m.group(1)))})
        m = re.search(rf"(mondays?|tuesdays?|wednesdays?|thursdays?|fridays?)\s+from\s+{TIME}\s+to\s+{TIME}", t)
        if m:
            d = {"mo": "M", "tu": "T", "we": "W", "th": "R", "fr": "F"}[m.group(1)[:2]]
            add("instructor_blocked", {"instructor_id": p, "days": d, "start": hhmm(*m.groups()[1:4]),
                                       "end": hhmm(*m.groups()[4:7])})
        if re.search(r"\bmornings?\b", t) and soft:
            add("instructor_time_window", {"instructor_id": p, "latest": "12:00"}, hard=False)
        if re.search(r"\bafternoons?\b", t) and soft:
            add("instructor_time_window", {"instructor_id": p, "earliest": "12:00"}, hard=False)
    if not who:
        m = re.search(rf"no lectures?\s+(?:should\s+)?(?:end\s+)?after\s+{TIME}", t)
        if m:
            add("component_time_window", {"component": "lecture", "latest": hhmm(*m.groups())})
        m = re.search(r"(eece\s*\d{3}l?)\s+should\s+only\s+run\s+on\s+(mwf|tr)", t)
        if m:
            add("course_days", {"course_id": re.sub(r"eece\s*", "EECE ", m.group(1)).upper(),
                                "allowed_patterns": [m.group(2).upper()]})
    return {"constraints": rules, "questions": []}

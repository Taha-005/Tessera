"""How much the department's offering changes from one year to the next, for the same season (totals only).

  python eval/offering_changes.py <eece_fall_2024-25.csv> <eece_fall_2025-26.csv> [<eece_fall_2026-27.csv> ...]

Each file is one term as offered (AUB's public class search, subject EECE; format in eval/README.md, "Data and
where it comes from"). Consecutive files are compared pairwise. Only taught sections count (lectures, labs and
multiple-session sections; projects, theses and exams are left out). The output holds counts only: no names,
CRNs or rows, so it may be committed. Used by docs/evidence/current-workflow.md.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

TAUGHT = {"Multiple Sessions", "Lecture", "Lab", "Lab Lecture"}


def load(path: str) -> dict[str, dict]:
    """Taught sections by CRN: course, section number, primary instructor and the set of (days, start) meetings."""
    sections: dict[str, dict] = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["schedule_type"] not in TAUGHT:
                continue
            s = sections.setdefault(row["crn"], {"course": row["course"], "section": row["section"],
                                                 "lecturer": row["primary_instructor"].strip(), "meetings": set()})
            if row["days"].strip() and row["start"].strip():
                s["meetings"].add((row["days"].strip(), row["start"].strip()))
    return sections


def compare(before: dict[str, dict], after: dict[str, dict]) -> dict:
    by_course_a: dict[str, list] = defaultdict(list)
    by_course_b: dict[str, list] = defaultdict(list)
    for s in before.values():
        by_course_a[s["course"]].append(s)
    for s in after.values():
        by_course_b[s["course"]].append(s)
    both = set(by_course_a) & set(by_course_b)

    def lecturers(secs: list) -> set:
        return {s["lecturer"] for s in secs if s["lecturer"]}

    timed_a = {(s["course"], s["section"]): s["meetings"] for s in before.values() if s["meetings"]}
    timed_b = {(s["course"], s["section"]): s["meetings"] for s in after.values() if s["meetings"]}
    matched = set(timed_a) & set(timed_b)

    days_a: dict[str, set] = defaultdict(set)
    days_b: dict[str, set] = defaultdict(set)
    for secs, days in ((before, days_a), (after, days_b)):
        for s in secs.values():
            if s["lecturer"]:
                days[s["lecturer"]].update(d for d, _ in s["meetings"])
    teaching_both = {p for p in set(days_a) & set(days_b) if days_a[p] and days_b[p]}

    return {
        "taught_sections": [len(before), len(after)],
        "courses": [len(by_course_a), len(by_course_b)],
        "courses_new": len(set(by_course_b) - set(by_course_a)),
        "courses_dropped": len(set(by_course_a) - set(by_course_b)),
        "courses_in_both": len(both),
        "courses_with_a_different_number_of_sections": sum(len(by_course_a[c]) != len(by_course_b[c]) for c in both),
        "courses_with_different_lecturers": sum(lecturers(by_course_a[c]) != lecturers(by_course_b[c]) for c in both),
        "sections_in_both_with_times": len(matched),
        "sections_at_different_times": sum(timed_a[k] != timed_b[k] for k in matched),
        "lecturers_teaching_in_both": len(teaching_both),
        "lecturers_on_different_days": sum(days_a[p] != days_b[p] for p in teaching_both),
    }


def main(paths: list[str]) -> None:
    if len(paths) < 2:
        sys.exit(__doc__)
    out = []
    for a, b in zip(paths, paths[1:]):
        out.append({"from": Path(a).name, "to": Path(b).name, **compare(load(a), load(b))})
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])

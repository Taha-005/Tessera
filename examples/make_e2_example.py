"""Writes examples/e2_term.json and examples/e2_constraints.json from Mohamad's
Saturday constraints (2nd-year slice). Run once: python3 examples/make_e2_example.py"""

import json
from pathlib import Path

HERE = Path(__file__).parent

slot_kinds = {
    "lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50,
                    "starts": ["08:00", "09:00", "10:00", "11:00", "12:00", "13:00",
                               "14:00", "15:00", "16:00", "17:00"]},
    "lecture_TR": {"day_patterns": ["TR"], "minutes": 75,
                   "starts": ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00"]},
    "lab_310L": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165, "starts": ["11:00", "14:00"]},
    "lab_330": {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165, "starts": ["14:00"]},
}


def sections(course, split):
    out, n = [], 0
    for instr, count in split.items():
        for _ in range(count):
            n += 1
            out.append({"id": f"{course}-{n}", "instructor": instr})
    return out


courses = [
    {"id": "EECE 310", "component": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"],
     "sections": sections("EECE 310", {"x": 2, "y": 2, "z": 2})},
    {"id": "EECE 320", "component": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"],
     "sections": sections("EECE 320", {"a": 3, "b": 3, "c": 2, "d": 2})},
    {"id": "EECE 330", "component": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"], "size": 40,
     "sections": sections("EECE 330", {"e": 3, "f": 3, "g": 2, "h": 2})},
    {"id": "EECE 330 lab", "component": "lab", "slot_kinds": ["lab_330"],
     "sections": sections("EECE 330 lab", {None: 20})},
    {"id": "EECE 380", "component": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"],
     "sections": sections("EECE 380", {"i": 2, "j": 1})},
    {"id": "EECE 310L", "component": "lab", "slot_kinds": ["lab_310L"],
     "sections": sections("EECE 310L", {"k": 5, "l": 5})},
]

instructors = sorted({s["instructor"] for c in courses for s in c["sections"] if s["instructor"]})
term = {"term": "Fall, 2nd-year slice (Mohamad's test constraints)", "slot_kinds": slot_kinds,
        "instructors": instructors, "courses": courses}

# What the LLM would output from the English notes: one constraint per instructor,
# so that a conflict points at a single person, not a whole list.
constraints = []
for who in ["x", "y", "a", "b", "c", "g", "h", "i", "l"]:
    constraints.append({"id": f"C1-{who}", "type": "instructor_days", "hard": True,
                        "params": {"instructor_id": who, "allowed_patterns": ["MWF"]},
                        "source": "dr x, y, a, b, c, g, h, i, l come MWF"})
for who in ["z", "d", "e", "f", "j", "k"]:
    constraints.append({"id": f"C2-{who}", "type": "instructor_days", "hard": True,
                        "params": {"instructor_id": who, "allowed_patterns": ["TR"]},
                        "source": "dr z, d, e, f, j, k come TR"})
constraints.append({"id": "C3", "type": "component_time_window", "hard": True,
                    "params": {"component": "lecture", "latest": "16:00"},
                    "source": "no lectures after 4"})
constraints.append({"id": "C4", "type": "no_clash_group", "hard": True,
                    "params": {"cohort_id": "E2", "mode": "every_section",
                               "course_ids": ["EECE 310", "EECE 310L", "EECE 320", "EECE 330",
                                              "EECE 330 lab", "EECE 380"]},
                    "source": "students can take all these together; at least 1 section works with every schedule"})

(HERE / "e2_term.json").write_text(json.dumps(term, indent=1))
(HERE / "e2_constraints.json").write_text(json.dumps(constraints, indent=1))
print(f"{sum(len(c['sections']) for c in courses)} sections, {len(constraints)} constraints written")

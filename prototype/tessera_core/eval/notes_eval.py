"""Eval: department-style notes -> rules, with the REAL LLM (costs a few cents). Invented names and a small
invented term; names are hidden from the LLM as in the app.

  python -m eval.notes_eval            # from prototype/tessera_core; needs the API key in .env
  python eval/notes_eval.py --env <path to .env>   # e.g. from another checkout, to compare versions

A note comes out right when the agent proposes exactly the expected rules (type, hard/soft and the listed
params; other params and the weight are not scored) and asks no question.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from agent.extract import extract  # noqa: E402
from agent.llm import OpenRouterLLM, load_env  # noqa: E402
from agent.names import PrivateLLM, Pseudonyms  # noqa: E402

PEOPLE = {"Testperson": {"last": "Testperson", "first": "Alice"}, "Sampleton": {"last": "Sampleton", "first": "Carla"},
          "Exampleman": {"last": "Exampleman", "first": "Omar"}}
LAB = {"day_patterns": ["M", "T", "W", "R", "F"], "minutes": 165, "starts": ["08:00", "11:00", "12:30", "14:00", "15:30", "17:00"]}
TERM = {
    "term": "eval term", "instructors": list(PEOPLE), "people": PEOPLE,
    "slot_kinds": {"lecture_MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00"]},
                   "lecture_TR": {"day_patterns": ["TR"], "minutes": 75, "starts": ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30"]},
                   "day_165min": LAB},
    "courses": [
        {"id": "EECE 230", "pool": ["Exampleman", "Sampleton"], "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"]}],
         "sections": [{"id": f"EECE 230-{i}"} for i in range(1, 5)]},
        {"id": "EECE 311", "pool": ["Testperson"], "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"]}],
         "sections": [{"id": f"EECE 311-{i}"} for i in range(1, 3)]},
        {"id": "EECE 321", "pool": ["Sampleton", "Testperson"], "components": [{"kind": "lecture", "name": "lecture", "slot_kinds": ["lecture_MWF", "lecture_TR"]}],
         "sections": [{"id": f"EECE 321-{i}"} for i in range(1, 3)]},
        {"id": "EECE 321L", "pool": [], "components": [{"kind": "lab", "name": "lab", "slot_kinds": ["day_165min"], "teacher": "ta", "starts": ["11:00", "14:00"]}],
         "sections": [{"id": f"EECE 321L-{i}"} for i in range(1, 9)]},
        {"id": "EECE 430L", "pool": [], "components": [{"kind": "lab", "name": "lab", "slot_kinds": ["day_165min"], "teacher": "ta"}],
         "sections": [{"id": f"EECE 430L-{i}"} for i in range(1, 4)]},
    ],
}

# A note may have another right answer that means the same (the general "count" instead of a shortcut).
SAME = {"max_parallel auto": [("count", True, {"course_id": "EECE 321L", "part": "lab", "per": "slot", "min": "floor(sections/slots)", "max": "ceil(sections/slots)"})]}

# note -> expected rules: (type, hard, params that must match)
CASES = [
    ("for eece 321L it can be given MWFTR at 11 and at 2. Distribute the section on all the possible slots as much as you can",
     [("allowed_starts", True, {"course_id": "EECE 321L", "part": "lab", "days": "MTWRF", "starts": ["11:00", "14:00"]}),
      ("spread", False, {"course_id": "EECE 321L", "part": "lab"})]),
    ("for ece 321L no two sections can be given at the same time as there is only one room to do the lab in",
     [("max_parallel", True, {"course_id": "EECE 321L", "max": 1})]),
    ("for eece 321L dont put two sections at the same time unless there are more sections than the slots",
     [("max_parallel", True, {"course_id": "EECE 321L", "max": "auto"})]),
    ("321L: use every lab slot, and only put two sections in the same slot when there are more sections than slots",
     [("count", True, {"course_id": "EECE 321L", "part": "lab", "per": "slot", "min": "floor(sections/slots)", "max": "ceil(sections/slots)"})]),
    ("at least 2 sections of 321L on Fridays",
     [("count", True, {"course_id": "EECE 321L", "part": "lab", "per": "day", "days": "F", "min": 2})]),
    ("Dr Testperson comes TR only", [("instructor_days", True, {"instructor_id": "Testperson", "allowed_patterns": ["TR"]})]),
    ("Sampleton can't teach before 10", [("instructor_time_window", True, {"instructor_id": "Sampleton", "earliest": "10:00"})]),
    ("No lectures after 4 pm", [("component_time_window", True, {"component": "lecture", "latest": "16:00"})]),
    ("Exampleman teaches two sections of 230", [("teach_count", True, {"instructor_id": "Exampleman", "course_id": "EECE 230", "exact": 2})]),
    ("CCE juniors must be able to take EECE 311, 321 and 321L together",
     [("no_clash_group", True, {"course_ids": ["EECE 311", "EECE 321", "EECE 321L"]})]),
    ("Dr Testperson has a department meeting Mondays from 2 to 4",
     [("instructor_blocked", True, {"instructor_id": "Testperson", "days": "M", "start": "14:00", "end": "16:00"})]),
    ("430L labs only on Tuesday and Thursday at 2pm",
     [("allowed_starts", True, {"course_id": "EECE 430L", "part": "lab", "days": "TR", "starts": ["14:00"]})]),
    ("Sampleton prefers not to teach after 2 pm", [("instructor_time_window", False, {"instructor_id": "Sampleton", "latest": "14:00"})]),
]


def _same(want, got) -> bool:
    if isinstance(want, list) and isinstance(got, list):
        return sorted(map(str, want)) == sorted(map(str, got))
    if isinstance(want, str) and isinstance(got, str) and want.isalpha() and want.isupper():
        return set(want) == set(got)  # day letters in any order
    if isinstance(want, str) and isinstance(got, str):
        return want.replace(" ", "") == got.replace(" ", "")  # formulas: spaces don't matter
    return want == got


def score(expected: list[tuple], ex: dict) -> tuple[bool, str]:
    got = [(c["type"], c.get("hard", True), c.get("params", {})) for c in ex["constraints"]]
    left = list(got)
    for t, hard, params in expected:
        hit = next((g for g in left if g[0] == t and g[1] == hard and all(_same(v, g[2].get(k)) for k, v in params.items())), None)
        if hit is None:
            return False, f"missing {t}"
        left.remove(hit)
    if left:
        return False, f"extra {[g[0] for g in left]}"
    if ex["questions"]:
        return False, f"asked: {ex['questions'][0].get('question')}"
    return True, "ok"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", type=Path, default=None)
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    load_env(a.env) if a.env else load_env()
    right, rows = 0, []
    for note, expected in CASES:
        llm = PrivateLLM(OpenRouterLLM(), Pseudonyms.from_term(TERM))
        t0 = time.perf_counter()
        try:
            ex = extract(note, json.loads(json.dumps(TERM)), llm)
            ok, why = score(expected, ex)
            if not ok and expected == [("max_parallel", True, {"course_id": "EECE 321L", "max": "auto"})]:
                ok, why = score(SAME["max_parallel auto"], ex)
            got = [f"{c['type']} {json.dumps(c.get('params'))}" for c in ex["constraints"]]
        except Exception as e:  # a failed call counts as wrong, the run goes on
            ok, why, got = False, f"error: {e}", []
        right += ok
        rows.append({"note": note, "ok": ok, "why": why, "got": got, "seconds": round(time.perf_counter() - t0, 1)})
        print(f"{'OK ' if ok else 'BAD'} {why:<40} {note[:70]}", flush=True)
    print(f"{a.label} {right}/{len(CASES)} right")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The acceptance test and the accept / review / reject rule of eval/README.md, as eval/summarize.py applies them to
every run in reports/evaluation-results.md. Invented runs; the department's timetable for the term is the bar."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def summarize():
    """eval/summarize.py, wherever the app folder sits (before or after the layout move)."""
    for p in (HERE, *HERE.parents):
        script = p / "eval" / "summarize.py"
        if script.is_file():
            spec = importlib.util.spec_from_file_location("summarize", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    pytest.skip("eval/summarize.py not found")


DEPT = {"preferences_met": 21, "preferences": 28, "expected_students_in_a_clash": 155.7}


def run(**over) -> dict:
    """A run that passes everything and is at least as good as the department on both counts."""
    r = {"status": "SOLVED", "checker_passed": True, "cohorts": 12, "cohorts_clash_free": 12, "no_teacher": 0,
         "preferences_met": 24, "preferences": 28, "expected_students_in_a_clash": 0.0}
    return {**r, **over}


def test_a_run_as_good_as_the_department_on_both_counts_is_accepted():
    s = summarize()
    assert s.verdict(run(), DEPT) == ("accept", "")
    assert s.verdict(run(status="SOLVED_TIME_LIMIT"), DEPT)[0] == "accept"          # valid, maybe not the best
    assert s.verdict(run(preferences_met=21), DEPT)[0] == "accept"                    # equal share is enough


def test_a_usable_run_worse_than_the_department_goes_to_review_with_the_reason():
    s = summarize()
    v, why = s.verdict(run(preferences_met=20), DEPT)
    assert v == "review" and why == "fewer preferences met (20/28 against 21/28)"
    v, why = s.verdict(run(expected_students_in_a_clash=160.0), DEPT)
    assert v == "review" and "more students expected in a clash (160.0 against 155.7)" in why
    # preferences are compared as a share: the full task can have a different number of them
    assert s.verdict(run(preferences_met=24, preferences=31), DEPT)[0] == "accept"   # 77% against 75%
    assert s.verdict(run(preferences_met=23, preferences=31), DEPT)[0] == "review"   # 74% against 75%


@pytest.mark.parametrize("over", [
    {"status": "NO_SOLUTION"},            # no timetable at all
    {"status": "UNKNOWN"},                # time ran out before any timetable
    {"checker_passed": False},            # breaks a hard rule
    {"cohorts_clash_free": 11},           # a cohort cannot take its required courses without a clash
    {"no_teacher": 2},                    # sections without a lecturer
])
def test_a_run_that_fails_the_acceptance_test_is_rejected_whatever_its_preferences(over):
    s = summarize()
    assert s.verdict(run(preferences_met=28, **over), DEPT) == ("reject", "fails the acceptance test")

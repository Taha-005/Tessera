"""The evaluation harness protects the final case and the data (eval/README.md, "Final case"): the declared final case
is refused without --final, --final needs a committed version, a history baseline may hold no term as late as the
one scored, and the file with real names must be written outside the repository. Invented terms and paths only."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def harness():
    """eval/harness.py, wherever the app folder sits (before or after the layout move)."""
    for p in (HERE, *HERE.parents):
        script = p / "eval" / "harness.py"
        if script.is_file():
            spec = importlib.util.spec_from_file_location("harness", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    pytest.skip("eval/harness.py not found")


FINAL = "Spring 2025-26"
EARLIER = {"terms": ["Fall 2024-25", "Spring 2024-25", "Fall 2025-26"], "held_out": [FINAL, "Fall 2026-27", "Spring 2026-27"]}


def refused(h, *args) -> str:
    with pytest.raises(SystemExit) as e:
        h.check_case(*args)
    return str(e.value)


def test_the_declared_final_case_is_spring_2025_26_and_is_refused_without_final():
    h = harness()
    assert h.FINAL_CASES == (FINAL,)
    assert "declared final case" in refused(h, FINAL, EARLIER, False, "abc1234")


def test_the_final_run_needs_a_committed_version():
    h = harness()
    assert "committed version" in refused(h, FINAL, EARLIER, True, "abc1234+uncommitted")
    assert "committed version" in refused(h, FINAL, EARLIER, True, "unknown")
    h.check_case(FINAL, EARLIER, True, "abc1234")                       # the one legitimate run goes ahead


def test_final_is_only_for_the_final_case():
    h = harness()
    dev = {"terms": EARLIER["terms"] + [FINAL], "held_out": ["Spring 2026-27"]}
    assert "only for the declared final case" in refused(h, "Spring 2026-27", dev, True, "abc1234")
    h.check_case("Spring 2026-27", dev, False, "abc1234+uncommitted")  # development runs need no flag


def test_a_baseline_that_saw_the_term_or_a_later_one_is_refused():
    h = harness()
    leaky = {"terms": EARLIER["terms"] + [FINAL], "held_out": []}
    assert "held out" in refused(h, FINAL, leaky, True, "abc1234")
    future = {"terms": EARLIER["terms"] + ["Fall 2026-27"], "held_out": [FINAL]}
    assert "no future data" in refused(h, FINAL, future, True, "abc1234")


def test_the_file_with_real_names_cannot_be_written_inside_the_repository(tmp_path):
    h = harness()
    repo = next(p for p in (h.APP, *h.APP.parents) if (p / ".git").exists())
    x = str(tmp_path / "x")
    args = ["--term-label", "Spring 2026-27", "--season", "spring", "--target", x, "--previous", x, "--workbook", x,
            "--public-out", x, "--private-out", str(repo / "reports" / "private.json")]
    with pytest.raises(SystemExit, match="outside the repository"):
        h.main(args)
    assert not (repo / "reports" / "private.json").exists()

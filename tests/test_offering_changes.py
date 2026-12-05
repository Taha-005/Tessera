"""eval/offering_changes.py counts how much the offering changes between two terms (docs/evidence/current-workflow.md).
Invented terms: two courses, one of them gaining a section, changing lecturer and moving."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
COLUMNS = ["term", "crn", "course", "section", "schedule_type", "primary_instructor", "days", "start", "end"]


def load_script():
    """The script sits in the repository's eval/ folder, wherever the app folder is (before or after the layout move)."""
    for p in (HERE, *HERE.parents):
        script = p / "eval" / "offering_changes.py"
        if script.is_file():
            spec = importlib.util.spec_from_file_location("offering_changes", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    pytest.skip("eval/offering_changes.py not found")


def write(path: Path, rows: list[list[str]]) -> str:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(rows)
    return str(path)


def test_offering_changes_counts_sections_lecturers_times_and_courses(tmp_path):
    oc = load_script()
    before = write(tmp_path / "a.csv", [
        ["T1", "1", "SYN 101", "1", "Lecture", "Prof A", "MWF", "0800", "0850"],
        ["T1", "2", "SYN 201", "1", "Lecture", "Prof B", "TR", "0930", "1045"],
        ["T1", "3", "SYN 301", "1", "Lecture", "Prof B", "TR", "1100", "1215"],
        ["T1", "4", "SYN 501", "1", "Project", "Prof C", "", "", ""],          # not taught: left out
    ])
    after = write(tmp_path / "b.csv", [
        ["T2", "11", "SYN 101", "1", "Lecture", "Prof A", "MWF", "0800", "0850"],   # unchanged
        ["T2", "12", "SYN 201", "1", "Lecture", "Prof C", "MWF", "1000", "1050"],   # new lecturer, moved
        ["T2", "13", "SYN 201", "2", "Lecture", "Prof C", "MWF", "1100", "1150"],   # a second section
        ["T2", "14", "SYN 401", "1", "Lab", "Prof A", "M", "1400", "1645"],          # new course
    ])
    r = oc.compare(oc.load(before), oc.load(after))
    assert r["taught_sections"] == [3, 4]
    assert (r["courses_new"], r["courses_dropped"], r["courses_in_both"]) == (1, 1, 2)
    assert r["courses_with_a_different_number_of_sections"] == 1
    assert r["courses_with_different_lecturers"] == 1
    assert (r["sections_in_both_with_times"], r["sections_at_different_times"]) == (2, 1)
    assert (r["lecturers_teaching_in_both"], r["lecturers_on_different_days"]) == (1, 1)    # Prof A: MWF -> MWF, M

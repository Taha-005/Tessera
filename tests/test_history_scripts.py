"""The history baseline scripts (scripts/history.py, then scripts/profiles.py) carry three data fixes from the error
analysis (docs/error-analysis.md): E6 one person written in several name formats stays one person; E4 lab courses
are taken only from the department's sheet, never from the registrar's coordinator; E5 final-year project courses
(EECE 501/502) are left out of loads and preferences. They are command-line scripts, so they run here as the
evaluation runs them, on invented terms and people."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

from openpyxl import Workbook

APP = Path(__file__).resolve().parent.parent
COLS = ["term", "crn", "course", "schedule_type", "primary_instructor", "instructors", "days", "start", "end",
        "building", "room"]


def reg(term, crn, course, who, days="MWF", start="0800", end="0850", stype="Lecture", everyone=None):
    return [term, crn, course, stype, who, everyone or who, days, start, end, "Building", "101"]


def build(tmp_path: Path) -> tuple[dict, dict]:
    rows = [
        # E6: one person, four spellings: "Last, First", "First Last", an id prefix, two people in one cell
        reg("Fall 2024-25", "101", "EECE 210", "Doe, Jane"),
        reg("Spring 2024-25", "102", "EECE 210", "Jane Doe", start="0900", end="0950"),
        reg("Fall 2025-26", "103", "EECE 230", "AB12345: Doe, Jane", start="1000", end="1050"),
        reg("Spring 2025-26", "104", "EECE 230", "Doe, Jane & Roe, Rick", start="1100", end="1150"),
        # E4: the registrar names a lab coordinator (Roe) on a lab course; the department's sheet names Lee
        reg("Fall 2024-25", "201", "EECE 310L", "Roe, Rick", days="M", start="1400", end="1645", stype="Lab"),
        reg("Fall 2026-27", "202", "EECE 310L", "Roe, Rick", days="T", start="1400", end="1645", stype="Lab"),
        reg("Fall 2026-27", "203", "EECE 320", "Roe, Rick", days="TR", start="0800", end="0915"),
        # E5: one coordinator on every final-year project section
        *[reg("Fall 2025-26", str(300 + i), "EECE 501", "Poe, Pat", days="F", start="1500", end="1550") for i in range(6)],
        # held out: must never reach the history
        reg("Spring 2026-27", "401", "EECE 210", "Doe, Jane", start="1200", end="1250"),
    ]
    csv_path = tmp_path / "registrar.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        w.writerows(rows)
    wb = Workbook()
    ws = wb.active
    ws.title = "202710"                                 # the department's Fall 2026-27 sheet
    ws.append(["Department schedule (invented)"])
    ws.append(["CRN", "Course #", "Instructor"])
    ws.append([202, "EECE 310L", "Lee, Lina"])
    ws.append([203, "EECE 320", "Roe, Rick"])
    xlsx = tmp_path / "dept.xlsx"
    wb.save(xlsx)

    hist, prof_x, base = tmp_path / "history.json", tmp_path / "profiles.xlsx", tmp_path / "card_baseline.json"
    run = lambda *a: subprocess.run([sys.executable, *a], cwd=APP, capture_output=True, text=True, check=True)
    run("scripts/history.py", str(csv_path), str(xlsx), str(hist), "Spring 2026-27")
    run("scripts/profiles.py", str(hist), str(prof_x), str(base))
    return json.loads(hist.read_text()), json.loads(base.read_text())


def test_history_merges_name_formats_takes_labs_from_the_department_and_drops_projects(tmp_path):
    hist, base = build(tmp_path)
    profs = {p["name"]: p for p in base["professors"]}

    # held out: the term is listed and none of its sections is used
    assert hist["held_out"] == ["Spring 2026-27"] and "Spring 2026-27" not in hist["terms"]
    assert not any(r["term"] == "Spring 2026-27" for r in hist["records"])

    # E6: four spellings, one person, all four lecture sections
    doe = [n for n in profs if n.startswith("Doe")]
    assert doe == ["Doe, Jane"] and profs["Doe, Jane"]["lecture_sections"] == 4

    # E4: the lab course goes to the department's instructor; the registrar's coordinator gets no lab course
    assert profs["Lee, Lina"]["fields"]["can_teach"] == ["EECE 310L"]
    assert "EECE 310L" not in profs["Roe, Rick"]["fields"]["can_teach"]
    assert profs["Roe, Rick"]["fields"]["can_teach"] == ["EECE 320"]

    # E5: the project coordinator is not a professor with 6 sections a term
    assert not any(n.startswith("Poe") for n in profs)

    # every proposal waits for a person
    assert all(p["status"] == "pending" for p in base["professors"])

"""Excel exports on a small made-up term (no real data)."""

import io

from openpyxl import load_workbook

from core.export_xlsx import cohort_grid, full_schedule, short_time, year_grid


def _ws():
    def row(meeting, course, comp, part, days, s, e, who, secs):
        return {"section": meeting, "meeting": meeting, "sections": secs, "course": course, "component": comp,
                "part": part, "days": days, "start": s, "end": e, "instructor": who}
    rows = [row("EECE 311-1", "EECE 311", "lecture", "lecture", "MWF", 480, 530, "Ann Bee", ["EECE 311-1"]),
            row("EECE 311-2", "EECE 311", "lecture", "lecture", "TR", 570, 645, None, ["EECE 311-2"]),
            row("EECE 340-1", "EECE 340", "lecture", "lecture", "MWF", 480, 530, "Al Bo", ["EECE 340-1"]),
            row("EECE 340-1 lab", "EECE 340", "lab", "lab", "T", 840, 1005, None, ["EECE 340-1"]),
            row("EECE 330-1", "EECE 330", "lecture", "lecture", "TR", 480, 555, "Cy Dee", ["EECE 330-1"])]
    return {"term_name": "Spring 2026-27", "instructors": ["Ann Bee", "Al Bo", "Cy Dee"], "people": {},
            "courses": [{"id": c, "title": "T", "components": [], "sections": [], "seats": {"lecture": 30}}
                        for c in ("EECE 311", "EECE 340", "EECE 330")],
            "planning": {"core_plan": {"CCE E2": ["EECE 311", "EECE 340"], "CSE E2": ["EECE 330"]}},
            "result": {"timetable": rows}}


def test_short_time():
    assert short_time("MWF", 480, 530) == "8-9" and short_time("TR", 480, 555) == "8-9:30"
    assert short_time("TR", 570, 645) == "9:30-11" and short_time("T", 930, 1110) == "3:30-6:30 T"


def test_full_schedule_offerings_grid_and_legend():
    wb = load_workbook(io.BytesIO(full_schedule(_ws())))
    assert wb.sheetnames == ["Offerings", "Major courses", "Legend"]
    off = wb["Offerings"]
    assert off["C4"].value == "Course #" and off["M4"].value == "Time"  # Spring = 202720 layout
    codes = [(off.cell(r, 3).value, off.cell(r, 9).value) for r in range(5, off.max_row + 1)]
    assert sorted(codes) == sorted([("EECE 311", 1), ("EECE 311", 2), ("EECE 340", 1), ("EECE 340L", 1),
                                    ("EECE 330", 1)])  # every section part once, Sec. as a number
    assert off.auto_filter.ref == f"A4:Q{off.max_row}" and off.freeze_panes == "D5"  # filter + freeze after Course #
    assert off["N5"].data_type == "n" and off.column_dimensions["F"].width >= 13     # Min Cap numeric, "Designation" fits
    assert off["C2"].value == "Course Offerings for Spring 2026-27 — draft"
    grid = wb["Major courses"]
    cells = {c.value: c for r in grid.iter_rows() for c in r if c.value}
    assert cells["8-9"].fill.fgColor.rgb.endswith("FF0000")          # 311-1 and 340-1 both MWF 8: same cohort
    assert "Conflicts with EECE 3" in cells["8-9"].comment.text
    times = [c.value for r in grid.iter_rows() for c in r if isinstance(c.value, str) and "-" in c.value]
    assert len(times) == 5                                                # grid total = meetings
    assert cells["330"].fill.fgColor.rgb.endswith("FFC000")              # only CSE E2 takes 330
    legend = [c.value for r in wb["Legend"].iter_rows() for c in r if c.value]
    assert "ABE" in legend and "ABO" in legend and "AB" not in legend     # shared initials get a letter


def test_cohort_file_only_has_that_cohort():
    wb = load_workbook(io.BytesIO(cohort_grid(_ws(), "CSE E2")))
    values = {c.value for r in wb["CSE E2"].iter_rows() for c in r if c.value}
    assert "330" in values and "311" not in values and "340" not in values


def test_mode_in_title_legend_filter_and_one_year_file():
    ws = _ws()
    ws["result"]["solve_mode"] = "students"
    wb = load_workbook(io.BytesIO(full_schedule(ws)))
    assert wb["Offerings"]["C2"].value.endswith("— draft, mode A (Students first)")
    leg = wb["Legend"]
    assert leg["A6"].value == "Initials" and leg.auto_filter.ref.startswith("A6:B") and leg.freeze_panes == "A7"
    ws["planning"]["core_plan"]["CCE E3"] = ["EECE 330"]
    wb = load_workbook(io.BytesIO(year_grid(ws, 2)))
    assert wb.sheetnames == ["2nd Y", "Legend"]
    values = {c.value for r in wb["2nd Y"].iter_rows() for c in r if c.value}
    assert {"311", "340", "330"} <= values and "2nd Y · draft, mode A (Students first)" in values
    assert "3rd Y" not in " ".join(str(v) for v in values)

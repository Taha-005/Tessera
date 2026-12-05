"""Excel exports of a solved timetable (openpyxl, plain code, no LLM).

- full_schedule(): "Offerings" (the registrar's course-offerings layout for the term: Fall = 202710 columns,
  Spring = 202720), "Major courses" (cohort grid, one block per year) and "Legend".
- cohort_grid(): the grid for one cohort only, plus Legend.

Grid colours (the only ones used): red fill = this meeting overlaps another course of the same cohort (a
fixed-slot lab exception included; the note says with what), light blue fill = no instructor yet, orange course
header = only one cohort of that year takes the course.
CRN and Room are left blank: they are not ours to assign.
"""

from __future__ import annotations

import io
import math
import re

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from core.planning import max_seats, norm_code
from core.term import to_hhmm

FONT = "Times New Roman"
RED = PatternFill("solid", fgColor="FF0000")
BLUE = PatternFill("solid", fgColor="BDD7EE")
ORANGE = PatternFill("solid", fgColor="FFC000")
GREY = PatternFill("solid", fgColor="D9D9D9")
HEAD = PatternFill("solid", fgColor="E2EFDA")  # the template's header fill (theme green, tint 0.8)
THICK, THIN = Side(style="medium"), Side(style="thin")
PROGRAMS = ("CCE", "ECE", "CSE")
YEARS = {1: "1st Y", 2: "2nd Y", 3: "3rd Y", 4: "4th Y"}
LEVELS = {1: "First Year", 2: "Second Year", 3: "Third & Fourth Year Elec", 4: "Third & Fourth Year Elec"}
GRAD = "GR & PhD"

# Registrar layouts: column letter -> (header, key). Widths copied from the template sheets.
LAYOUTS = {
    "fall": {"cols": [("A", None, "n"), ("B", "CRNs", "crn"), ("C", "Level", "level"), ("D", "Course #", "code"),
                      ("E", "Title", "title"), ("F", "Cr.", "cr"), ("G", "Sec.", "sec"), ("H", "Major", "major"),
                      ("I", "Restriction on DCU", "restriction"), ("J", None, "day"), ("K", "Time", "time"),
                      ("L", "Room", "room"), ("M", "Minimum Cap", "min"), ("N", "Requested Room Cap", "max"),
                      ("O", "Actual room", None), ("P", "Instructor", "instructor")],
             "widths": {"A": 4.4, "B": 6.7, "C": 21.1, "D": 19.3, "E": 38.4, "F": 6.9, "G": 5.7, "H": 19.4,
                        "J": 7.9, "K": 13.4, "L": 13.9, "M": 9.4, "N": 14.1, "O": 15.7, "P": 33.3},
             "title_col": "D"},
    "spring": {"cols": [("A", None, "n"), ("B", "Level", "level"), ("C", "Course #", "code"), ("D", "CRN", "crn"),
                        ("E", "Title", "title"), ("F", "Designation", None), ("G", "Notes EL", None), ("H", "Cr.", "cr"),
                        ("I", "Sec.", "sec"), ("J", "Major", "major"), ("K", "Restriction on DCU", "restriction"),
                        ("L", "Day", "day"), ("M", "Time", "time"), ("N", "Min Cap", "min"), ("O", "Max Cap", "max"),
                        ("P", "Room ", "room"), ("Q", "Instructor ", "instructor")],
               "widths": {"A": 4.4, "B": 22.0, "C": 21.4, "D": 10.1, "E": 44.6, "F": 6.9, "G": 15.6, "H": 4.3,
                          "I": 4.3, "J": 19.6, "K": 24.4, "L": 10.3, "M": 11.9, "N": 6.4, "O": 8.0, "P": 13.1, "Q": 28.1},
               "title_col": "C"},
}
PART_ORDER = {"lecture": 0, "recitation": 1, "lab": 2}


# ------------------------------------------------------------------ small helpers


def season(term_name: str) -> str:
    return "fall" if "fall" in (term_name or "").lower() else "spring"


def _h(m: int, up: bool = False) -> str:
    """Minutes -> 12-hour short form: 480 -> "8", 570 -> "9:30". up=True rounds up to :00 / :30."""
    if up:
        m = math.ceil(m / 30) * 30
    h, mm = divmod(m, 60)
    h = h - 12 if h > 12 else h
    return f"{h}" if mm == 0 else f"{h}:{mm:02d}"


def short_time(days: str, start: int, end: int) -> str:
    """MWF 8:00-8:50 -> "8-9", TR 8:00-9:15 -> "8-9:30"; other day patterns add the days ("3:30-6:30 T")."""
    t = f"{_h(start)}-{_h(end, up=True)}"
    return t if days in ("MWF", "TR") else f"{t} {days}"


def registrar_time(start: int, end: int) -> str:
    return f" {to_hhmm(start).lstrip('0')}-{to_hhmm(end).lstrip('0')} "


def initials(ws: dict) -> dict[str, str]:
    """Display name -> initials (first + last name). Two people with the same initials get one more letter of
    the last name each."""
    def parts(n):
        p = (ws.get("people") or {}).get(n) or {}
        first, last = p.get("first") or "", p.get("last") or ""
        if not last:
            words = [w for w in re.split(r"[\s,.]+", n) if w]
            first, last = (words[0], words[-1]) if len(words) > 1 else ("", n)
        return first, last
    base = {}
    for n in ws["instructors"]:
        f, l_ = parts(n)
        base[n] = ((f[:1] + l_[:1]) or n[:2]).upper()
    out = {}
    for n, b in base.items():
        if list(base.values()).count(b) > 1:
            f, l_ = parts(n)
            out[n] = (f[:1] + l_[:2]).upper() if l_ else b
        else:
            out[n] = b
    return out


def full_name(ws: dict, n: str) -> str:
    p = (ws.get("people") or {}).get(n) or {}
    return f"{p['last']}, {p['first']}" if p.get("last") and p.get("first") else n


def _cohorts(ws: dict) -> dict[str, list[str]]:
    """Cohort ("CCE E2") -> offered course ids it takes."""
    plan = ws.get("planning") or {}
    offered = {c["id"] for c in ws["courses"]}
    outside = {norm_code(c) for c in plan.get("outside", [])}
    return {k: [c for c in dict.fromkeys(norm_code(x) for x in v) if c in offered and c not in outside]
            for k, v in (plan.get("core_plan") or {}).items()}


def _year(cohort: str) -> int:
    m = re.search(r"E(\d)", cohort)
    return int(m.group(1)) if m else 4


def _number(cid: str) -> int:
    m = re.search(r"\d{3}", cid)
    return int(m.group()) if m else 0


def _overlaps(rows: list[dict], cohorts: dict[str, list[str]]) -> dict[str, set[str]]:
    """Meeting id -> courses of the same cohort it overlaps (labs and fixed-slot labs included)."""
    by_course: dict[str, list[dict]] = {}
    for r in rows:
        by_course.setdefault(r["course"], []).append(r)
    out: dict[str, set[str]] = {}
    for courses in cohorts.values():
        for i, x in enumerate(courses):
            for y in courses[i + 1:]:
                for a in by_course.get(x, []):
                    for b in by_course.get(y, []):
                        if set(a["days"]) & set(b["days"]) and a["start"] < b["end"] and b["start"] < a["end"]:
                            out.setdefault(a["meeting"], set()).add(f"{y} ({b['part']} {short_time(b['days'], b['start'], b['end'])})")
                            out.setdefault(b["meeting"], set()).add(f"{x} ({a['part']} {short_time(a['days'], a['start'], a['end'])})")
    return out


def _num(v):
    """Whole numbers as numbers ("3" -> 3), so Excel filters and sorts them (no green triangles)."""
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


MODE_NAMES = {"students": "A (Students first)", "professors_first": "B (Professors first)",
              "students_profs": "students + professors"}


def draft_label(ws: dict, sep: str = "") -> str:
    """"draft, mode A (Students first)" for the result being exported ("" before any solve)."""
    res = ws.get("result") or {}
    mode = res.get("solve_mode") or res.get("mode")
    if not res.get("timetable"):
        return ""
    return f"{sep}draft" + (f", mode {MODE_NAMES[mode]}" if mode in MODE_NAMES else "")


# ------------------------------------------------------------------ Offerings


def offering_rows(ws: dict, rows: list[dict]) -> list[dict]:
    """One row per (section, part) in registrar order: grouped by level, then course, section, part."""
    cohorts = _cohorts(ws)
    takers: dict[str, list[str]] = {}
    for k, cs in cohorts.items():
        for c in cs:
            takers.setdefault(c, []).append(k)
    courses = {c["id"]: c for c in ws["courses"]}
    out = []
    for r in rows:
        c = courses.get(r["course"], {})
        who = takers.get(r["course"], [])
        level = LEVELS[min(_year(k) for k in who)] if who else (GRAD if _number(r["course"]) >= 500 else LEVELS[3])
        suffix = {"recitation": "r", "lab": "L"}.get(r["component"], "")
        code = r["course"] if r["course"].endswith("L") and suffix == "L" else r["course"] + suffix
        seats = c.get("seats") or {}
        for sid in r.get("sections") or [r["section"]]:
            out.append({"level": level, "code": code, "title": c.get("title") or "", "cr": None,
                        "sec": _num(sid.rsplit("-", 1)[-1]), "course": r["course"], "part": PART_ORDER.get(r["component"], 3),
                        "major": "-".join(p for p in PROGRAMS if any(k.startswith(p) for k in who)),
                        "restriction": "; ".join(sorted({f"E{_year(k)}-" + "-".join(p for p in PROGRAMS if f"{p} E{_year(k)}" in who)
                                                         for k in who})),
                        "day": ",".join(r["days"]), "time": registrar_time(r["start"], r["end"]),
                        "min": seats.get(r["part"]), "max": max_seats(c).get(r["part"]),
                        "instructor": full_name(ws, r["instructor"]) if r.get("instructor") else "",
                        "crn": None, "room": None, "section": sid})
    order = [LEVELS[1], LEVELS[2], LEVELS[3], GRAD]
    out.sort(key=lambda x: (order.index(x["level"]), x["course"], x["sec"] if isinstance(x["sec"], int) else 0, x["part"]))
    return out


def _offerings(wb: Workbook, ws: dict, rows: list[dict]) -> None:
    lay = LAYOUTS[season(ws.get("term_name", ""))]
    sh = wb.create_sheet("Offerings")
    bold, plain = Font(name=FONT, bold=True, size=11), Font(name=FONT, size=10)
    sh[f"{lay['title_col']}1"] = "Department of Electrical and Computer Engineering"
    sh[f"{lay['title_col']}2"] = f"Course Offerings for {ws.get('term_name') or 'this term'}{draft_label(ws, ' — ')}"
    sh[f"{lay['title_col']}1"].font = sh[f"{lay['title_col']}2"].font = bold
    for col, head, _ in lay["cols"]:
        cell = sh[f"{col}4"]
        cell.value, cell.font, cell.fill = head, bold, HEAD
    sh.row_dimensions[4].height = 18
    for col, head, _ in lay["cols"]:  # wide enough for the header text (bold), never narrower than the template
        need = 1.25 * len(head or "") + 2
        sh.column_dimensions[col].width = max(lay["widths"].get(col, 8), need)
    found = offering_rows(ws, rows)
    last_col = lay["cols"][-1][0]
    sh.auto_filter.ref = f"A4:{last_col}{4 + max(1, len(found))}"
    code_col = next(c for c, h, _ in lay["cols"] if h == "Course #")
    sh.freeze_panes = f"{chr(ord(code_col) + 1)}5"  # under the header, after Course #
    for i, o in enumerate(found, start=1):
        for col, _, key in lay["cols"]:
            if not key:
                continue
            v = i if key == "n" else o.get(key)
            if key in ("cr", "sec", "min", "max"):
                v = _num(v)
            cell = sh[f"{col}{4 + i}"]
            cell.value = v
            cell.font = Font(name=FONT, size=8 if key == "n" else 10, bold=key == "sec")
            if key == "n":
                cell.alignment = Alignment(horizontal="center")
        _ = plain


# ------------------------------------------------------------------ grid


def _grid(sh, ws: dict, rows: list[dict], only: str | None, ini: dict[str, str], notes: list[str],
          year_only: int | None = None) -> int:
    """Write the cohort grid on sheet `sh` (one block per year). Returns the number of section lines written."""
    cohorts = everyone = _cohorts(ws)
    if only:
        cohorts = {only: cohorts.get(only, [])}
    if year_only:
        cohorts = {k: v for k, v in cohorts.items() if _year(k) == year_only}
    clash = _overlaps(rows, cohorts)
    by_course: dict[str, list[dict]] = {}
    for r in rows:
        by_course.setdefault(r["course"], []).append(r)
    bold = Font(name=FONT, bold=True, size=11)
    norm = Font(name=FONT, size=11)
    line, lines = 1, 0
    for year in sorted({_year(k) for k in cohorts}):
        mine = {k: v for k, v in cohorts.items() if _year(k) == year}
        courses = sorted({c for v in mine.values() for c in v if not (c.endswith("L") and c[:-1] in v)},
                         key=lambda c: (-sum(c in v for v in mine.values()), c))
        if not courses:
            continue
        # columns: per course, the lecture (2 cols: time, initials), then each lab / recitation part (2 cols each)
        cols: list[tuple[str, str, list[dict]]] = []
        for c in courses:
            parts: dict[str, list[dict]] = {}
            for r in by_course.get(c, []) + by_course.get(c + "L", []):
                parts.setdefault(r["part"] if r["course"] == c else "lab", []).append(r)
            order = sorted(parts, key=lambda p: PART_ORDER.get(parts[p][0]["component"], 3))
            for p in order:
                cols.append((c, p, sorted(parts[p], key=lambda r: (r["start"], r["days"], r["meeting"]))))
        width = 2 * len(cols)
        title = sh.cell(line, 1, YEARS.get(year, f"E{year}") + draft_label(ws, " · "))
        title.font = bold
        for j in range(1, width + 1):
            sh.cell(line, j).fill = GREY
        line += 2
        head, num, first = line, line + 1, line + 2
        col, tall = 1, 1
        max_rows = 0
        for c, p, rs in cols:
            lecture = bool(rs) and rs[0]["component"] == "lecture" and rs[0]["course"] == c
            who = [k.split()[0] for k, v in everyone.items() if _year(k) == year and c in v]  # all cohorts of the year
            if lecture:
                box = sh.cell(head, col, "\n".join(x for x in PROGRAMS if x in who))
                box.alignment = Alignment(wrap_text=True, vertical="bottom", horizontal="center")
                sh.merge_cells(start_row=head, start_column=col, end_row=head, end_column=col + 1)
                n = sh.cell(num, col, c.replace("EECE ", ""))
            else:
                tag = {"recitation": "r", "lab": "L"}.get(rs[0]["component"], "") if rs and rs[0]["course"] == c else ""
                tag = "L" if rs and rs[0]["course"] != c else tag
                n = sh.cell(num, col, c.replace("EECE ", "") + tag)
            sh.merge_cells(start_row=num, start_column=col, end_row=num, end_column=col + 1)
            n.font, n.alignment = bold, Alignment(horizontal="center")
            for j in (col, col + 1):
                sh.cell(head, j).fill = GREY
                sh.cell(head, j).border = Border(top=THICK, left=THICK if j == col else None,
                                                 right=THICK if j == col + 1 else None)
                sh.cell(num, j).border = Border(top=THIN, bottom=THICK, left=THIN if j == col else None,
                                                right=THIN if j == col + 1 else None)
                if lecture and len(who) == 1:
                    sh.cell(num, j).fill = ORANGE
            tall = max(tall, len(who))
            sh.row_dimensions[head].height = 15 * max(1, tall)
            # lines: grouped "count / time" in the first year, else one per meeting
            entries = []
            if year == 1:
                groups: dict[tuple, list[dict]] = {}
                for r in rs:
                    groups.setdefault((r["days"], r["start"], r["end"]), []).append(r)
                for (d, s, e), g in groups.items():
                    names = {r.get("instructor") for r in g}
                    entries.append((f"{len(g)} / {short_time(d, s, e)}", ini.get(next(iter(names)), "") if len(names) == 1 and None not in names else "", g))
            else:
                entries = [(short_time(r["days"], r["start"], r["end"]), ini.get(r.get("instructor"), "") if r.get("instructor") else "", [r]) for r in rs]
            for i, (t, who_ini, g) in enumerate(entries):
                a, b = sh.cell(first + i, col, t), sh.cell(first + i, col + 1, who_ini)
                a.font = b.font = norm
                a.alignment = Alignment(horizontal="right")
                hit = sorted({x for r in g for x in clash.get(r["meeting"], ())})
                if any(not r.get("instructor") and r["component"] == "lecture" for r in g):  # TA parts: no teacher expected
                    b.fill = BLUE
                    if not who_ini:
                        a.fill = BLUE
                if hit:
                    a.fill = RED
                    a.comment = Comment("Conflicts with " + ", ".join(hit), "Tessera")
                    notes.append(f"{c} {t}: conflicts with {', '.join(hit)}")
                lines += len(g)
            max_rows = max(max_rows, len(entries))
            col += 2
        for j in range(1, width + 1):
            sh.column_dimensions[sh.cell(1, j).column_letter].width = 10 if j % 2 else 6
        line = first + max_rows + 2
    return lines


def _legend(wb: Workbook, ws: dict, ini: dict[str, str], notes: list[str], used: set[str]) -> None:
    sh = wb.create_sheet("Legend")
    bold = Font(name=FONT, bold=True, size=11)
    sh["A1"], sh["A1"].font = "Colours", bold
    for i, (fill, text) in enumerate([(RED, "Red cell: conflicts with another course of the same cohort (allowed lab exceptions included); the cell note says which"),
                                      (BLUE, "Light blue cell: no instructor assigned yet"),
                                      (ORANGE, "Orange course header: only one cohort of that year takes it (it can share slots with other cohorts' courses)")], start=2):
        sh.cell(i, 1).fill = fill
        sh.cell(i, 2, text)
    r = 6
    sh.cell(r, 1, "Initials").font = bold
    sh.cell(r, 2, "Name").font = bold
    sh.cell(r, 1).fill = sh.cell(r, 2).fill = HEAD
    base = {}
    for n, x in ini.items():
        base.setdefault(x[:2], []).append(n)
    for n in sorted(ini, key=lambda n: ini[n]):
        if n not in used:
            continue
        r += 1
        extra = " (extra letter: initials shared)" if len(base[ini[n][:2]]) > 1 else ""
        sh.cell(r, 1, ini[n])
        sh.cell(r, 2, full_name(ws, n) + extra)
    sh.auto_filter.ref = f"A6:B{max(r, 7)}"
    sh.freeze_panes = "A7"
    if notes:
        r += 2
        sh.cell(r, 1, "Conflicts").font = bold
        for x in notes:
            r += 1
            sh.cell(r, 2, x)
    sh.column_dimensions["A"].width = 10
    sh.column_dimensions["B"].width = 90


def _rows(ws: dict) -> list[dict]:
    res = ws.get("result") or {}
    rows = res.get("timetable")
    if not rows:
        raise ValueError("Solve first: there is no timetable to export.")
    return rows


def _save(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def full_schedule(ws: dict) -> bytes:
    rows = _rows(ws)
    wb = Workbook()
    wb.remove(wb.active)
    _offerings(wb, ws, rows)
    ini, notes = initials(ws), []
    _grid(wb.create_sheet("Major courses"), ws, rows, None, ini, notes)
    _legend(wb, ws, ini, notes, {r["instructor"] for r in rows if r.get("instructor")})
    return _save(wb)


def cohort_grid(ws: dict, cohort: str) -> bytes:
    rows = _rows(ws)
    if cohort not in _cohorts(ws):
        raise ValueError(f"unknown cohort {cohort!r}")
    wb = Workbook()
    wb.remove(wb.active)
    ini, notes = initials(ws), []
    _grid(wb.create_sheet(cohort), ws, rows, cohort, ini, notes)
    courses = set(_cohorts(ws)[cohort])
    used = {r["instructor"] for r in rows if r.get("instructor") and (r["course"] in courses or r["course"][:-1] in courses)}
    _legend(wb, ws, ini, notes, used)
    return _save(wb)


def year_grid(ws: dict, year: int) -> bytes:
    """One year's "Major courses" grid (all its cohorts side by side, other departments' courses they take
    included), plus Legend."""
    rows = _rows(ws)
    if not any(_year(k) == year and v for k, v in _cohorts(ws).items()):
        raise ValueError(f"no cohort courses for year {year}")
    wb = Workbook()
    wb.remove(wb.active)
    ini, notes = initials(ws), []
    _grid(wb.create_sheet(YEARS.get(year, f"E{year}")), ws, rows, None, ini, notes, year_only=year)
    courses = {c for k, v in _cohorts(ws).items() if _year(k) == year for c in v}
    used = {r["instructor"] for r in rows if r.get("instructor") and (r["course"] in courses or r["course"][:-1] in courses)}
    _legend(wb, ws, ini, notes, used)
    return _save(wb)

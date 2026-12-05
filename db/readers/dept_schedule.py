"""Department term schedule (.xlsx, the department's own layout) -> sections, meetings, teaching.

Columns are found by header name through HEADERS below (the real headers will be adjusted there only).
Title rows above the header are skipped. The term is the one chosen at upload (the sheet's title can be
wrong). Summer terms are refused.

Row kinds, from the course cell:
- `EECE 210`            lecture row of lecture course 210 (a section; its instructor = who taught)
- `EECE 321L`           lab course 321L (a section; its instructor = who taught)
- `EECE 210r`           recitation meeting of a 210 section
- `EECE 230 lab`        lab meeting inside lecture course 230 (not lab course 230L)
- `EL`, `AL`, `EECE AL`, `EECE 210 EL`   active-learning row: its day is added to that section's lecture
                        days (WF + M -> MWF); its room and instructor are ignored
- `EECE 455/632`, `EECE 433/CMPS 244`    the first code is the section's course; the pair is a cross-list
- `EECE 480L (by license only 20)`        the text in brackets goes to section.note

Bad CRNs (not 5 digits) and non-numeric cells (`x` in credits) are reported, never guessed. Re-reading
the same document replaces only that document's rows.

Times (data foundation B7): files written on a 12-hour clock are read too. An hour 1-7 is afternoon
(1:00-2:15 -> 13:00-14:15; 12:30-1:45 -> 12:30-13:45); every converted time is listed in the preview under
`converted`, "converted, please check". The Level column is kept as written in `section.level`.
"""

from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from db import history
from db import reference as ref
from db.errors import Refused
from db.models import Document, Meeting, Section, Teaching, Term
from db.readers.common import find_header, fold, text, whole, workbook_rows

# The ONE place where column headers are named (folded: case, spaces and dots ignored).
HEADERS = {
    "crn": ["CRNs", "CRN"],
    "level": ["Level"],
    "course": ["Course #", "Course", "Course No", "Course Number"],
    "title": ["Title", "Course Title"],
    "credits": ["Cr.", "Credits", "Credit"],
    "section": ["Sec.", "Section"],
    "major": ["Major"],
    "restriction": ["Restriction on DCU", "Restriction"],
    "days": ["Day", "Days"],
    "time": ["Time"],
    "room": ["Room"],
    "min_cap": ["Minimum Cap", "Min Cap"],
    "max_cap": ["Requested Room Cap", "Max Cap"],
    "instructor": ["Instructor", "Instructors"],
}
REQUIRED = ["crn", "course", "time"]

PREFIX = r"([A-Za-z]{2,5})"
NUM = r"(\d{3})"
ACTIVE = re.compile(rf"^(?:{PREFIX}\s+)?(?:{NUM}([A-Za-z]?)\s+)?(EL|AL)$", re.I)
LAB_MEETING = re.compile(rf"^(?:{PREFIX}\s*)?{NUM}\s+lab$", re.I)
RECITATION = re.compile(rf"^(?:{PREFIX}\s*)?{NUM}\s*r$", re.I)
PLAIN = re.compile(rf"^(?:{PREFIX}\s*-?\s*)?{NUM}([A-Za-z]?)$")
TIME = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?$")
TEACHER_SPLIT = re.compile(r"\s*(?:/|&|;|\n|\band\b)\s*", re.I)


def _code(prefix: str | None, number: str, letter: str = "", default: str = "EECE") -> str:
    return f"{(prefix or default).upper()} {number}{letter.upper()}"


def parse_course(cell: str) -> dict:
    """What a course cell says: {kind, course, also, note}. kind: section / recitation / lab_meeting /
    active / bad."""
    notes = [n.strip() for n in re.findall(r"\(([^)]*)\)", cell) if n.strip()]
    t = " ".join(re.sub(r"\([^)]*\)", " ", cell).split())
    out = {"kind": "bad", "course": None, "also": [], "note": "; ".join(notes) or None}
    if m := ACTIVE.match(t):
        prefix, num, letter, _ = m.groups()
        if prefix and prefix.upper() in ("EL", "AL") and not num:
            return out
        return {**out, "kind": "active", "course": _code(prefix, num, letter) if num else None}
    if m := LAB_MEETING.match(t):
        return {**out, "kind": "lab_meeting", "course": _code(m.group(1), m.group(2))}
    if m := RECITATION.match(t):
        return {**out, "kind": "recitation", "course": _code(m.group(1), m.group(2))}
    parts = [p.strip() for p in t.split("/")]
    m = PLAIN.match(parts[0])
    if not m:
        return out
    first = _code(m.group(1), m.group(2), m.group(3))
    also = []
    for p in parts[1:]:
        mm = PLAIN.match(p)
        if not mm:
            return out
        also.append(_code(mm.group(1), mm.group(2), mm.group(3), default=first.split()[0]))
    return {**out, "kind": "section", "course": first, "also": also}


def parse_time(cell: str) -> tuple[str, str]:
    m = TIME.match(cell.strip())
    if not m:
        raise Refused(f"time {cell!r} is not like 8:00-8:50")
    h1, m1, h2, m2 = int(m.group(1)), int(m.group(2) or 0), int(m.group(3)), int(m.group(4) or 0)
    start, end = f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"
    if not (7 <= h1 <= 22 and 7 <= h2 <= 23 and m1 < 60 and m2 < 60) or start >= end:
        raise Refused(f"time {cell!r} is not a 24-hour range between 07:00 and 23:00")
    return start, end


AFTERNOON = range(1, 8)   # a 12-hour file's 1:00 to 7:59 are afternoon hours (no class starts before 8:00)


def read_time(cell: str) -> tuple[str, str, bool]:
    """A department file's time cell -> (start, end, converted). 24-hour times as they are; an hour 1-7 is a
    12-hour afternoon hour (+12). Then the same checks as `parse_time`."""
    m = TIME.match(cell.strip())
    if not m:
        raise Refused(f"time {cell!r} is not like 8:00-8:50")
    h1, h2 = int(m.group(1)), int(m.group(3))
    converted = h1 in AFTERNOON or h2 in AFTERNOON
    if not converted:
        return (*parse_time(cell), False)
    h1, h2 = h1 + 12 * (h1 in AFTERNOON), h2 + 12 * (h2 in AFTERNOON)
    start, end = parse_time(f"{h1}:{m.group(2) or '00'}-{h2}:{m.group(4) or '00'}")
    return start, end, True


def split_room(cell: str) -> tuple[str | None, str | None]:
    """'RGB 301' -> ('RGB', '301'); one word -> (None, word)."""
    t = cell.strip()
    if not t:
        return None, None
    m = re.match(r"^(.*\S)\s+(\S+)$", t)
    return (m.group(1), m.group(2)) if m else (None, t)


def _days_column(rows: list[tuple], header_row: int, cols: dict) -> None:
    """No 'Day' header: the unnamed column right before Time holds the days."""
    if "days" not in cols and cols["time"] > 0 and not fold(rows[header_row][cols["time"] - 1]):
        cols["days"] = cols["time"] - 1


def parse(data: bytes) -> dict:
    """The whole file read into sections (with meetings and teachers), problems and notes. Writes nothing."""
    sheets = workbook_rows(data)
    sections: list[dict] = []
    problems: list[dict] = []
    notes: list[str] = []
    converted: list[dict] = []
    read_sheets = []
    for sheet, rows in sheets.items():
        found = find_header(rows, HEADERS, REQUIRED)
        if not found:
            continue
        hi, cols = found
        _days_column(rows, hi, cols)
        read_sheets.append({"sheet": sheet, "header_row": hi + 1,
                            "columns": {k: (text(rows[hi][j]) or "(no header)") for k, j in cols.items()}})
        _read_sheet(sheet, rows[hi + 1:], hi + 2, cols, sections, problems, notes, converted)
    if not read_sheets:
        raise Refused("no sheet has the CRN, Course # and Time columns")
    if len(sheets) > len(read_sheets):
        notes.append("sheets without a schedule header were skipped: "
                     + ", ".join(n for n in sheets if n not in {r['sheet'] for r in read_sheets}))
    return {"read_from": read_sheets, "sections": sections, "problems": problems, "notes": notes,
            "converted": converted}


def _read_sheet(sheet: str, rows: list[tuple], first_row: int, cols: dict, sections: list[dict],
                problems: list[dict], notes: list[str], converted: list[dict]) -> None:
    by_crn = {s["crn"]: s for s in sections}
    by_key = {(s["course"], s["number"]): s for s in sections}
    last: dict | None = None  # the section the rows below belong to

    def cell(r, k):
        return text(r[cols[k]]) if k in cols and cols[k] < len(r) else ""

    for n, r in enumerate(rows, start=first_row):
        where = {"sheet": sheet, "row": n}
        course_cell = cell(r, "course")
        if not course_cell:
            if cell(r, "crn") or cell(r, "time") or cell(r, "instructor"):
                problems.append({**where, "problem": "row with no course code; not read"})
            continue
        what = parse_course(course_cell)
        if what["kind"] == "bad":
            problems.append({**where, "problem": f"course {course_cell!r} is not a code this reader knows"})
            last = None
            continue
        crn, number = cell(r, "crn"), cell(r, "section") or None
        meeting = {"row": n, "days": None, "start": None, "end": None, "building": None, "room": None}
        try:
            if cell(r, "time"):
                meeting["start"], meeting["end"], conv = read_time(cell(r, "time"))
                if conv:
                    converted.append({**where, "time": cell(r, "time"), "read_as": f"{meeting['start']}-{meeting['end']}",
                                      "note": "converted, please check"})
                if not cell(r, "days"):
                    raise Refused("a time with no days")
                meeting["days"] = history.norm_days(cell(r, "days"))
            elif cell(r, "days"):
                raise Refused("days with no time")
        except Refused as e:
            problems.append({**where, "problem": f"{e}; the meeting is kept without a time"})
            meeting.update(days=None, start=None, end=None)
        meeting["building"], meeting["room"] = split_room(cell(r, "room"))

        if what["kind"] == "active":
            target = (by_key.get((what["course"], number)) if what["course"] and number else None) \
                or (last if not what["course"] or (last and last["course"] == what["course"]) else None)
            lect = next((m for m in (target or {}).get("meetings", []) if m["kind"] in ("lecture", "lab")), None)
            if not lect or not lect["days"] or not meeting["days"]:
                problems.append({**where, "problem": f"active-learning row {course_cell!r}: no lecture with days "
                                                     "above it to add its day to"})
                continue
            lect["days"] = "".join(d for d in history.DAYS if d in lect["days"] + meeting["days"])
            if (meeting["start"], meeting["end"]) != (lect["start"], lect["end"]):
                notes.append(f"row {n}: active-learning time {meeting['start']}-{meeting['end']} differs from the "
                             f"lecture's {lect['start']}-{lect['end']}; only its day was used")
            continue

        if what["kind"] in ("recitation", "lab_meeting"):
            kind = "recitation" if what["kind"] == "recitation" else "lab"
            target = by_crn.get(crn) if by_crn.get(crn, {}).get("course") == what["course"] else None
            target = target or by_key.get((what["course"], number))
            if not target and last and last["course"] == what["course"]:
                target = last
            if not target:
                problems.append({**where, "problem": f"{course_cell!r}: no {what['course']} section above it"})
                continue
            if crn and crn != target["crn"]:
                notes.append(f"row {n}: {kind} of {what['course']} has its own CRN {crn}; stored as a meeting of "
                             f"section CRN {target['crn']}")
            target["meetings"].append({**meeting, "kind": kind})
            continue

        # a section row: a lecture course's lecture row or a lab course's row
        if not re.fullmatch(r"\d{5}", crn):
            problems.append({**where, "problem": f"CRN {crn!r} is not 5 digits; row not read"})
            last = None
            continue
        kind = "lab" if what["course"].endswith("L") else "lecture"
        teachers = list(dict.fromkeys(" ".join(t.split()) for t in TEACHER_SPLIT.split(cell(r, "instructor"))
                                      if t.strip()))
        if crn in by_crn:
            sec = by_crn[crn]
            if sec["course"] != what["course"]:
                problems.append({**where, "problem": f"CRN {crn} is already used by {sec['course']} (row "
                                                     f"{sec['row']}); row not read"})
                last = None
                continue
            sec["meetings"].append({**meeting, "kind": kind})
            sec["teachers"] += [t for t in teachers if t not in sec["teachers"]]
            last = sec
            continue
        nums = {}
        for key, label in (("credits", "credits"), ("min_cap", "minimum cap"), ("max_cap", "maximum cap")):
            try:
                nums[key] = whole(cell(r, key), label)
            except Refused as e:
                problems.append({**where, "problem": f"{e}; left empty"})
                nums[key] = None
        sec = {"row": n, "crn": crn, "course": what["course"], "also": what["also"], "note": what["note"],
               "title": cell(r, "title") or None, "number": number, "major": cell(r, "major") or None,
               "level": cell(r, "level") or None,
               "restriction": cell(r, "restriction") or None, "kind": kind, **nums,
               "meetings": [{**meeting, "kind": kind}], "teachers": teachers}
        sections.append(sec)
        by_crn[crn] = sec
        by_key.setdefault((sec["course"], number), sec)
        last = sec


def _check_term(s: Session, doc: Document) -> Term:
    term = ref.get_term(s, doc.term_id)
    if term.season == "summer":
        raise Refused("summer terms are not read (the department schedule reader covers fall and spring)")
    return term


def _plan(s: Session, doc: Document, data: bytes) -> dict:
    term = _check_term(s, doc)
    p = parse(data)
    taken = dict(s.execute(select(Section.crn, Section.document_id)
                           .where(Section.term_id == term.id, Section.document_id.is_not(doc.id)
                                  | Section.document_id.is_(None))).all())
    keep = []
    for sec in p["sections"]:
        if sec["crn"] in taken:
            p["problems"].append({"row": sec["row"], "problem": f"CRN {sec['crn']} is already stored for "
                                                               f"{term.id} from document {taken[sec['crn']]}; row not read"})
        else:
            keep.append(sec)
    p["sections"] = keep
    codes = {c for sec in keep for c in [sec["course"], *sec["also"]]}
    p["new_courses"] = sorted(c for c in codes if not ref.course_info(s, c))
    p["cross_lists"] = sorted({tuple(sorted((sec["course"], a))) for sec in keep for a in sec["also"]
                               if a != sec["course"]})
    p["term"] = term.id
    return p


def preview(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(s, doc, data)
    return {"term": p["term"], "read_from": p["read_from"], "sections": len(p["sections"]),
            "meetings": sum(len(x["meetings"]) for x in p["sections"]),
            "teaching": sum(len(x["teachers"]) for x in p["sections"]), "new_courses": p["new_courses"],
            "cross_lists": [list(c) for c in p["cross_lists"]], "problems": p["problems"], "notes": p["notes"],
            "converted": p["converted"],
            "rows": [{"crn": x["crn"], "course": x["course"], "section": x["number"], "level": x["level"],
                      "teachers": x["teachers"],
                      "meetings": [f"{m['kind']} {m['days'] or '-'} {m['start'] or ''}-{m['end'] or ''}".strip()
                                   for m in x["meetings"]]} for x in p["sections"]]}


def save(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(s, doc, data)
    for table in (Teaching, Meeting, Section):  # re-reading replaces only this document's rows
        s.execute(delete(table).where(table.document_id == doc.id))
    s.flush()
    linked = 0
    for x in p["sections"]:
        for code in [x["course"], *x["also"]]:
            ref.ensure_course(s, code, x["title"], x["credits"], by="import", document_id=doc.id)
        for a in x["also"]:
            if a != x["course"]:
                ref.ensure_cross_list(s, p["term"], x["course"], a, document_id=doc.id)
        sec = history.add_section(s, p["term"], x["crn"], x["course"], document_id=doc.id, number=x["number"],
                                  min_cap=x["min_cap"], max_cap=x["max_cap"], reserved_for=x["major"],
                                  restriction=x["restriction"], note=x["note"], level=x["level"])
        for m in x["meetings"]:
            history.add_meeting(s, sec, m["kind"], m["days"], m["start"], m["end"], document_id=doc.id,
                                building=m["building"], room=m["room"])
        for name in x["teachers"]:
            t = history.add_teaching(s, sec, name, document_id=doc.id)
            linked += t.person_id is not None
    return {"term": p["term"], "sections": len(p["sections"]),
            "meetings": sum(len(x["meetings"]) for x in p["sections"]),
            "teaching": sum(len(x["teachers"]) for x in p["sections"]), "teaching_linked": linked,
            "courses_created": p["new_courses"], "cross_lists": [list(c) for c in p["cross_lists"]],
            "problems": p["problems"], "notes": p["notes"], "converted": p["converted"]}

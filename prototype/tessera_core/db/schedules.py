"""Saved schedules: numbered versions of a term's timetable, one row per meeting in the department's layout.

- Tessera versions are saved from a solver result (the shape core/solve.py returns: `timetable` rows,
  `assignment`, `check`) together with the inputs that were solved.
- Department versions are built from the term's history (stage 5 data).
- Approving freezes a version (SQLite triggers refuse any change) and makes it the term's approved version;
  the previously approved one stays. Drafts can be deleted.
- compare(a, b): cohort clashes and clash-free combinations, instructor loads, MWF/TR split, lectures after
  17:00, sections that moved or changed teacher.
- Export writes the department's Excel layout (columns of the Fall 202710 sample); "export saves first".
"""

from __future__ import annotations

import io
import os
import re
import subprocess
from itertools import combinations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.export_xlsx import FONT, HEAD, LAYOUTS, _num, offering_rows
from db import changes
from db.engine import ROOT
from db.errors import NotFound, Refused
from db.models import (Course, DeptCorePlan, LabCourse, LectureCourse, Meeting, Person, ScheduleRow, ScheduleVersion,
                       Section, Teaching, Term)
from db.reference import get_term, match_person, now_iso
from db.readers.dept_schedule import parse_time

# The solver's mode names -> the department's A/B (as core/export_xlsx.MODE_NAMES and the Solve tab name them).
# "students_profs" (one-pass compromise), "weights" and "preferences_first" are neither A nor B.
MODES = {"students": "A", "professors_first": "B"}
PARTS = {0: "lecture", 1: "recitation", 2: "lab"}
ROW_FIELDS = ("crn", "level", "course", "base_course", "part", "title", "credits", "section", "major", "restriction",
              "days", "start", "end", "room", "min_cap", "max_cap", "instructor", "instructor_name")


def solver_commit() -> str | None:
    """The code version that solved (TESSERA_COMMIT, else `git rev-parse HEAD`, else None)."""
    if os.environ.get("TESSERA_COMMIT"):
        return os.environ["TESSERA_COMMIT"]
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


# ------------------------------------------------------------------ saving


def _version(s: Session, version_id: int) -> ScheduleVersion:
    v = s.get(ScheduleVersion, version_id)
    if not v:
        raise NotFound(f"unknown schedule version {version_id}")
    return v


def save_version(s: Session, term_id: str, rows: list[dict], origin: str, mode: str | None = None,
                 inputs: dict | None = None, seed: int | None = None, time_limit: float | None = None,
                 check: dict | None = None, created_by: int | None = None, note: str | None = None,
                 commit: str | None = None) -> ScheduleVersion:
    """A new draft version (next number for the term) with its rows."""
    get_term(s, term_id)
    number = (s.scalar(select(func.max(ScheduleVersion.number)).where(ScheduleVersion.term_id == term_id)) or 0) + 1
    v = ScheduleVersion(term_id=term_id, number=number, origin=origin, mode=mode, status="draft", inputs=inputs,
                        solver_commit=commit, seed=seed, time_limit=time_limit, check=check, created_by=created_by,
                        created_at=now_iso(), note=note)
    s.add(v)
    s.flush()
    for r in rows:
        s.add(ScheduleRow(version_id=v.id, **{k: r.get(k) for k in ROW_FIELDS}))
    s.flush()
    changes.log(s, "schedule_version", str(v.id), "create",
                after={**changes.row(v), "inputs": None, "rows": len(rows)}, term_id=term_id, user_id=created_by)
    return v


def rows_from_result(s: Session, ws: dict, result: dict) -> list[dict]:
    """Solver timetable -> department-layout rows (one per section and meeting), via core/export_xlsx."""
    out = []
    for o in offering_rows(ws, result["timetable"]):
        start, end = parse_time(o["time"]) if o.get("time") else (None, None)
        who = o.get("instructor") or None
        p = match_person(s, who) if who else None
        out.append({"crn": None, "level": o["level"], "course": o["code"], "base_course": o["course"],
                    "part": PARTS.get(o["part"], "lecture"), "title": o["title"] or None, "credits": _int(o.get("cr")),
                    "section": str(o["sec"]) if o.get("sec") is not None else None, "major": o["major"] or None,
                    "restriction": o["restriction"] or None, "days": o["day"].replace(",", "") or None,
                    "start": start, "end": end, "room": None, "min_cap": _int(o.get("min")),
                    "max_cap": _int(o.get("max")), "instructor": p.id if p else None, "instructor_name": who})
    return out


def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return int(v) if isinstance(v, str) and v.strip().isdigit() else None


def shown_result(ws: dict) -> dict | None:
    """The result the app shows and exports: the A or B draft picked with the switch, else the one in use
    (same rule as api/routes.shown_result)."""
    cmp_ = ws.get("compare") or {}
    return cmp_.get(cmp_.get("shown")) if cmp_.get("shown") else ws.get("result")


def solved_inputs(ws: dict, res: dict) -> dict:
    """The offering and rules that were solved: rebuilt the way the app builds them for a solve
    (api/routes._inputs: defaults that apply, full-timer targets), kept to the rules the result used."""
    used = res.get("rules_used")
    try:
        from api.routes import _inputs

        term, rules, _skipped, _estimated = _inputs(ws)
    except Exception:  # noqa: BLE001 - e.g. the offering has errors now: fall back to the approved rules as stored
        from api.workspace import core_rule, term_raw

        term, rules = term_raw(ws), [core_rule(r) for r in ws.get("rules", []) if r.get("status") == "approved"]
    if used is not None:
        rules = [r for r in rules if r["id"] in set(used)]
    return {"term": term, "rules": rules, "relaxed": ws.get("relaxed", []),
            "core_plan": (ws.get("planning") or {}).get("core_plan"), "status": res.get("status"),
            "solve_mode": res.get("solve_mode") or res.get("mode"), "passes": res.get("passes"),
            "goals": res.get("goals"), "solved_at": res.get("solved_at")}


def save_from_result(s: Session, term_id: str, ws: dict, result: dict | None = None, created_by: int | None = None,
                     note: str | None = None) -> ScheduleVersion:
    """Save a solver result as a Tessera draft, with the inputs it solved. Default: the result on screen
    (the A/B switch), the same one the app's Excel export uses."""
    res = result if result is not None else shown_result(ws)
    if not res or not res.get("timetable"):
        raise Refused("there is no solved timetable to save: solve first")
    cmp_ = ws.get("compare") or {}
    from_compare = result is None and cmp_.get("shown") in ("a", "b")
    limit = cmp_.get("time_limit") if from_compare else None
    return save_version(s, term_id, rows_from_result(s, ws, res), "tessera",
                        mode=MODES.get(res.get("solve_mode") or res.get("mode") or ""), inputs=solved_inputs(ws, res),
                        seed=(res.get("stats") or {}).get("seed"),
                        time_limit=limit if limit is not None else (ws.get("settings") or {}).get("time_limit"),
                        check=res.get("check"), created_by=created_by, note=note, commit=solver_commit())


def build_department_version(s: Session, term_id: str, created_by: int | None = None,
                             note: str | None = None) -> ScheduleVersion:
    """A `department` draft made from the term's history: one row per stored meeting."""
    term = get_term(s, term_id)
    secs = list(s.scalars(select(Section).where(Section.term_id == term.id)
                          .order_by(Section.course_code, Section.number, Section.crn)))
    if not secs:
        raise Refused(f"term {term.id} has no history to build from: read its department schedule first")
    rows = []
    for sec in secs:
        c = s.get(Course, sec.course_code)
        d = s.get(LabCourse if c.kind == "lab" else LectureCourse, c.code)
        teachers = list(s.scalars(select(Teaching).where(Teaching.section_id == sec.id).order_by(Teaching.id)))
        names = []
        for t in teachers:
            p = s.get(Person, t.person_id) if t.person_id else None
            names.append(f"{p.last}, {p.first}" if p and p.first else p.last if p else t.name_as_written)
        for m in s.scalars(select(Meeting).where(Meeting.section_id == sec.id).order_by(Meeting.id)):
            main = m.kind == ("lab" if c.kind == "lab" else "lecture")
            shown = c.code if main or c.kind == "lab" else f"{c.code}r" if m.kind == "recitation" else f"{c.code} lab"
            rows.append({"crn": sec.crn, "level": sec.level, "course": shown, "base_course": c.code, "part": m.kind,
                         "title": d.title, "credits": d.credits, "section": sec.number, "major": sec.reserved_for,
                         "restriction": sec.restriction, "days": m.days, "start": m.start, "end": m.end,
                         "room": " ".join(x for x in (m.building, m.room) if x) or None, "min_cap": sec.min_cap,
                         "max_cap": sec.max_cap,
                         "instructor": teachers[0].person_id if main and len(teachers) == 1 else None,
                         "instructor_name": " / ".join(names) if main and names else None})
    return save_version(s, term.id, rows, "department", note=note or "built from the term's history",
                        created_by=created_by)


def approve(s: Session, version_id: int, user_id: int | None = None) -> ScheduleVersion:
    """Freeze a draft and make it the term's approved version (the old approved version stays)."""
    v = _version(s, version_id)
    if v.status == "approved":
        raise Refused(f"version {v.number} of {v.term_id} is already approved")
    # A Tessera timetable is approved only if the independent checker passed it. The department's own
    # schedules (origin "department") are references, not solver output, so they are not checked here.
    if v.origin == "tessera" and not (isinstance(v.check, dict) and v.check.get("passed") is True):
        problems = (v.check or {}).get("problems") if isinstance(v.check, dict) else None
        why = "the checker found problems: " + "; ".join(problems[:3]) if problems else "it was never checked"
        raise Refused(f"version {v.number} of {v.term_id} cannot be approved: {why}. Solve again and approve "
                      "a timetable that passes the checker.")
    before = changes.row(v)
    v.status, v.approved_at, v.approved_by = "approved", now_iso(), user_id
    s.flush()
    term = s.get(Term, v.term_id)
    term_before = changes.row(term)
    term.approved_version_id = v.id
    if term.status == "planning":
        term.status = "approved"
    s.flush()
    changes.log(s, "schedule_version", str(v.id), "approve", before={**before, "inputs": None},
                after={**changes.row(v), "inputs": None}, term_id=v.term_id, user_id=user_id)
    changes.log(s, "term", term.id, "update", before=term_before, after=changes.row(term), term_id=term.id,
                user_id=user_id)
    return v


def delete_draft(s: Session, version_id: int, user_id: int | None = None) -> None:
    v = _version(s, version_id)
    if v.status != "draft":
        raise Refused(f"version {v.number} of {v.term_id} is approved and can never be deleted")
    before = {**changes.row(v), "inputs": None}
    s.delete(v)
    s.flush()
    changes.log(s, "schedule_version", str(version_id), "delete", before=before, term_id=before["term_id"],
                user_id=user_id)


def list_versions(s: Session, term_id: str) -> list[dict]:
    get_term(s, term_id)
    approved = s.get(Term, term_id).approved_version_id
    out = []
    for v in s.scalars(select(ScheduleVersion).where(ScheduleVersion.term_id == term_id)
                       .order_by(ScheduleVersion.number)):
        n = s.scalar(select(func.count()).select_from(ScheduleRow).where(ScheduleRow.version_id == v.id))
        out.append({k: getattr(v, k) for k in ("id", "term_id", "number", "origin", "mode", "status", "created_at",
                                               "approved_at", "note", "solver_commit", "seed", "time_limit")}
                   | {"rows": n, "is_term_approved": v.id == approved,
                      "check_passed": v.check.get("passed") if isinstance(v.check, dict) else None})
    return out


def version_rows(s: Session, version_id: int) -> list[dict]:
    _version(s, version_id)
    q = select(ScheduleRow).where(ScheduleRow.version_id == version_id).order_by(ScheduleRow.id)
    return [{k: getattr(r, k) for k in ROW_FIELDS} for r in s.scalars(q)]


# ------------------------------------------------------------------ compare


def _overlap(a: dict, b: dict) -> bool:
    return bool(a["days"] and b["days"] and set(a["days"]) & set(b["days"]) and a["start"] < b["end"]
                and b["start"] < a["end"])


def _cohorts(s: Session, v: ScheduleVersion) -> dict[str, list[str]]:
    """Cohort ("CCE E1") -> courses, from the term's department core plan, else the solved inputs."""
    term = s.get(Term, v.term_id)
    out: dict[str, list[str]] = {}
    q = select(DeptCorePlan).where(DeptCorePlan.term_id == v.term_id, DeptCorePlan.season == term.season)
    for r in s.scalars(q.order_by(DeptCorePlan.id)):
        out.setdefault(f"{r.program} {r.cohort}", []).append(r.course_code)
    if not out:
        from core.planning import norm_code

        for k, cs in ((v.inputs or {}).get("core_plan") or {}).items():
            out[k] = list(dict.fromkeys(norm_code(c) for c in cs))
    return out


def _units(rows: list[dict]) -> dict[str, dict[str, list[dict]]]:
    """course -> section -> timed meetings."""
    out: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        if r["start"]:
            out.setdefault(r["base_course"], {}).setdefault(r["section"] or "?", []).append(r)
    return out


def _cohort_report(rows: list[dict], courses: list[str]) -> dict:
    units = _units(rows)
    have = [c for c in courses if c in units]
    clashes = 0
    for x, y in combinations(have, 2):
        for ma in units[x].values():
            for mb in units[y].values():
                clashes += any(_overlap(a, b) for a in ma for b in mb)

    def free(i: int, chosen: list[list[dict]]) -> bool:
        if i == len(have):
            return True
        for ms in units[have[i]].values():
            if not any(_overlap(a, b) for a in ms for c in chosen for b in c) and free(i + 1, chosen + [ms]):
                return True
        return False

    return {"courses": have, "not_scheduled": [c for c in courses if c not in units],
            "clashing_section_pairs": clashes, "clash_free_combination": free(0, [])}


def _summary(rows: list[dict]) -> dict:
    lect = [r for r in rows if r["part"] == "lecture" and r["days"]]
    loads: dict[str, int] = {}
    for r in rows:
        main = r["part"] == "lecture" or (r["part"] == "lab" and r["course"] == r["base_course"])
        if main and r["instructor_name"]:
            loads[r["instructor_name"]] = loads.get(r["instructor_name"], 0) + 1
    return {"loads": loads, "split": {"MWF": sum(r["days"] == "MWF" for r in lect),
                                      "TR": sum(r["days"] == "TR" for r in lect),
                                      "other": sum(r["days"] not in ("MWF", "TR") for r in lect)},
            "lectures_after_17": sum(bool(r["start"]) and r["start"] >= "17:00" for r in lect)}


def _keyed(rows: list[dict]) -> dict[tuple, dict]:
    out, seen = {}, {}
    for r in rows:
        k = (r["base_course"], r["section"], r["part"])
        seen[k] = seen.get(k, 0) + 1
        out[(*k, seen[k])] = r
    return out


def compare(s: Session, a: int, b: int) -> dict:
    """What differs between two saved versions (usually of the same term)."""
    va, vb = _version(s, a), _version(s, b)
    ra, rb = version_rows(s, a), version_rows(s, b)
    cohorts = _cohorts(s, va) or _cohorts(s, vb)
    sa, sb = _summary(ra), _summary(rb)
    ka, kb = _keyed(ra), _keyed(rb)
    moved, teacher = [], []
    for k in sorted(set(ka) & set(kb), key=str):
        x, y = ka[k], kb[k]
        label = f"{k[0]}-{k[1]} {k[2]}" + (f" ({k[3]})" if k[3] > 1 else "")
        if (x["days"], x["start"], x["end"]) != (y["days"], y["start"], y["end"]):
            moved.append({"section": label, "a": f"{x['days'] or '-'} {x['start'] or ''}-{x['end'] or ''}",
                          "b": f"{y['days'] or '-'} {y['start'] or ''}-{y['end'] or ''}"})
        if (x["instructor_name"] or "") != (y["instructor_name"] or "") and k[2] != "recitation":
            teacher.append({"section": label, "a": x["instructor_name"], "b": y["instructor_name"]})
    names = sorted(set(sa["loads"]) | set(sb["loads"]))
    return {
        "a": {"id": va.id, "term_id": va.term_id, "number": va.number, "origin": va.origin},
        "b": {"id": vb.id, "term_id": vb.term_id, "number": vb.number, "origin": vb.origin},
        "cohorts": {k: {"a": _cohort_report(ra, cs), "b": _cohort_report(rb, cs)} for k, cs in sorted(cohorts.items())},
        "instructor_loads": [{"name": n, "a": sa["loads"].get(n, 0), "b": sb["loads"].get(n, 0)} for n in names],
        "mwf_tr_split": {"a": sa["split"], "b": sb["split"]},
        "lectures_after_17": {"a": sa["lectures_after_17"], "b": sb["lectures_after_17"]},
        "moved": moved, "changed_teacher": teacher,
        "only_in_a": sorted(f"{k[0]}-{k[1]} {k[2]}" for k in set(ka) - set(kb)),
        "only_in_b": sorted(f"{k[0]}-{k[1]} {k[2]}" for k in set(kb) - set(ka)),
    }


# ------------------------------------------------------------------ export


def _time(start: str | None, end: str | None) -> str | None:
    if not start:
        return None
    return f" {start.lstrip('0')}-{end.lstrip('0')} "


def export_filename(s: Session, version_id: int) -> str:
    v = _version(s, version_id)
    name = re.sub(r'[\\/:*?"<>|]+', "-", s.get(Term, v.term_id).name)
    return f"{name} v{v.number}.xlsx"


def export_xlsx(s: Session, version_id: int) -> bytes:
    """The version in the department's layout (columns of the Fall 202710 sample)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    v = _version(s, version_id)
    term = s.get(Term, v.term_id)
    lay = LAYOUTS["fall"]
    wb = Workbook()
    sh = wb.active
    sh.title = "Offerings"
    bold = Font(name=FONT, bold=True, size=11)
    tc = lay["title_col"]
    sh[f"{tc}1"] = "Department of Electrical and Computer Engineering"
    sh[f"{tc}2"] = (f"Course Offerings for {term.name} — version {v.number} ({v.origin}, {v.status}"
                    + (f", mode {v.mode}" if v.mode else "") + ")")
    sh[f"{tc}1"].font = sh[f"{tc}2"].font = bold
    for col, head, _ in lay["cols"]:
        cell = sh[f"{col}4"]
        cell.value, cell.font, cell.fill = head, bold, HEAD
        sh.column_dimensions[col].width = max(lay["widths"].get(col, 8), 1.25 * len(head or "") + 2)
    key_of = {"crn": "crn", "level": "level", "code": "course", "title": "title", "cr": "credits", "sec": "section",
              "major": "major", "restriction": "restriction", "room": "room", "min": "min_cap", "max": "max_cap",
              "instructor": "instructor_name"}
    rows = version_rows(s, version_id)
    for i, r in enumerate(rows, start=1):
        for col, _, key in lay["cols"]:
            if not key:
                continue
            if key == "n":
                val = i
            elif key == "day":
                val = ",".join(r["days"]) if r["days"] else None
            elif key == "time":
                val = _time(r["start"], r["end"])
            else:
                val = r.get(key_of[key])
            if key in ("cr", "sec", "min", "max", "crn"):
                val = _num(val)
            c = sh[f"{col}{4 + i}"]
            c.value = val
            c.font = Font(name=FONT, size=8 if key == "n" else 10, bold=key == "sec")
    sh.auto_filter.ref = f"A4:{lay['cols'][-1][0]}{4 + max(1, len(rows))}"
    sh.freeze_panes = "E5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ data foundation B5: solves saved as drafts

KEEP_DRAFTS = 10
SOLVED = ("SOLVED", "SOLVED_TIME_LIMIT")


def is_saveable(res) -> bool:
    """A result worth a version: solved, with a timetable (a failed solve stays in the workspace as it is)."""
    return isinstance(res, dict) and res.get("status") in SOLVED and bool(res.get("timetable"))


def save_auto(s: Session, term_id: str, ws: dict, res: dict, time_limit: float | None = None) -> ScheduleVersion:
    """Save one solve as a draft (automatically), with its whole answer so the workspace can point to it."""
    v = save_from_result(s, term_id, ws, result=res, note="saved automatically")
    v.result = res
    if time_limit is not None:
        v.time_limit = time_limit
    s.flush()
    return v


def version_result(s: Session, version_id: int) -> dict | None:
    v = s.get(ScheduleVersion, version_id)
    return v.result if v else None


def prune_drafts(s: Session, term_id: str, keep: set[int], limit: int = KEEP_DRAFTS) -> list[int]:
    """Keep the newest `limit` automatic drafts of the term (and any draft in `keep`: the workspace points to
    it); delete the older ones. Approved versions, department versions and drafts a person saved by hand (no
    stored result) are never touched."""
    drafts = list(s.scalars(select(ScheduleVersion).where(ScheduleVersion.term_id == term_id,
                                                          ScheduleVersion.status == "draft",
                                                          ScheduleVersion.origin == "tessera",
                                                          ScheduleVersion.result.is_not(None))
                            .order_by(ScheduleVersion.number.desc())))
    gone = [v.id for v in drafts[limit:] if v.id not in keep]
    for vid in gone:
        delete_draft(s, vid)
    return gone

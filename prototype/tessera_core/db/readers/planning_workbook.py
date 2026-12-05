"""Planning workbook (.xlsx), sheet "Projection" -> projection, dept_core_plan, other_demand, lab_category.

Blocks are found by their labels, never by cell positions:
- "Fall Projection": cohort rows E1-E4 x program columns CSE/CCE/ECE (Total row/column ignored) -> projection.
  The "Fall regis so far" table is recognised and NOT stored.
- the core plan: a row with "Fall" and "Spring" over program columns (CCE/CSE/ECE under each), cohort rows
  E1-E4 below; each cell a course list ("310 , 310L , 320") -> dept_core_plan.
- "Other Dep Proj": rows like `E1 | 210 | INDE | 100+20` (cohort, course, department, students) -> other_demand
  with students = the sum (120) and note = "100+20".
- "Courses ONLY to other Dep": the course list under it -> other_demand marked only_other_dept.
- "Core Lab", "CCE Restricted Lab", "CSE Restricted Lab", "ECE Restricted Lab", "Elective Lab": the course lists
  under each -> lab_category.
Course lists are split on commas; a bare number means EECE. Every filled cell that no block used is reported.
The whole term's planning inputs are replaced by the latest workbook read for that term.
"""

from __future__ import annotations

import re

from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from db import planning
from db import reference as ref
from db.errors import Refused
from db.models import COHORTS, PROGRAMS, Document
from db.readers.common import fold, text, workbook_rows

SHEET = "Projection"
LABS = {"corelab": "core", "ccerestrictedlab": "restricted_CCE", "cserestrictedlab": "restricted_CSE",
        "ecerestrictedlab": "restricted_ECE", "electivelab": "elective"}
OTHER_HEADERS = {"cohort": ["cohort", "year", "class"], "course": ["course", "courses", "course#"],
                 "department": ["dep", "dept", "department"], "students": ["students", "number", "no", "proj",
                                                                            "projection", "count"]}


def ref_of(r: int, c: int) -> str:
    return f"{get_column_letter(c + 1)}{r + 1}"


class Grid:
    def __init__(self, rows: list[tuple]):
        self.cells = {(r, c): text(v) for r, row in enumerate(rows) for c, v in enumerate(row) if text(v)}
        self.used: set[tuple[int, int]] = set()

    def get(self, r: int, c: int) -> str:
        return self.cells.get((r, c), "")

    def use(self, r: int, c: int) -> str:
        if (r, c) in self.cells:
            self.used.add((r, c))
        return self.get(r, c)

    def find(self, test) -> list[tuple[int, int]]:
        return sorted(k for k, v in self.cells.items() if test(fold(v)))

    def row(self, r: int) -> list[int]:
        return sorted(c for (rr, c) in self.cells if rr == r)


def _cohort(v: str) -> str | None:
    t = fold(v).upper()
    return t if t in COHORTS else None


def _program(v: str) -> str | None:
    t = fold(v).upper()
    return t if t in PROGRAMS else None


def _students(v: str, where: str, problems: list) -> tuple[int | None, str | None]:
    """'120' -> (120, None); '100+20' -> (120, '100+20'); anything else is reported."""
    t = v.replace(" ", "")
    if re.fullmatch(r"\d+(\+\d+)*", t):
        return sum(int(x) for x in t.split("+")), (t if "+" in t else None)
    if t:
        problems.append({"cell": where, "problem": f"students {v!r} is not a number (or a sum like 100+20)"})
    return None, None


def _table(g: Grid, r0: int, c0: int, problems: list, keep: bool) -> list[dict]:
    """A cohort x program table under a label at (r0, c0): [{cohort, program, students}]."""
    for h in range(r0 + 1, r0 + 4):
        cols = [c for c in g.row(h) if c >= c0 and _program(g.get(h, c))]
        if len(cols) >= 2:
            break
    else:
        problems.append({"cell": ref_of(r0, c0), "problem": f"no CSE/CCE/ECE header under {g.get(r0, c0)!r}"})
        return []
    span, c = [], cols[0]
    while _program(g.get(h, c)) or fold(g.get(h, c)) == "total":  # this table's columns only
        span.append(c)
        c += 1
    cols = [c for c in span if _program(g.get(h, c))]
    last = max(span)
    for c in span:
        g.use(h, c)
    out = []
    r = h + 1
    while True:
        left = [c for c in g.row(r) if c0 <= c < cols[0]]
        label = next((g.get(r, c) for c in left), "")
        if not label or not (_cohort(label) or fold(label) == "total"):
            break
        for c in left + [c for c in g.row(r) if cols[0] <= c <= last]:
            g.use(r, c)
        if _cohort(label) and keep:
            for c in cols:
                v = g.get(r, c)
                if not v:
                    continue
                n, _ = _students(v, ref_of(r, c), problems)
                if n is not None and "+" not in v:
                    out.append({"cohort": _cohort(label), "program": _program(g.get(h, c)), "students": n})
                elif n is not None:
                    problems.append({"cell": ref_of(r, c), "problem": "a projection must be one number"})
        r += 1
    return out


def _core_plan(g: Grid, problems: list) -> list[dict]:
    """Both layouts: "Fall" and "Spring" side by side on one row, or each on its own row with its own block
    below (the department's real workbook, 202720). A label counts only when program columns follow it."""
    out = []
    for h in sorted({r for r, _ in g.find(lambda f: f in ("fall", "spring"))}):
        labels = {c: fold(g.get(h, c)) for c in g.row(h) if fold(g.get(h, c)) in ("fall", "spring")}
        labels = {c: s for c, s in labels.items() if _program(g.get(h + 1, c))}
        if not labels:
            continue
        progs: dict[int, tuple[str, str]] = {}  # column -> (season, program): contiguous under each label
        for lc, season in labels.items():
            c = lc
            while _program(g.get(h + 1, c)):
                progs[c] = (season, _program(g.get(h + 1, c)))
                c += 1
        if not progs:
            continue
        for c in labels:
            g.use(h, c)
        for c in progs:
            g.use(h + 1, c)
        first = min(progs)
        r = h + 2
        while True:
            near = next((c for c in reversed(g.row(r)) if c < first), None)
            cohort = _cohort(g.get(r, near)) if near is not None else None
            if not cohort:
                break
            g.use(r, near)
            for c, (season, prog) in progs.items():
                cell = g.use(r, c)
                codes, bad = planning.split_courses(cell)
                for b in bad:
                    problems.append({"cell": ref_of(r, c), "problem": f"{b!r} is not a course code"})
                out += [{"season": season, "cohort": cohort, "program": prog, "course_code": code}
                        for code in codes]
            r += 1
    return out


def _below(g: Grid, r0: int, c0: int) -> list[tuple[int, str]]:
    """Cells under a label in the same column, until the first empty one."""
    out, r = [], r0 + 1
    while g.get(r, c0):
        out.append((r, g.use(r, c0)))
        r += 1
    return out


def _right(g: Grid, r0: int, c0: int) -> list[tuple[int, str]]:
    """The first filled cell to the right of a label on the same row (the real workbook puts lab lists there).
    Another label there (labels side by side, lists under each) is not a list."""
    c = next((c for c in g.row(r0) if c > c0 and g.get(r0, c) and fold(g.get(r0, c)).rstrip("s") not in LABS), None)
    return [(r0, g.use(r0, c))] if c is not None else []


def _list(g: Grid, r0: int, c0: int, problems: list) -> list[str]:
    """The list to the right of a label on the same row (the real workbook: labels stacked in one column, each
    list beside its label); else the course lists under it."""
    codes: list[str] = []
    for r, cell in _right(g, r0, c0) or _below(g, r0, c0):
        got, bad = planning.split_courses(cell)
        codes += [c for c in got if c not in codes]
        for b in bad:
            problems.append({"cell": ref_of(r, c0), "problem": f"{b!r} is not a course code"})
    return codes


def _only_other(g: Grid, r0: int, c0: int, problems: list) -> list[tuple[str, str]]:
    """"Courses ONLY to other Dep": the cells under the label, blank rows skipped while cohort rows continue
    (the real workbook leaves E1 empty and fills E2). Items like "231 Chem& Civil / 312 Mech" give the course
    and keep the departments as a note: [("EECE 231", "Chem& Civil"), ("EECE 312", "Mech")]."""
    out: list[tuple[str, str]] = []
    r = r0 + 1
    while r <= r0 + 6 and (g.get(r, c0) or any(_cohort(g.get(r, c)) for c in g.row(r) if c < c0)):
        cell = g.use(r, c0) if g.get(r, c0) else ""
        for item in re.split(r"[/,;\n]+", cell):
            item = item.strip()
            m = re.match(r"^((?:[A-Za-z]{2,5}\s*)?\d{3}[A-Za-z]?)\b\s*(.*)$", item)
            if not item:
                continue
            got = planning.split_courses(m.group(1))[0] if m else []
            if got:
                out += [(code, m.group(2).strip()) for code in got if code not in {x for x, _ in out}]
            else:
                problems.append({"cell": ref_of(r, c0), "problem": f"{item!r} is not a course code"})
        r += 1
    return out


def _other_dep(g: Grid, r0: int, c0: int, problems: list) -> list[dict]:
    cols = {"cohort": c0, "course": c0 + 1, "department": c0 + 2, "students": c0 + 3}
    r = r0 + 1
    head = {k: c for c in range(c0, c0 + 6) for k, names in OTHER_HEADERS.items()
            if fold(g.get(r, c)) in {fold(n) for n in names}}
    if len(head) >= 3:
        for c in range(c0, c0 + 6):
            if any(fold(g.get(r, c)) in {fold(n) for n in ns} for ns in OTHER_HEADERS.values()):
                g.use(r, c)
        cols.update(head)
        r += 1
    out = []
    while any(g.get(r, c) for c in cols.values()):
        cell = {k: g.use(r, c) for k, c in cols.items()}
        where = ref_of(r, c0)
        cohort = _cohort(cell["cohort"]) if cell["cohort"] else None
        if cell["cohort"] and not cohort:
            problems.append({"cell": where, "problem": f"cohort {cell['cohort']!r} is not E1-E4; row not saved"})
        elif not cell["department"]:
            problems.append({"cell": where, "problem": "no department; row not saved"})
        else:
            n, note = _students(cell["students"], ref_of(r, cols["students"]), problems)
            codes, bad = planning.split_courses(cell["course"])
            for b in bad:
                problems.append({"cell": ref_of(r, cols["course"]), "problem": f"{b!r} is not a course code"})
            if n is None or not codes:
                problems.append({"cell": where, "problem": "no course or no student number; row not saved"})
            else:
                out += [{"course_code": c, "department": cell["department"].upper(), "cohort": cohort,
                         "students": n, "note": note} for c in codes]
        r += 1
    return out


def read(data: bytes, season: str) -> dict:
    sheets = workbook_rows(data)
    name = next((n for n in sheets if fold(n) == fold(SHEET)), None)
    if not name:
        raise Refused(f"no sheet named {SHEET!r} (sheets: {', '.join(sheets)})")
    g = Grid(sheets[name])
    problems: list[dict] = []
    notes: list[str] = []
    projection: list[dict] = []
    found = g.find(lambda f: f in ("fallprojection", "springprojection"))
    if not found:
        problems.append({"cell": None, "problem": "no 'Fall Projection' table found"})
    for r, c in found:
        g.use(r, c)
        if not fold(g.get(r, c)).startswith(season):
            notes.append(f"{ref_of(r, c)}: {g.get(r, c)!r} read for this {season} term")
        projection += _table(g, r, c, problems, keep=True)
    for r, c in g.find(lambda f: f.startswith("fallregis") or f.startswith("springregis")):
        g.use(r, c)
        _table(g, r, c, problems, keep=False)  # recognised, not stored
        notes.append(f"{ref_of(r, c)}: {g.get(r, c)!r} is not stored (registration so far, not a projection)")
    core = _core_plan(g, problems)
    other = []
    for r, c in g.find(lambda f: f.startswith("otherdep")):
        g.use(r, c)
        other += _other_dep(g, r, c, problems)
    for r, c in g.find(lambda f: "onlytootherdep" in f):
        g.use(r, c)
        other += [{"course_code": code, "department": None, "cohort": None, "students": None,
                   "note": "offered only to other departments" + (f" ({who})" if who else ""),
                   "only_other_dept": True}
                  for code, who in _only_other(g, r, c, problems)]
    labs = []
    for r, c in g.find(lambda f: f.rstrip("s") in LABS):
        g.use(r, c)
        cat = LABS[fold(g.get(r, c)).rstrip("s")]
        labs += [{"course_code": code, "category": cat} for code in _list(g, r, c, problems)]
    seen = set()
    projection = [p for p in projection if (p["cohort"], p["program"]) not in seen
                  and not seen.add((p["cohort"], p["program"]))]
    core = list({(x["season"], x["cohort"], x["program"], x["course_code"]): x for x in core}.values())
    labs = list({(x["course_code"], x["category"]): x for x in labs}.values())
    unplaced = [{"cell": ref_of(r, c), "value": v} for (r, c), v in sorted(g.cells.items()) if (r, c) not in g.used]
    return {"sheet": name, "projection": projection, "core_plan": core, "other_demand": other,
            "lab_category": labs, "problems": problems, "not_placed": unplaced, "notes": notes}


def preview(s: Session, doc: Document, data: bytes) -> dict:
    term = ref.get_term(s, doc.term_id)
    p = read(data, term.season)
    s.flush()
    return {"term": term.id, **p, "core_plan_check": _check_after(s, term.id, doc, p)}


def _check_after(s: Session, term_id: str, doc: Document, p: dict) -> list[dict]:
    """The core-plan check as it would be after saving (computed in this session, then discarded by preview)."""
    planning.replace_term_plan(s, term_id, p, doc.id)
    return planning.core_plan_check(s, term_id)


def save(s: Session, doc: Document, data: bytes) -> dict:
    term = ref.get_term(s, doc.term_id)
    p = read(data, term.season)
    counts = planning.replace_term_plan(s, term.id, p, doc.id)
    return {"term": term.id, "saved": counts, "problems": p["problems"], "not_placed": p["not_placed"],
            "notes": p["notes"], "core_plan_check": planning.core_plan_check(s, term.id)}

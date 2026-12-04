"""Faculty list (.xlsx) -> people.

Columns are found by header name (title rows above the header are skipped), as `api/routes.py`
`import_faculty` does: Last Name, First Name, Rank, and a full-time / part-time column. All four are
required: a missing column refuses the file. An empty or unknown rank or full/part value is reported for
that row, and the row is not saved.

A later list updates rank and kind, adds new people, and sets people missing from it to inactive (never
deleted). After saving, teaching rows with no person yet are linked when their written name now matches.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from db import changes, history
from db import reference as ref
from db.errors import Refused
from db.models import Document
from db.readers.common import find_header, fold, text, workbook_rows

HEADERS = {
    "last": ["Last Name", "Lastname", "Last", "Surname", "Family Name"],
    "first": ["First Name", "Firstname", "First", "Given Name"],
    "rank": ["Rank", "Academic Rank", "Position"],
    "kind": ["Full/Part Time", "Full-time/Part-time", "Full Time/Part Time", "Full or Part Time", "FT/PT",
             "Status", "Employment", "Employment Status", "Appointment", "Type", "Full-time", "Part-time"],
}
FULL = {"fulltime", "full", "ft", "f"}
PART = {"parttime", "part", "pt", "p"}


def kind_of(v) -> str | None:
    f = fold(v)
    return "full_time" if f in FULL else "part_time" if f in PART else None


def read(data: bytes) -> tuple[list[dict], dict]:
    """[{row, last, first, rank, kind}] as written, and where the columns were found."""
    for sheet, rows in workbook_rows(data).items():
        found = find_header(rows, HEADERS, ["last", "first"])
        if not found:
            continue
        i, cols = found
        missing = [n for n, k in (("Rank", "rank"), ("full-time/part-time", "kind")) if k not in cols]
        if missing:
            raise Refused(f"sheet {sheet!r} has no {' and no '.join(missing)} column; all four columns "
                          "(Last Name, First Name, Rank, full-time/part-time) are needed")
        out = []
        for n, r in enumerate(rows[i + 1:], start=i + 2):
            cell = lambda k: text(r[cols[k]]) if cols[k] < len(r) else ""  # noqa: E731
            if not any(text(v) for v in r):
                continue
            out.append({"row": n, "last": cell("last"), "first": cell("first"), "rank": cell("rank"),
                        "kind": cell("kind")})
        return out, {"sheet": sheet, "header_row": i + 1, "columns": {k: rows[i][j] for k, j in cols.items()}}
    raise Refused("no sheet has 'Last Name' and 'First Name' columns")


def _plan(s: Session, data: bytes) -> dict:
    rows, where = read(data)
    problems, ok, seen = [], [], set()
    for r in rows:
        if not r["last"]:
            problems.append({"row": r["row"], "problem": "no last name"})
            continue
        rank = ref.find_rank(s, r["rank"])
        kind = kind_of(r["kind"])
        bad = []
        if not r["rank"]:
            bad.append("empty rank")
        elif not rank:
            bad.append(f"unknown rank {r['rank']!r} (known: {', '.join(ref.list_ranks(s))})")
        if not r["kind"]:
            bad.append("empty full-time/part-time")
        elif not kind:
            bad.append(f"unknown full-time/part-time value {r['kind']!r}")
        key = ref.key_of(r["last"], r["first"])
        if key in seen:
            bad.append("the same person appears twice in the list")
        if bad:
            problems.append({"row": r["row"], "name": f"{r['last']}, {r['first']}", "problem": "; ".join(bad)})
            continue
        seen.add(key)
        ok.append({**r, "rank": rank, "kind": kind, "key": key})
    add, update, same = [], [], 0
    for r in ok:
        p = ref.find_person(s, r["last"], r["first"])
        if not p:
            add.append(r)
        elif (p.rank, p.kind, p.active) != (r["rank"], r["kind"], True):
            update.append({**r, "id": p.id, "was": {"rank": p.rank, "kind": p.kind, "active": p.active}})
        else:
            same += 1
    deactivate = [{"id": p.id, "name": f"{p.last}, {p.first}"} for p in ref.list_people(s, active_only=True)
                  if p.key not in seen]
    return {"read_from": where, "rows": len(rows), "add": add, "update": update, "unchanged": same,
            "deactivate": deactivate, "problems": problems}


def preview(s: Session, doc: Document, data: bytes) -> dict:
    plan = _plan(s, data)
    return {**plan, "add": [f"{r['last']}, {r['first']} ({r['rank']}, {r['kind']})" for r in plan["add"]],
            "update": [{"name": f"{r['last']}, {r['first']}", "was": r["was"],
                        "now": {"rank": r["rank"], "kind": r["kind"], "active": True}} for r in plan["update"]]}


def save(s: Session, doc: Document, data: bytes) -> dict:
    plan = _plan(s, data)
    for r in plan["add"]:
        ref.add_person(s, r["last"], r["first"], r["rank"], r["kind"], by="import", document_id=doc.id)
    for r in plan["update"]:
        ref.update_person(s, r["id"], rank=r["rank"], kind=r["kind"], active=True, by="import",
                          document_id=doc.id)
    for r in plan["deactivate"]:
        ref.update_person(s, r["id"], active=False, by="import", document_id=doc.id)
    linked = history.link_teaching(s, document_id=doc.id)
    summary = {"added": len(plan["add"]), "updated": len(plan["update"]), "deactivated": len(plan["deactivate"]),
               "unchanged": plan["unchanged"], "rows_not_saved": len(plan["problems"]), "teaching_linked": linked}
    return {**summary, "problems": plan["problems"]}


_ = changes  # summary rows are written by db/imports.py

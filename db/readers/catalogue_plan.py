"""Catalogue plan (.csv) -> catalogue_plan rows for the document's catalogue year.

Columns (header names, any order): program (CCE/CSE/ECE), term_no (I-XI or 1-11), season (optional; must
agree with the term), course_code XOR placeholder (elective wording), credits, and optionally catalogue_year
(must equal the year chosen at upload). Reloading a catalogue year + program replaces it.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from db import catalogue as cat
from db import reference as ref
from db.errors import Refused
from db.models import Document
from db.readers.common import csv_rows, whole

NEEDED = ("program", "termno")


def _plan(doc: Document, data: bytes) -> dict:
    rows = csv_rows(data)
    if not rows or any(k not in rows[0] for k in NEEDED) or not ({"coursecode", "placeholder"} & set(rows[0])):
        raise Refused("a catalogue plan CSV needs the columns program, term_no, and course_code and/or placeholder")
    by_program: dict[str, list[dict]] = {}
    problems = []
    for n, r in enumerate(rows, start=2):
        try:
            if r.get("catalogueyear") and r["catalogueyear"] != doc.catalogue_year:
                raise Refused(f"catalogue_year {r['catalogueyear']} is not the upload's {doc.catalogue_year}")
            program = cat.check_program(r["program"])
            no = cat.term_no(r["termno"])
            if r.get("season") and r["season"].strip().lower() != cat.season_of(no):
                raise Refused(f"season {r['season']!r} does not match term {no} ({cat.season_of(no)})")
            code, place = r.get("coursecode", "").strip(), r.get("placeholder", "").strip()
            if bool(code) == bool(place):
                raise Refused("give a course code or a placeholder (exactly one)")
            credits = whole(r.get("credits"), "credits")
            row = {"row": n, "term_no": no, "credits": credits}
            if code:
                row["course_code"] = ref.normal_code(code)
            else:
                row["placeholder"] = " ".join(place.split())
        except Refused as e:
            problems.append({"row": n, "problem": f"{e}; row not saved"})
            continue
        by_program.setdefault(program, []).append(row)
    for program, rs in by_program.items():
        seen = set()
        for r in list(rs):
            key = (r["term_no"], r.get("course_code"))
            if r.get("course_code") and key in seen:
                problems.append({"row": r["row"], "problem": f"{r['course_code']} twice in term {r['term_no']}; "
                                                             "row not saved"})
                rs.remove(r)
            seen.add(key)
    return {"catalogue_year": doc.catalogue_year, "programs": by_program, "problems": problems}


def preview(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(doc, data)
    return {"catalogue_year": p["catalogue_year"],
            "programs": {k: {"rows": len(v), "replaces_loaded": cat.loaded(s, p["catalogue_year"], k)}
                         for k, v in p["programs"].items()},
            "problems": p["problems"]}


def save(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(doc, data)
    saved = {k: cat.replace_plan(s, p["catalogue_year"], k, v, doc.id) for k, v in p["programs"].items()}
    return {"catalogue_year": p["catalogue_year"], "saved": saved, "problems": p["problems"]}

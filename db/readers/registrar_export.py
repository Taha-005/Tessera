"""Registrar export (.csv: term, crn, course, section, credits, title, schedule_type, seat_cap, seats_left, ...)
-> section.seat_cap ONLY, for sections already stored for the document's term (matched by term + CRN).

It never writes teachers or times. CRNs with no stored section are reported.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from db import changes
from db import reference as ref
from db.errors import Refused
from db.models import Document, Section
from db.readers.common import csv_rows, whole


def _plan(s: Session, doc: Document, data: bytes) -> dict:
    term = ref.get_term(s, doc.term_id)
    rows = csv_rows(data)
    if not rows or "crn" not in rows[0] or "seatcap" not in rows[0]:
        raise Refused("this CSV has no crn and seat_cap columns")
    caps: dict[str, int] = {}
    problems = []
    for n, r in enumerate(rows, start=2):
        if r.get("term") and r["term"] != term.id:
            problems.append({"row": n, "problem": f"term {r['term']} is not {term.id}; row skipped"})
            continue
        crn = r.get("crn", "")
        if not re.fullmatch(r"\d{5}", crn):
            problems.append({"row": n, "problem": f"CRN {crn!r} is not 5 digits; row skipped"})
            continue
        try:
            cap = whole(r.get("seatcap"), "seat_cap")
        except Refused as e:
            problems.append({"row": n, "crn": crn, "problem": str(e)})
            continue
        if cap is None:
            continue
        if crn in caps and caps[crn] != cap:
            problems.append({"row": n, "crn": crn, "problem": f"seat_cap {cap} differs from {caps[crn]} on an "
                                                              "earlier row of the same CRN; the first is kept"})
            continue
        caps[crn] = cap
    stored = {sec.crn: sec for sec in s.scalars(select(Section).where(Section.term_id == term.id))}
    unmatched = sorted(c for c in caps if c not in stored)
    match = {c: (stored[c], cap) for c, cap in caps.items() if c in stored}
    return {"term": term.id, "match": match, "unmatched": unmatched, "problems": problems}


def preview(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(s, doc, data)
    return {"term": p["term"], "seat_caps": {c: {"was": sec.seat_cap, "now": cap} for c, (sec, cap) in p["match"].items()},
            "unmatched_crns": p["unmatched"], "problems": p["problems"]}


def save(s: Session, doc: Document, data: bytes) -> dict:
    p = _plan(s, doc, data)
    changed = 0
    for sec, cap in p["match"].values():
        if sec.seat_cap != cap:
            before = changes.row(sec)
            sec.seat_cap = cap
            s.flush()
            changes.log(s, "section", str(sec.id), "update", before=before, after=changes.row(sec),
                        term_id=p["term"], by="import", document_id=doc.id)
            changed += 1
    return {"term": p["term"], "matched": len(p["match"]), "seat_caps_changed": changed,
            "unmatched_crns": p["unmatched"], "problems": p["problems"]}

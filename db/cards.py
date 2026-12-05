"""Professor cards and people (data foundation B4).

- Every card gets `person_id`: the person it belongs to, or None when the instructor matches no person (the
  card keeps its display-name key and is listed in the import report). The display-name key stays.
- Rank and full/part time: the faculty file (`person` table) wins. A card value that differs is replaced by
  the faculty value; if the card's value is NEWER than the person's last change in the database (the last
  faculty import or edit), the card is flagged (`faculty_check`) until a person chooses which value to keep.
  Keeping the card's value updates the person (change_log); either choice is kept on the card
  (`faculty_decisions`, who and when) and logged.
- Stale fields (an approved field the notes no longer support): the keep / remove decision, who and when, are
  kept on the card (`stale_decisions`, written by api/cards.py `resolve_stale`).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db import changes
from db import reference as ref
from db import workspace as dbw
from db.errors import NotFound, Refused
from db.models import ChangeLog, Person

ATTRS = ("rank", "employment")
KIND_TO_EMPLOYMENT = {"full_time": "Full-time", "part_time": "Part-time"}
EMPLOYMENT_TO_KIND = {v: k for k, v in KIND_TO_EMPLOYMENT.items()}


def link_people(s: Session, ws: dict, recheck: bool = False) -> None:
    """Set `person_id` on cards that have none yet (with recheck: also on cards that matched nobody)."""
    cards = ws.get("cards") or {}
    todo = [n for n, c in cards.items() if "person_id" not in c or (recheck and c.get("person_id") is None)]
    if not todo:
        return
    matched = dbw.match_instructors(s, {**ws, "instructors": todo, "cards": {}})
    for n in todo:
        cards[n]["person_id"] = matched.get(n)


def faculty_value(p: Person, attr: str) -> str:
    return p.rank if attr == "rank" else KIND_TO_EMPLOYMENT[p.kind]


def person_changed_at(s: Session, person_id: int) -> str | None:
    """When the person was last created or changed in the database (faculty import or edit)."""
    return s.scalar(select(func.max(ChangeLog.at)).where(ChangeLog.what == "person",
                                                         ChangeLog.record_id == str(person_id)))


def check_faculty(s: Session, ws: dict, before: dict | None, at: str) -> list[dict]:
    """The faculty file wins: compare each card's rank / employment with its person. Returns log entries for
    values replaced. `before` = the cards as last stored (to date a card value that just changed)."""
    out = []
    for name, c in (ws.get("cards") or {}).items():
        pid = c.get("person_id")
        p = s.get(Person, pid) if pid else None
        if p is None:
            continue
        dated = c.setdefault("attr_at", {})
        prev = ((before or {}).get(name) or {})
        for attr in ATTRS:
            fv, cv = faculty_value(p, attr), c.get(attr)
            if cv is not None and cv != prev.get(attr):
                dated[attr] = at   # the card's value is as new as this save
            flags = c.setdefault("faculty_check", {})
            if flags.get(attr) and flags[attr]["card_value"] == fv:
                flags.pop(attr)    # the faculty list now says the same
            if not cv or cv == fv:
                continue
            since = person_changed_at(s, p.id)
            card_at = dated.get(attr) or max((h.get("at") or "" for h in c.get("history") or []), default="") or None
            if card_at and (since is None or card_at >= since):  # same second: not older
                flags[attr] = {"card_value": cv, "faculty_value": fv, "card_at": card_at, "faculty_at": since}
            c[attr] = fv           # the faculty file wins (until a person keeps the card's value)
            out.append({"card": name, "field": attr, "before": cv, "after": fv, "flagged": attr in flags})
        if not c.get("faculty_check"):
            c.pop("faculty_check", None)
    return out


def choose(s: Session, ws: dict, name: str, attr: str, keep: str, who: str, at: str, term_id: str | None) -> dict:
    """A person keeps the faculty value or the card's value for a flagged rank / employment; logged."""
    c = (ws.get("cards") or {}).get(name)
    flag = ((c or {}).get("faculty_check") or {}).get(attr)
    if not flag:
        raise NotFound(f"nothing to decide for {name}'s {attr}")
    if keep not in ("faculty", "card"):
        raise Refused("keep must be 'faculty' or 'card'")
    value = flag["faculty_value"] if keep == "faculty" else flag["card_value"]
    if keep == "card":
        pid = c.get("person_id")
        if attr == "rank":
            rank = ref.find_rank(s, value)
            if not rank:
                raise Refused(f"{value!r} is not a known rank: add it first (POST /api/db/ranks)")
            ref.update_person(s, pid, rank=rank)
            value = rank
        else:
            ref.update_person(s, pid, kind=EMPLOYMENT_TO_KIND[value])
    c[attr] = value
    c["faculty_check"].pop(attr)
    if not c["faculty_check"]:
        c.pop("faculty_check")
    decision = {"field": attr, "kept": keep, "value": value, "other": flag["card_value" if keep == "faculty" else "faculty_value"],
                "who": who, "at": at}
    c.setdefault("faculty_decisions", []).append(decision)
    changes.log(s, "card", name, "update", before={attr: flag}, after=decision, term_id=term_id)
    return decision

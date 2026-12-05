"""Load the history baseline (card_baseline.json from the profile scripts) into a term's professor cards,
as PENDING fields: they show in the cards' review list, and nothing applies until a person approves.

  python scripts/load_baseline.py --term 202720 path/to/card_baseline.json [--dry-run]

- Only fills fields the card does not have yet: a field from notes, typed by hand or approved is never touched.
- can_teach keeps only courses in this term's offering, and leaves out courses already in the person's lists.
- preference is added only for someone who teaches in the term: an instructor of the term, or someone who can
  teach an offered course (after can_teach is added). The others are listed under preference_skipped.
- A professor is matched to the term's instructors by last + first name (the term's people map), else by the
  display name, but only when nobody in the people map has that last name. Unmatched professors are listed,
  not created.
- Evidence and confidence are kept on the card under "baseline" (source, date); the term is saved once.
- Uses TESSERA_DB like the app. Run it while the app is stopped, or reload the page afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.cards import card, sync_rules  # noqa: E402
from api.workspace import now  # noqa: E402
from db.store import DbStore  # noqa: E402

FIELDS = ("can_teach", "preference")


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", s.lower().replace("-", " ")).strip()


def first_word(s: str) -> str:
    return (fold(s).split(" ") or [""])[0]


def match(ws: dict, prof: dict) -> str | None:
    """The term's on-screen name for a baseline professor, or None."""
    last, first = fold(prof["last"]), first_word(prof["first"])
    people = (ws.get("people") or {}).values()
    for name, p in (ws.get("people") or {}).items():
        if fold(p.get("last", "")) == last and first_word(p.get("first", "")) == first:
            return name
    if any(fold(p.get("last", "")) == last for p in people):
        return None  # that last name belongs to someone else in the term (e.g. another Tajeddine): never guess
    lasts = [n for n in ws.get("instructors") or [] if fold(n.split(" ")[0]) == last]
    return lasts[0] if len(lasts) == 1 else None


def teaches(ws: dict, name: str, c: dict, offered: set[str]) -> bool:
    """An instructor in the term, or someone who can teach an offered course (card or pool, baseline included)."""
    return (name in (ws.get("instructors") or [])
            or any(x in offered for x in c["fields"].get("can_teach") or [])
            or any(name in (x.get("pool") or []) for x in ws.get("courses") or []))


def apply(ws: dict, baseline: dict) -> dict:
    offered = {c["id"] for c in ws.get("courses") or []}
    rep = {"matched": 0, "unmatched": [], "fields_added": 0, "kept_existing": 0, "courses_not_offered": 0,
           "preference_skipped": []}
    for prof in baseline["professors"]:
        name = match(ws, prof)
        if not name:
            rep["unmatched"].append(prof["name"])
            continue
        rep["matched"] += 1
        c = card(ws, name)
        added = []
        for f in FIELDS:
            v = prof["fields"].get(f)
            if not v:
                continue
            if f in c["fields"] or f in c["from"]:
                rep["kept_existing"] += 1
                continue
            if f == "can_teach":
                mine = {x["id"] for x in ws["courses"] if name in (x.get("pool") or [])}
                keep = [x for x in v if x in offered and x not in mine]
                rep["courses_not_offered"] += sum(1 for x in v if x not in offered)
                if not keep:
                    continue
                v = keep
            if f == "preference" and not teaches(ws, name, c, offered):
                rep["preference_skipped"].append(name)  # its rule would name an unknown instructor
                continue
            c["fields"][f], c["from"][f] = v, "notes"  # "notes" = pending in the review list
            added.append(f)
        if added:
            c["baseline"] = {"source": baseline.get("source"), "generated": baseline.get("generated"), "loaded": now(),
                             "fields": added, "evidence": {f: prof["evidence"].get(f) for f in added},
                             "confidence": {f: prof["confidence"].get(f) for f in added}}
            sync_rules(ws, name)
            rep["fields_added"] += len(added)
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--term", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("baseline", type=Path)
    a = ap.parse_args(argv)
    baseline = json.loads(a.baseline.read_text(encoding="utf-8"))
    store = DbStore()
    if store.current()[0] != a.term:
        store.switch(a.term)
    with store.lock:
        if not (store.ws.get("courses")):
            print(f"term {a.term} has no offering yet: start it (or import it) first")
            return 1
        rep = apply(store.ws, baseline)
        if a.dry_run:
            store.reload()  # drop everything
        else:
            store.save()
    print(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

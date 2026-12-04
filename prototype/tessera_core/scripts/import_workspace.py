"""One-time: load an existing workspace.json as a term's entry in the database, and report every instructor
that matches no person (they keep their cards under the name; nothing is dropped).

  python scripts/import_workspace.py --term 202720 path/to/workspace.json [--replace]

- The source file is only read: never modified, renamed or deleted.
- The term is created if it does not exist yet. A term that already has an entry is refused unless --replace.
- Uses TESSERA_DB like the app (default tessera.db in this folder).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import reference as ref  # noqa: E402
from db import workspace as dbw  # noqa: E402
from db.engine import ensure_ready, transaction  # noqa: E402
from db.errors import Refused  # noqa: E402
from db.store import DbStore, loaded  # noqa: E402


def import_file(term_id: str, path: Path, replace: bool = False) -> dict:
    """Import and return the report: {term, version, cards, rules, unmatched: [names]}."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))  # read only
    dbw.check_file(data)
    with transaction(ensure_ready()) as s:
        ref.ensure_term(s, term_id)
    store = DbStore()
    version = store.put_entry(term_id, data, replace, by="import")
    ws = loaded(data)
    with transaction(ensure_ready()) as s:
        matched = dbw.match_instructors(s, ws)
    return {"term": term_id, "version": version, "cards": len(ws.get("cards") or {}), "rules": len(ws["rules"]),
            "instructors": len(matched), "unmatched": sorted(n for n, pid in matched.items() if pid is None)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--term", required=True, help="Banner term code, e.g. 202720")
    ap.add_argument("--replace", action="store_true", help="replace the term's entry if it has one")
    ap.add_argument("file", type=Path)
    a = ap.parse_args(argv)
    try:
        rep = import_file(a.term, a.file, a.replace)
    except (Refused, OSError, json.JSONDecodeError) as e:
        print(f"not imported: {e}", file=sys.stderr)
        return 1
    print(f"term {rep['term']}: workspace stored (version {rep['version']}): {rep['cards']} cards, "
          f"{rep['rules']} rules, {rep['instructors']} instructors")
    if rep["unmatched"]:
        print(f"{len(rep['unmatched'])} instructors match no person (cards kept under the name, person_id empty):")
        for n in rep["unmatched"]:
            print(f"  - {n}")
    else:
        print("every instructor matches a person")
    return 0


if __name__ == "__main__":
    sys.exit(main())

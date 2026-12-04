"""The app's workspace store on the database: the same interface as `api/workspace.py` `Store`
(`ws`, `lock`, `save()`, `replace()`, `progress`), holding the CURRENT term's entry.

- `ws` is the current term's entry, loaded from the `workspace` table (an empty workspace when the term has
  none yet). The app never reads or writes workspace.json.
- `save()` writes it back in one transaction (with its change_log row) and bumps the entry's version.
- Stale saves are refused: a request carries the version its page last saw (`X-Workspace-Version`, handled
  in api/main.py through `REQUEST`). If someone else saved the term after that version, the save raises
  `Stale` (HTTP 409) and the in-memory copy is reloaded from the database, so the refused change is dropped.
  A tab's own earlier saves never count against it (`X-Tessera-Client`), nor do saves made by the server's own
  background jobs (card reading), which run outside any request.
- One process: the in-memory copy is the truth between saves. A save made by another process is still
  caught (the stored version moved), refused, and reloaded.
"""

from __future__ import annotations

import contextvars
import copy
import json
import threading
from dataclasses import dataclass

from db import cards as dbcards
from db import changes
from db import workspace as dbw
from db.start_term import seat_edits, seat_values
from db.engine import ensure_ready, transaction
from db.errors import Refused
from db.workspace import Stale


@dataclass
class RequestInfo:
    client: str          # the tab (X-Tessera-Client), or "anon-<n>" for a request without one
    seen: int | None     # the version the page last saw (X-Workspace-Version), None = no check
    term: str | None     # the term the page shows (X-Workspace-Term), None = no check


REQUEST: contextvars.ContextVar[RequestInfo | None] = contextvars.ContextVar("tessera_request", default=None)
SERVER = "server"  # saves made outside a request (background jobs)
KEEP_SAVES = 500   # how many recent saves (version, client) are remembered for the stale check


EXTRA_KEYS = ("start_report",)  # entry keys added by the data foundation (Store._load would drop them)


class Entry(dict):
    """The workspace dict, plus the entry's version for the view (`db_version`); behaves as a plain dict."""

    db_version: int | None = None


def loaded(data: dict) -> dict:
    """A stored or imported entry as the app expects it: the same steps `Store._load` takes on a file."""
    from api.cards import migrate_cards
    from api.defaults import seed_defaults
    from api.workspace import empty
    from db.rules import ensure_scopes
    base = empty()
    base.update({k: v for k, v in data.items() if k in base or k in EXTRA_KEYS})
    migrate_cards(base)
    base["settings"] = {**empty()["settings"], **(base.get("settings") or {})}
    seed_defaults(base)
    ensure_scopes(base)
    return base


class DbStore:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.progress = None
        self.term_id: str | None = None
        self.version = 0
        self._ws: Entry | None = None
        self._saves: list[tuple[int, str]] = []   # (version, client) of saves since `_base`
        self._base = 0                           # the version loaded; saves before it are unknown
        self._stored: dict[str, str] = {}        # top-level key -> JSON as last stored (for "changed")
        self._seats: dict = {}                   # seat inputs as last stored (for the seats edit history)
        self._hooks = Hooks()

    # ------------------------------------------------------------------ loading

    def engine(self):
        return ensure_ready(self.db_path)

    @property
    def ws(self) -> Entry:
        with self.lock:
            if self._ws is None:
                self._load()
            return self._ws

    def _load(self, term_id: str | None = None) -> None:
        with transaction(self.engine()) as s:
            tid = term_id or dbw.ensure_current_term(s)
            row = dbw.get_entry(s, tid)
            data, version = (copy.deepcopy(row.data), row.version) if row else ({}, 0)
            data = self._hooks.resolve(s, tid, data)
            ws = Entry(loaded(data))
            dbcards.link_people(s, ws, recheck=True)  # people added since (a faculty import) are found
        ws.db_version = version
        self.term_id, self.version, self._ws = tid, version, ws
        self._saves, self._base = [], version
        self._stored = {} if not row else {k: _dump(v) for k, v in row.data.items()}
        self._seats = seat_values(ws)

    def reload(self) -> None:
        with self.lock:
            self._ws = None
            self._load()

    def current(self) -> tuple[str, int]:
        """(current term, its version), loading if needed."""
        with self.lock:
            _ = self.ws
            return self.term_id, self.version

    # ------------------------------------------------------------------ the stale check

    def stale(self, info: RequestInfo | None) -> str | None:
        """Why a request's write must be refused, or None. Saves by the same tab or by the server never count."""
        if info is None or (info.seen is None and info.term is None):
            return None
        with self.lock:
            term, version = self.current()
            if info.term is not None and info.term != term:
                return "the current term changed in another window; reload"
            if info.seen is None or info.seen == version:
                return None
            if info.seen > version or info.seen < self._base:
                return "someone else changed this term; reload"
            if any(v > info.seen and c not in (info.client, SERVER) for v, c in self._saves):
                return "someone else changed this term; reload"
            return None

    # ------------------------------------------------------------------ saving

    def save(self, during=None) -> None:
        """Write the entry back. `during(session)` runs first in the SAME transaction (a change to the
        reference data that goes with this workspace change: both are saved, or neither)."""
        from api.defaults import seed_defaults
        from api.workspace import now
        from db.rules import ensure_scopes
        info = REQUEST.get()
        with self.lock:
            ws = self.ws
            why = self.stale(info)
            if why:
                self.reload()  # drop the refused change
                raise Stale(why)
            seed_defaults(ws)  # also after a reset or an import, as Store.save does
            ensure_scopes(ws)
            ws["saved_at"] = now()
            client = info.client if info else SERVER
            seats = seat_values(ws)
            old_ids = {c for c, _, _ in self._seats}
            ws["history"] = (ws.get("history") or []) + seat_edits(
                {k: v for k, v in self._seats.items() if k[0] in seats_courses(ws)},
                {k: v for k, v in seats.items() if k[0] in old_ids}, client, ws["saved_at"])
            try:
                with transaction(self.engine()) as s:
                    if during:
                        during(s)
                    dbcards.link_people(s, ws)
                    for e in dbcards.check_faculty(s, ws, json.loads(self._stored.get("cards") or "{}"),
                                                   ws["saved_at"]):
                        changes.log(s, "card", e["card"], "update", before={e["field"]: e["before"]},
                                    after={e["field"]: e["after"], "flagged": e["flagged"]}, term_id=self.term_id,
                                    by="person" if info else "agent")
                    data = self._hooks.persist(s, self.term_id, ws)
                    dumped = {k: _dump(v) for k, v in data.items()}
                    changed = sorted(k for k in dumped.keys() | self._stored.keys()
                                     if dumped.get(k) != self._stored.get(k) and k != "saved_at")
                    new = dbw.save_entry(s, self.term_id, data, self.version, changed,
                                         by="person" if info else "agent")
            except Stale:
                self.reload()  # another process saved: take its copy, refuse ours
                raise
            self.version, self._stored, self._seats = new, dumped, seats
            ws.db_version = new
            self._saves = (self._saves + [(new, client)])[-KEEP_SAVES:]
            self._base = max(self._base, self._saves[0][0] - 1) if len(self._saves) == KEEP_SAVES else self._base

    def replace(self, ws: dict) -> None:
        with self.lock:
            e = Entry(ws)
            e.db_version = self.version
            self._ws = e
            self.save()

    # ------------------------------------------------------------------ terms

    def busy(self) -> str | None:
        """Why the term cannot be switched now (a solve or a card reading is running), or None."""
        if self.progress:
            return "a solve is running"
        if self._ws is not None and any((c or {}).get("status") == "reading" for c in (self._ws.get("cards") or {}).values()):
            return "professor cards are being read"
        return None

    def switch(self, term_id: str) -> None:
        with self.lock:
            why = self.busy()
            if why:
                raise Refused(f"cannot change the term now: {why}")
            with transaction(self.engine()) as s:
                dbw.set_current_term(s, term_id)
            self._ws = None
            self._load(term_id)

    def entry_for(self, term_id: str) -> tuple[dict | None, int]:
        """Any term's entry as the app would load it (None when it has none), with its version."""
        with self.lock:
            if term_id == self.term_id and self._ws is not None and self.version:
                return copy.deepcopy(dict(self._ws)), self.version
        with transaction(self.engine()) as s:
            row = dbw.get_entry(s, term_id)
            if not row:
                dbw.ref.get_term(s, term_id)
                return None, 0
            data = self._hooks.resolve(s, term_id, copy.deepcopy(row.data))
            return loaded(data), row.version

    def put_entry(self, term_id: str, data: dict, replace: bool, by: str = "person") -> int:
        """Store a whole entry into a term (import-file / start-from): refused if the term already has one and
        `replace` is not set. The current term's in-memory copy is reloaded afterwards."""
        with self.lock:
            if term_id == self.term_id:
                why = self.busy()
                if why:
                    raise Refused(f"cannot replace the term now: {why}")
            data = loaded(dbw.check_file(copy.deepcopy(data)))
            with transaction(self.engine()) as s:
                read = dbw.term_status_for_import(s, term_id, replace)
                dbcards.link_people(s, data)  # unmatched instructors: card kept under the name, person_id None
                stored = self._hooks.persist(s, term_id, data)
                new = dbw.save_entry(s, term_id, stored, read, sorted(stored), by=by)
            if term_id == self.term_id:
                self.reload()
            return new


class Hooks:
    """How an entry is stored: `persist` turns the in-memory workspace into the stored JSON, `resolve` turns
    stored JSON back (data foundation B5 stores solver results as schedule versions here)."""

    def persist(self, s, term_id: str, ws: dict) -> dict:
        return json.loads(json.dumps(ws))

    def resolve(self, s, term_id: str, data: dict) -> dict:
        return data


def seats_courses(ws: dict) -> set[str]:
    return {c["id"] for c in ws.get("courses") or []}


def _dump(v) -> str:
    return json.dumps(v, sort_keys=True)

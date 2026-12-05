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
import hashlib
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


OLD_KEYS = ("usage", "llm_log", "llm_sent")   # B7: kept only by entries stored before; llm_call holds them now


def legacy_of(data: dict | None) -> dict:
    """The old AI-usage keys an entry really holds (not the empty defaults), to keep as they were stored."""
    out = {}
    for k in OLD_KEYS:
        v = (data or {}).get(k)
        if (k == "usage" and isinstance(v, dict) and v.get("calls")) or (k != "usage" and v):
            out[k] = v
    return out


class Entry(dict):
    """The workspace dict, plus the entry's version for the view (`db_version`), its term and the old
    AI-usage keys it was stored with (`legacy`); behaves as a plain dict."""

    db_version: int | None = None
    term_id: str | None = None
    legacy: dict | None = None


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
        ws.db_version, ws.term_id, ws.legacy = version, tid, legacy_of(row.data if row else None)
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

    def version_of(self, res) -> int | None:
        """The draft already saved for this result in the current term (B5), or None."""
        with self.lock:
            return self._hooks.version_of(self.term_id, res)

    def replace(self, ws: dict) -> None:
        with self.lock:
            e = Entry(ws)
            old = self._ws
            e.db_version, e.term_id = self.version, self.term_id
            e.legacy = old.legacy if old is not None and old.legacy is not None else None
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


POINTER = "$version"
SLOTS = (("result", None), ("draft_result", None), ("compare", "a"), ("compare", "b"))
SLOT_NOTES = {"result": "solve, saved automatically", "draft_result": "assistant's solve, saved automatically",
              "a": "A (students first), saved automatically", "b": "B (professors first), saved automatically"}


def result_hash(res: dict) -> str:
    return hashlib.sha256(json.dumps(res, sort_keys=True, default=str).encode()).hexdigest()


def _slot(data: dict, key: str, sub: str | None):
    box = data.get(key) if sub else data
    name = sub or key
    return (box, name) if isinstance(box, dict) else (None, name)


def pointers(data: dict | None) -> dict[str, int]:
    """Stored entry -> {"result" | "draft_result" | "compare.a" | "compare.b": version id} it points to."""
    out = {}
    for key, sub in SLOTS:
        box, name = _slot(data or {}, key, sub)
        v = (box or {}).get(name)
        if isinstance(v, dict) and set(v) == {POINTER} and isinstance(v[POINTER], int):
            out[f"{key}.{sub}" if sub else key] = v[POINTER]
    return out


class Hooks:
    """How an entry is stored (data foundation B5).

    `persist` turns the in-memory workspace into the stored JSON: each solved result (`result`,
    `draft_result`, `compare.a`, `compare.b`) is saved once as a Tessera draft `schedule_version` (with the
    whole answer in `schedule_version.result`) and the entry keeps only `{"$version": id}`. The same answer
    saved again (unchanged, or moved from a slot to another: Use) points to the same version. Older automatic
    drafts are pruned to the last `KEEP_DRAFTS` of the term (never approved ones, never one the entry points
    to, never one a person saved by hand). `resolve` turns pointers back into full results, so the app and the
    API see the same objects as before."""

    def __init__(self):
        self.known: dict[str, dict[str, int]] = {}   # term -> {hash of a result: its version id}

    def persist(self, s, term_id: str, ws: dict) -> dict:
        from db import schedules
        from db.models import ScheduleVersion
        data = json.loads(json.dumps(ws))
        # B7: AI usage lives in llm_call; an entry stored before keeps its old keys exactly as they were
        legacy = ws.legacy if getattr(ws, "legacy", None) is not None else legacy_of(data)
        for k in OLD_KEYS:
            data.pop(k, None)
        data.update(copy.deepcopy(legacy))
        known = self.known.setdefault(term_id, {})
        made = False
        for key, sub in SLOTS:
            box, name = _slot(data, key, sub)
            res = (box or {}).get(name)
            if not schedules.is_saveable(res):
                continue
            h = result_hash(res)
            vid = known.get(h)
            v = s.get(ScheduleVersion, vid) if vid else None
            if v is None or v.term_id != term_id:
                limit = (data.get("compare") or {}).get("time_limit") if sub else None
                try:
                    with s.begin_nested():   # a result the offering no longer explains: kept in the entry as is
                        v = schedules.save_auto(s, term_id, data, res, time_limit=limit)
                        v.note = SLOT_NOTES[name]
                except Exception:  # noqa: BLE001
                    continue
                known[h] = v.id
                made = True
            box[name] = {POINTER: v.id}
        if made:
            schedules.prune_drafts(s, term_id, keep=set(pointers(data).values()))
        return data

    def resolve(self, s, term_id: str, data: dict) -> dict:
        from db.models import ScheduleVersion
        known = self.known.setdefault(term_id, {})
        for key, sub in SLOTS:
            box, name = _slot(data, key, sub)
            v = (box or {}).get(name)
            if not (isinstance(v, dict) and set(v) == {POINTER}):
                continue
            row = s.get(ScheduleVersion, v[POINTER]) if isinstance(v[POINTER], int) else None
            if row is None or row.term_id != term_id or row.result is None:
                box[name] = None   # the draft is gone (or belongs to another term): nothing to show
                continue
            box[name] = copy.deepcopy(row.result)
            known[result_hash(box[name])] = row.id
        return data

    def version_of(self, term_id: str, res) -> int | None:
        """The version already saved for this result (None if none)."""
        if not isinstance(res, dict):
            return None
        return self.known.get(term_id, {}).get(result_hash(json.loads(json.dumps(res))))


def seats_courses(ws: dict) -> set[str]:
    return {c["id"] for c in ws.get("courses") or []}


def _dump(v) -> str:
    return json.dumps(v, sort_keys=True)

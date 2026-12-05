"""The database connection: one SQLite file, foreign keys ON for every connection.

- `TESSERA_DB`: the database file (default `tessera.db` in the app folder, gitignored).
- `TESSERA_FILES`: the folder for uploaded files (default `files/` in the app folder, gitignored).
- `TESSERA_MODE`: `local` (default) or `cloud` (fake data only: a permanent banner, imports need a confirmation).

Every write goes through the functions in this package, inside `transaction()`: all or nothing.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parent.parent  # the repository root (the app folder)
HERE = Path(__file__).resolve().parent

_engines: dict[str, Engine] = {}
_ready: set[str] = set()
_lock = threading.Lock()


def db_path() -> Path:
    return Path(os.environ.get("TESSERA_DB") or ROOT / "tessera.db")


def files_dir() -> Path:
    return Path(os.environ.get("TESSERA_FILES") or ROOT / "files")


MODES = ("local", "cloud")


def app_mode() -> str:
    """`local` or `cloud` (TESSERA_MODE). Any other value stops the app from starting."""
    m = (os.environ.get("TESSERA_MODE") or "local").strip().lower()
    if m not in MODES:
        raise ValueError(f"TESSERA_MODE must be one of {', '.join(MODES)}, not {m!r}")
    return m


def _on_connect(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")
    cur.close()


def make_engine(path: str | Path | None = None) -> Engine:
    """A new engine for one database file, with the foreign-key pragma on every connection."""
    p = Path(path) if path else db_path()
    eng = create_engine(f"sqlite:///{p}", future=True)
    event.listen(eng, "connect", _on_connect)
    return eng


def get_engine(path: str | Path | None = None) -> Engine:
    """The shared engine for a file (default: TESSERA_DB, read on every call so tests can switch it)."""
    key = str(Path(path) if path else db_path())
    with _lock:
        if key not in _engines:
            _engines[key] = make_engine(key)
        return _engines[key]


def alembic_config(path: str | Path | None = None):
    from alembic.config import Config

    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{Path(path) if path else db_path()}")
    return cfg


def upgrade(path: str | Path | None = None, revision: str = "head") -> None:
    """Create or upgrade the database file to the latest schema (Alembic)."""
    from alembic import command

    command.upgrade(alembic_config(path), revision)


def ensure_ready(path: str | Path | None = None) -> Engine:
    """Engine for the file, upgraded to head once per process (used by the API)."""
    eng = get_engine(path)
    key = str(eng.url.database)
    if key not in _ready:
        upgrade(key)
        _ready.add(key)
    return eng


def dispose_all() -> None:
    """Close every cached engine (tests switch files)."""
    with _lock:
        for e in _engines.values():
            e.dispose()
        _engines.clear()
        _ready.clear()


@contextmanager
def transaction(engine: Engine | None = None) -> Iterator[Session]:
    """One unit of work: commit on success, roll back everything on any error."""
    factory = sessionmaker(bind=engine or get_engine(), expire_on_commit=False, future=True)
    with factory() as s, s.begin():
        yield s


@contextmanager
def look(engine: Engine | None = None) -> Iterator[Session]:
    """A session for reading or trying things out: everything is rolled back at the end."""
    factory = sessionmaker(bind=engine or get_engine(), expire_on_commit=False, future=True)
    with factory() as s:
        try:
            yield s
        finally:
            s.rollback()

"""Alembic environment: SQLite in batch mode.

Foreign keys are switched OFF while a migration runs (SQLite batch mode rebuilds tables, and dropping a
table that others point to would otherwise cascade or fail), then every foreign key is checked before the
migration is committed.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import text

from db.engine import db_path, make_engine
from db.models import Base

config = context.config
target_metadata = Base.metadata


def _url_path() -> str:
    url = config.get_main_option("sqlalchemy.url") or ""
    return url.removeprefix("sqlite:///") if url.startswith("sqlite:///") else str(db_path())


def run_migrations_offline() -> None:
    context.configure(url=f"sqlite:///{_url_path()}", target_metadata=target_metadata,
                      literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_url_path())
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys = OFF")  # outside any transaction, so it takes effect
        conn.commit()
        context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
            bad = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
            if bad:
                raise RuntimeError(f"migration left broken foreign keys: {bad[:5]}")
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

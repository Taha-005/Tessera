"""Stage 1: a fresh database upgrades to head, and foreign keys are on for every connection."""

from __future__ import annotations

from alembic.script import ScriptDirectory
from sqlalchemy import text

from db import engine as dbe
from tests.db_helpers import _template, db  # noqa: F401  (fixtures)


def test_fresh_file_upgrades_to_head(tmp_path):
    path = tmp_path / "fresh.db"
    dbe.upgrade(path)
    head = ScriptDirectory.from_config(dbe.alembic_config(path)).get_current_head()
    eng = dbe.make_engine(path)
    with eng.connect() as c:
        assert c.execute(text("select version_num from alembic_version")).scalar() == head
    eng.dispose()


def test_upgrade_twice_is_harmless(tmp_path):
    path = tmp_path / "again.db"
    dbe.upgrade(path)
    dbe.upgrade(path)


def test_foreign_keys_on_for_every_connection(db):
    for _ in range(3):
        with db.connect() as c:
            assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
    with dbe.transaction() as s:
        assert s.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_env_vars_choose_files(db, tmp_path):
    assert dbe.db_path() == tmp_path / "tessera.db"
    assert dbe.files_dir() == tmp_path / "files"

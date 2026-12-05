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


def test_upgrade_with_data_keeps_rows_and_checks(tmp_path):
    """Stage 8 rebuilds `term` (batch mode): its rows, its CHECKs and the rows pointing at it must survive."""
    path = tmp_path / "old.db"
    dbe.upgrade(path, "0006")
    eng = dbe.make_engine(path)
    with eng.begin() as c:
        c.execute(text("insert into term(id, name, season, academic_year) values ('202710', 'Fall 2026-27', 'fall', '2026-27')"))
        c.execute(text("insert into course(code, kind) values ('EECE 901', 'lecture')"))
        c.execute(text("insert into section(term_id, crn, course_code) values ('202710', '90001', 'EECE 901')"))
        c.execute(text("insert into meeting(section_id, kind) values (1, 'lecture')"))
    eng.dispose()
    dbe.upgrade(path)
    eng = dbe.make_engine(path)
    with eng.connect() as c:
        assert c.execute(text("select count(*) from meeting")).scalar() == 1
        assert c.execute(text("select name from term")).scalar() == "Fall 2026-27"
        assert "ck_term_banner_code" in c.execute(text("select sql from sqlite_master where name = 'term'")).scalar()
        assert c.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    eng.dispose()

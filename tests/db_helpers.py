"""Shared fixtures for the database tests (tests/test_db_*.py). Invented data only.

Each test gets its own database file (a copy of one freshly upgraded file) and its own files folder.
"""

from __future__ import annotations

import shutil

import pytest

from db import engine as dbe


@pytest.fixture(scope="session")
def _template(tmp_path_factory):
    path = tmp_path_factory.mktemp("dbtemplate") / "template.db"
    dbe.upgrade(path)
    return path


@pytest.fixture
def db(_template, tmp_path, monkeypatch):
    """Engine for a fresh database at head; TESSERA_DB / TESSERA_FILES point at this test's folder."""
    path = tmp_path / "tessera.db"
    shutil.copy(_template, path)
    monkeypatch.setenv("TESSERA_DB", str(path))
    monkeypatch.setenv("TESSERA_FILES", str(tmp_path / "files"))
    dbe.dispose_all()
    eng = dbe.get_engine()
    dbe._ready.add(str(path))
    yield eng
    dbe.dispose_all()


@pytest.fixture
def client(db, tmp_path):
    """The whole app (TestClient) on this test's database; the workspace file is a throwaway."""
    from fastapi.testclient import TestClient

    from api.main import create_app

    return TestClient(create_app(tmp_path / "workspace_test.json"))


def make_xlsx(rows: list[list], sheet: str = "Sheet1", extra: dict[str, list[list]] | None = None) -> bytes:
    """A small Excel file from rows (first sheet), plus optional extra sheets."""
    import io

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    for name, more in (extra or {}).items():
        sh = wb.create_sheet(name)
        for r in more:
            sh.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def add_term(season: str = "fall", year: str = "2026-27") -> str:
    from db import reference as ref
    from db.engine import transaction

    with transaction() as s:
        return ref.ensure_term(s, ref.term_id_for(season, year)).id

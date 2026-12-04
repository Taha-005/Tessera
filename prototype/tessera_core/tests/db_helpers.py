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

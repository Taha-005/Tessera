import os
import shutil

import pytest

os.environ.setdefault("TESSERA_NO_DEFAULTS", "1")  # department defaults are tested on their own


@pytest.fixture(scope="session")
def _db_template(tmp_path_factory):
    """One database upgraded to head, copied for every test (fast; same schema as Alembic makes)."""
    from db import engine as dbe
    path = tmp_path_factory.mktemp("db_template") / "template.db"
    dbe.upgrade(path)
    return path


@pytest.fixture(autouse=True)
def _own_database(_db_template, tmp_path, monkeypatch):
    """Every test gets its own database and files folder: the app keeps its workspace in the database, and
    no test may ever touch the real TESSERA_DB."""
    from db import engine as dbe
    path = tmp_path / "tessera.db"
    shutil.copy(_db_template, path)
    monkeypatch.setenv("TESSERA_DB", str(path))
    monkeypatch.setenv("TESSERA_FILES", str(tmp_path / "files"))
    monkeypatch.delenv("TESSERA_MODE", raising=False)
    dbe.dispose_all()
    dbe._ready.add(str(path))
    yield
    dbe.dispose_all()

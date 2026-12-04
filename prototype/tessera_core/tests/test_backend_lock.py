"""Regression: a second backend on the same database made every save 409 "stale" (time limit snapped back)."""

import subprocess
import sys

import pytest

from api.main import hold_backend_lock
from api.models import Settings


def test_second_backend_on_same_db_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("TESSERA_DB", str(tmp_path / "t.db"))
    hold_backend_lock()
    hold_backend_lock()  # same process again: fine (tests build many apps)
    other = subprocess.run([sys.executable, "-c", "from api.main import hold_backend_lock; hold_backend_lock()"],
                           capture_output=True, text=True, env={**__import__("os").environ})
    assert other.returncode != 0 and "another Tessera backend" in other.stderr


def test_time_limit_up_to_20_minutes():
    assert Settings(time_limit=1200).time_limit == 1200 and Settings().time_limit == 120
    with pytest.raises(ValueError):
        Settings(time_limit=1201)

# Database: decisions made without asking

One line each: the choice, then why. Newest stage last.

## Stage 1: setup
- Python 3.13 venv in this container (README asks 3.12): only version available here; nothing used is 3.13-only.
- Baseline (before any change): 181 pass, 7 fail (`test_assistant.py`), 2 skipped, 3 modules fail to import; `pytest -q tests` stops at collection, so the baseline is measured with `--ignore` on the 3 broken modules (or `--continue-on-collection-errors`).
- Pinned SQLAlchemy 2.0.58, Alembic 1.20.1 and python-multipart 0.0.34 (FastAPI needs it for the file upload form): the versions installed and tested here.
- Foreign keys are switched OFF while a migration runs and checked with `PRAGMA foreign_key_check` before commit: SQLite batch mode rebuilds tables, and dropping a referenced table with FKs on would cascade-delete children.
- The API upgrades the database to head on first use (`db.engine.ensure_ready`): the app works without a manual Alembic step; Alembic stays the only way the schema changes.
- Test fixtures live in `tests/db_helpers.py` (imported by each `test_db_*.py`), not in `tests/conftest.py`: existing files stay untouched.
- Each test copies one database upgraded once per session: same schema as Alembic produces, much faster than upgrading per test.
- `files/` is ignored only at this folder's top (`/files/`); `*.db` everywhere.

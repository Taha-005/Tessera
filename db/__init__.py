"""Tessera database (SQLite + SQLAlchemy + Alembic): everything that spans terms or must be kept.

Every write goes through the functions in this package (db/<area>.py); nothing else touches the tables.
The live working copy of a term (api/workspace.py `Store`, workspace.json) is not stored here yet.
"""

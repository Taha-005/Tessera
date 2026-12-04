"""Data foundation B5: schedule_version.result (the solver's whole answer, so the workspace can point to a
saved draft instead of holding a copy). Added with ALTER TABLE ADD COLUMN: the table is not rebuilt, so the
approval triggers stay as they are.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('schedule_version', sa.Column('result', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.execute("ALTER TABLE schedule_version DROP COLUMN result")

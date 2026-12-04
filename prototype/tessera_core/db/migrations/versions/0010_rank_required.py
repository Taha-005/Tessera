"""Data foundation B2: rank.courses_required (the required teaching load per term, a target).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('rank', schema=None) as batch_op:
        batch_op.add_column(sa.Column('courses_required', sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            'courses_required', 'courses_required IS NULL OR (courses_required >= 0 AND courses_required <= 20)')


def downgrade() -> None:
    with op.batch_alter_table('rank', schema=None) as batch_op:
        batch_op.drop_constraint('ck_rank_courses_required', type_='check')
        batch_op.drop_column('courses_required')

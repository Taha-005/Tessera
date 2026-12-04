"""Data foundation B3: course_format (a course's usual parts and number of sections, kept across terms).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('course_format',
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('format', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("course_code = upper(course_code) AND course_code = trim(course_code) AND course_code LIKE '% %'",
                       name=op.f('ck_course_format_code')),
    sa.PrimaryKeyConstraint('course_code', name=op.f('pk_course_format'))
    )


def downgrade() -> None:
    op.drop_table('course_format')

"""Stage 6: catalogue plans.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('catalogue_plan',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('catalogue_year', sa.Text(), nullable=False),
    sa.Column('program', sa.Text(), nullable=False),
    sa.Column('term_no', sa.Integer(), nullable=False),
    sa.Column('season', sa.Text(), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=True),
    sa.Column('placeholder', sa.Text(), nullable=True),
    sa.Column('credits', sa.Integer(), nullable=True),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("catalogue_year GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND CAST(substr(catalogue_year, 6, 2) AS INTEGER) = (CAST(substr(catalogue_year, 1, 4) AS INTEGER) + 1) % 100", name=op.f('ck_catalogue_plan_catalogue_year')),
    sa.CheckConstraint("course_code IS NULL OR (course_code = upper(trim(course_code)) AND course_code LIKE '% %')", name=op.f('ck_catalogue_plan_course_code')),
    sa.CheckConstraint("placeholder IS NULL OR trim(placeholder) <> ''", name=op.f('ck_catalogue_plan_placeholder')),
    sa.CheckConstraint("program IN ('CCE', 'CSE', 'ECE')", name=op.f('ck_catalogue_plan_program')),
    sa.CheckConstraint("season = CASE term_no % 3 WHEN 1 THEN 'fall' WHEN 2 THEN 'spring' ELSE 'summer' END", name=op.f('ck_catalogue_plan_season')),
    sa.CheckConstraint('(course_code IS NULL) <> (placeholder IS NULL)', name=op.f('ck_catalogue_plan_course_xor_placeholder')),
    sa.CheckConstraint('credits IS NULL OR credits >= 0', name=op.f('ck_catalogue_plan_credits')),
    sa.CheckConstraint('term_no BETWEEN 1 AND 11', name=op.f('ck_catalogue_plan_term_no')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_catalogue_plan_document_id_document')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_catalogue_plan')),
    sa.UniqueConstraint('catalogue_year', 'program', 'term_no', 'course_code', name='uq_catalogue_plan_course')
    )


def downgrade() -> None:
    op.drop_table('catalogue_plan')

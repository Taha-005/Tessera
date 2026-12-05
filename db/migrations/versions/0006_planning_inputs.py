"""Stage 7: projections and planning inputs (projection, dept_core_plan, other_demand, lab_category).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('dept_core_plan',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('season', sa.Text(), nullable=False),
    sa.Column('cohort', sa.Text(), nullable=False),
    sa.Column('program', sa.Text(), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("cohort IN ('E1', 'E2', 'E3', 'E4')", name=op.f('ck_dept_core_plan_cohort')),
    sa.CheckConstraint("course_code = upper(trim(course_code)) AND course_code LIKE '% %'", name=op.f('ck_dept_core_plan_course_code')),
    sa.CheckConstraint("program IN ('CCE', 'CSE', 'ECE')", name=op.f('ck_dept_core_plan_program')),
    sa.CheckConstraint("season IN ('fall', 'spring')", name=op.f('ck_dept_core_plan_season')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_dept_core_plan_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_dept_core_plan_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_dept_core_plan')),
    sa.UniqueConstraint('term_id', 'season', 'cohort', 'program', 'course_code', name='uq_dept_core_plan_row')
    )
    op.create_table('lab_category',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('category', sa.Text(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("category IN ('core', 'restricted_CCE', 'restricted_CSE', 'restricted_ECE', 'elective')", name=op.f('ck_lab_category_category')),
    sa.CheckConstraint("course_code = upper(trim(course_code)) AND course_code LIKE '% %'", name=op.f('ck_lab_category_course_code')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_lab_category_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_lab_category_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lab_category')),
    sa.UniqueConstraint('term_id', 'course_code', 'category', name='uq_lab_category_row')
    )
    op.create_table('other_demand',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('department', sa.Text(), nullable=True),
    sa.Column('cohort', sa.Text(), nullable=True),
    sa.Column('students', sa.Integer(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('only_other_dept', sa.Boolean(), server_default=sa.text('0'), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("cohort IS NULL OR cohort IN ('E1', 'E2', 'E3', 'E4')", name=op.f('ck_other_demand_cohort')),
    sa.CheckConstraint("course_code = upper(trim(course_code)) AND course_code LIKE '% %'", name=op.f('ck_other_demand_course_code')),
    sa.CheckConstraint('only_other_dept = 1 OR (department IS NOT NULL AND students IS NOT NULL)', name=op.f('ck_other_demand_demand')),
    sa.CheckConstraint('students IS NULL OR students >= 0', name=op.f('ck_other_demand_students')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_other_demand_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_other_demand_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_other_demand'))
    )
    op.create_table('projection',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('cohort', sa.Text(), nullable=False),
    sa.Column('program', sa.Text(), nullable=False),
    sa.Column('students', sa.Integer(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("cohort IN ('E1', 'E2', 'E3', 'E4')", name=op.f('ck_projection_cohort')),
    sa.CheckConstraint("program IN ('CCE', 'CSE', 'ECE')", name=op.f('ck_projection_program')),
    sa.CheckConstraint('students >= 0', name=op.f('ck_projection_students')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_projection_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_projection_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_projection')),
    sa.UniqueConstraint('term_id', 'cohort', 'program', name='uq_projection_term_cohort_program')
    )


def downgrade() -> None:
    op.drop_table('projection')
    op.drop_table('other_demand')
    op.drop_table('lab_category')
    op.drop_table('dept_core_plan')

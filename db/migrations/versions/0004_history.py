"""Stage 4: history tables (section, meeting, teaching), used by the faculty list and the schedule reader.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('section',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('crn', sa.Text(), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('number', sa.Text(), nullable=True),
    sa.Column('seat_cap', sa.Integer(), nullable=True),
    sa.Column('min_cap', sa.Integer(), nullable=True),
    sa.Column('max_cap', sa.Integer(), nullable=True),
    sa.Column('reserved_for', sa.Text(), nullable=True),
    sa.Column('restriction', sa.Text(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('document_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("crn GLOB '[0-9][0-9][0-9][0-9][0-9]'", name=op.f('ck_section_crn')),
    sa.CheckConstraint('(seat_cap IS NULL OR seat_cap >= 0) AND (min_cap IS NULL OR min_cap >= 0) AND (max_cap IS NULL OR max_cap >= 0)', name=op.f('ck_section_caps')),
    sa.ForeignKeyConstraint(['course_code'], ['course.code'], name=op.f('fk_section_course_code_course'), onupdate='CASCADE'),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_section_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_section_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_section')),
    sa.UniqueConstraint('term_id', 'crn', name='uq_section_term_crn')
    )
    op.create_table('meeting',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('section_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('days', sa.Text(), nullable=True),
    sa.Column('start', sa.Text(), nullable=True),
    sa.Column('end', sa.Text(), nullable=True),
    sa.Column('building', sa.Text(), nullable=True),
    sa.Column('room', sa.Text(), nullable=True),
    sa.Column('document_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("days IS NULL OR days IN ('M', 'T', 'MT', 'W', 'MW', 'TW', 'MTW', 'R', 'MR', 'TR', 'MTR', 'WR', 'MWR', 'TWR', 'MTWR', 'F', 'MF', 'TF', 'MTF', 'WF', 'MWF', 'TWF', 'MTWF', 'RF', 'MRF', 'TRF', 'MTRF', 'WRF', 'MWRF', 'TWRF', 'MTWRF')", name=op.f('ck_meeting_days')),
    sa.CheckConstraint("kind IN ('lecture', 'recitation', 'lab')", name=op.f('ck_meeting_kind')),
    sa.CheckConstraint('(start IS NULL AND "end" IS NULL AND days IS NULL) OR (start GLOB \'[0-2][0-9]:[0-5][0-9]\' AND "end" GLOB \'[0-2][0-9]:[0-5][0-9]\' AND start < "end" AND days IS NOT NULL)', name=op.f('ck_meeting_time')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_meeting_document_id_document')),
    sa.ForeignKeyConstraint(['section_id'], ['section.id'], name=op.f('fk_meeting_section_id_section'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_meeting'))
    )
    op.create_table('teaching',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('section_id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=True),
    sa.Column('name_as_written', sa.Text(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("trim(name_as_written) <> ''", name=op.f('ck_teaching_name')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_teaching_document_id_document')),
    sa.ForeignKeyConstraint(['person_id'], ['person.id'], name=op.f('fk_teaching_person_id_person')),
    sa.ForeignKeyConstraint(['section_id'], ['section.id'], name=op.f('fk_teaching_section_id_section'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_teaching')),
    sa.UniqueConstraint('section_id', 'name_as_written', name='uq_teaching_section_name')
    )


def downgrade() -> None:
    op.drop_table('teaching')
    op.drop_table('meeting')
    op.drop_table('section')

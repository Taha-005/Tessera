"""Stage 8: saved schedules (schedule_version, schedule_row), triggers that freeze approved versions,
and the foreign key from term.approved_version_id.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

# Approved versions are frozen in SQL; a term may only point at one of its own approved versions.
TRIGGERS = [
    """CREATE TRIGGER schedule_version_no_approved_insert BEFORE INSERT ON schedule_version
       WHEN NEW.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'save a schedule version as a draft, then approve it'); END""",
    """CREATE TRIGGER schedule_version_frozen_update BEFORE UPDATE ON schedule_version
       WHEN OLD.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'an approved schedule version cannot be changed'); END""",
    """CREATE TRIGGER schedule_version_frozen_delete BEFORE DELETE ON schedule_version
       WHEN OLD.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'an approved schedule version cannot be deleted'); END""",
    """CREATE TRIGGER schedule_row_frozen_insert BEFORE INSERT ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = NEW.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows cannot be added to an approved schedule version'); END""",
    """CREATE TRIGGER schedule_row_frozen_update BEFORE UPDATE ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = OLD.version_id) = 'approved'
          OR (SELECT status FROM schedule_version WHERE id = NEW.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows of an approved schedule version cannot be changed'); END""",
    """CREATE TRIGGER schedule_row_frozen_delete BEFORE DELETE ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = OLD.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows of an approved schedule version cannot be deleted'); END""",
    """CREATE TRIGGER term_approved_version_check BEFORE UPDATE OF approved_version_id ON term
       WHEN NEW.approved_version_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM schedule_version v WHERE v.id = NEW.approved_version_id AND v.term_id = NEW.id
            AND v.status = 'approved')
       BEGIN SELECT RAISE(ABORT, 'a term can only point at one of its own approved versions'); END""",
]


def upgrade() -> None:
    op.create_table('schedule_version',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('mode', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default='draft', nullable=False),
    sa.Column('inputs', sa.JSON(), nullable=True),
    sa.Column('solver_commit', sa.Text(), nullable=True),
    sa.Column('seed', sa.Integer(), nullable=True),
    sa.Column('time_limit', sa.Float(), nullable=True),
    sa.Column('check', sa.JSON(), nullable=True),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('approved_by', sa.Integer(), nullable=True),
    sa.Column('approved_at', sa.Text(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.CheckConstraint("(status = 'approved') = (approved_at IS NOT NULL)", name=op.f('ck_schedule_version_approved_at')),
    sa.CheckConstraint("mode IS NULL OR mode IN ('A', 'B')", name=op.f('ck_schedule_version_mode')),
    sa.CheckConstraint("origin IN ('tessera', 'department')", name=op.f('ck_schedule_version_origin')),
    sa.CheckConstraint("status IN ('draft', 'approved')", name=op.f('ck_schedule_version_status')),
    sa.CheckConstraint('number >= 1', name=op.f('ck_schedule_version_number')),
    sa.ForeignKeyConstraint(['approved_by'], ['user.id'], name=op.f('fk_schedule_version_approved_by_user')),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], name=op.f('fk_schedule_version_created_by_user')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_schedule_version_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_schedule_version')),
    sa.UniqueConstraint('term_id', 'number', name='uq_schedule_version_term_number')
    )
    op.create_table('schedule_row',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=False),
    sa.Column('crn', sa.Text(), nullable=True),
    sa.Column('level', sa.Text(), nullable=True),
    sa.Column('course', sa.Text(), nullable=False),
    sa.Column('base_course', sa.Text(), nullable=False),
    sa.Column('part', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('credits', sa.Integer(), nullable=True),
    sa.Column('section', sa.Text(), nullable=True),
    sa.Column('major', sa.Text(), nullable=True),
    sa.Column('restriction', sa.Text(), nullable=True),
    sa.Column('days', sa.Text(), nullable=True),
    sa.Column('start', sa.Text(), nullable=True),
    sa.Column('end', sa.Text(), nullable=True),
    sa.Column('room', sa.Text(), nullable=True),
    sa.Column('min_cap', sa.Integer(), nullable=True),
    sa.Column('max_cap', sa.Integer(), nullable=True),
    sa.Column('instructor', sa.Integer(), nullable=True),
    sa.Column('instructor_name', sa.Text(), nullable=True),
    sa.CheckConstraint("crn IS NULL OR crn GLOB '[0-9][0-9][0-9][0-9][0-9]'", name=op.f('ck_schedule_row_crn')),
    sa.CheckConstraint("days IS NULL OR days IN ('M', 'T', 'MT', 'W', 'MW', 'TW', 'MTW', 'R', 'MR', 'TR', 'MTR', 'WR', 'MWR', 'TWR', 'MTWR', 'F', 'MF', 'TF', 'MTF', 'WF', 'MWF', 'TWF', 'MTWF', 'RF', 'MRF', 'TRF', 'MTRF', 'WRF', 'MWRF', 'TWRF', 'MTWRF')", name=op.f('ck_schedule_row_days')),
    sa.CheckConstraint("part IN ('lecture', 'recitation', 'lab')", name=op.f('ck_schedule_row_part')),
    sa.CheckConstraint('(start IS NULL AND "end" IS NULL) OR (start GLOB \'[0-2][0-9]:[0-5][0-9]\' AND "end" GLOB \'[0-2][0-9]:[0-5][0-9]\' AND start < "end")', name=op.f('ck_schedule_row_time')),
    sa.ForeignKeyConstraint(['instructor'], ['person.id'], name=op.f('fk_schedule_row_instructor_person')),
    sa.ForeignKeyConstraint(['version_id'], ['schedule_version.id'], name=op.f('fk_schedule_row_version_id_schedule_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_schedule_row'))
    )
    with op.batch_alter_table('term', schema=None) as batch_op:
        batch_op.create_foreign_key('fk_term_approved_version_id_schedule_version', 'schedule_version', ['approved_version_id'], ['id'], use_alter=True)
    for sql in TRIGGERS:
        op.execute(sql)


def downgrade() -> None:
    for name in ("schedule_version_no_approved_insert", "schedule_version_frozen_update",
                 "schedule_version_frozen_delete", "schedule_row_frozen_insert", "schedule_row_frozen_update",
                 "schedule_row_frozen_delete", "term_approved_version_check"):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    with op.batch_alter_table('term', schema=None) as batch_op:
        batch_op.drop_constraint('fk_term_approved_version_id_schedule_version', type_='foreignkey')
    op.drop_table('schedule_row')
    op.drop_table('schedule_version')

"""Stage 2: reference tables (term, rank + seed, person, course, lecture/lab course, cross_list, user).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

RANKS = ("Professor", "Associate Professor", "Assistant Professor", "Senior Lecturer", "Lecturer",
         "Instructor")


def upgrade() -> None:
    op.create_table('course',
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.CheckConstraint("(kind = 'lab') = (substr(code, -1) = 'L')", name=op.f('ck_course_lab_ends_in_l')),
    sa.CheckConstraint("code = upper(code) AND code = trim(code) AND code LIKE '% %'", name=op.f('ck_course_code')),
    sa.CheckConstraint("kind IN ('lecture', 'lab')", name=op.f('ck_course_kind')),
    sa.PrimaryKeyConstraint('code', name=op.f('pk_course')),
    sa.UniqueConstraint('code', 'kind', name='uq_course_code_kind')
    )
    op.create_table('rank',
    sa.Column('name', sa.Text(), nullable=False),
    sa.CheckConstraint("trim(name) <> ''", name=op.f('ck_rank_name')),
    sa.PrimaryKeyConstraint('name', name=op.f('pk_rank'))
    )
    op.create_table('term',
    sa.Column('id', sa.String(length=6), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('season', sa.Text(), nullable=False),
    sa.Column('academic_year', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='planning', nullable=False),
    sa.Column('approved_version_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("academic_year GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND CAST(substr(academic_year, 6, 2) AS INTEGER) = (CAST(substr(academic_year, 1, 4) AS INTEGER) + 1) % 100", name=op.f('ck_term_academic_year')),
    sa.CheckConstraint("id GLOB '[0-9][0-9][0-9][0-9][123]0' AND CAST(substr(id, 1, 4) AS INTEGER) = CAST(substr(academic_year, 1, 4) AS INTEGER) + 1 AND substr(id, 5, 2) = CASE season WHEN 'fall' THEN '10' WHEN 'spring' THEN '20' ELSE '30' END", name=op.f('ck_term_banner_code')),
    sa.CheckConstraint("season IN ('fall', 'spring', 'summer')", name=op.f('ck_term_season')),
    sa.CheckConstraint("status IN ('history', 'planning', 'approved')", name=op.f('ck_term_status')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_term'))
    )
    op.create_table('user',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('role', sa.Text(), nullable=False),
    sa.CheckConstraint("role IN ('admin', 'scheduler', 'viewer')", name=op.f('ck_user_role')),
    sa.CheckConstraint("trim(name) <> ''", name=op.f('ck_user_name')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user')),
    sa.UniqueConstraint('name', name=op.f('uq_user_name'))
    )
    op.create_table('cross_list',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('course_code', sa.Text(), nullable=False),
    sa.Column('also_code', sa.Text(), nullable=False),
    sa.CheckConstraint('course_code < also_code', name=op.f('ck_cross_list_one_order')),
    sa.CheckConstraint('course_code <> also_code', name=op.f('ck_cross_list_not_itself')),
    sa.ForeignKeyConstraint(['also_code'], ['course.code'], name=op.f('fk_cross_list_also_code_course'), onupdate='CASCADE'),
    sa.ForeignKeyConstraint(['course_code'], ['course.code'], name=op.f('fk_cross_list_course_code_course'), onupdate='CASCADE'),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_cross_list_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_cross_list')),
    sa.UniqueConstraint('term_id', 'course_code', 'also_code', name='uq_cross_list_pair')
    )
    op.create_table('lab_course',
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), server_default='lab', nullable=False),
    sa.Column('prefix', sa.Text(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('credits', sa.Integer(), nullable=True),
    sa.Column('department', sa.Text(), nullable=True),
    sa.CheckConstraint("kind = 'lab'", name=op.f('ck_lab_course_kind')),
    sa.CheckConstraint("prefix = upper(trim(prefix)) AND prefix <> ''", name=op.f('ck_lab_course_prefix')),
    sa.CheckConstraint("substr(code, 1, length(prefix) + 4) = prefix || ' ' || printf('%03d', number)", name=op.f('ck_lab_course_code_matches')),
    sa.CheckConstraint('credits IS NULL OR credits >= 0', name=op.f('ck_lab_course_credits')),
    sa.CheckConstraint('number BETWEEN 0 AND 999', name=op.f('ck_lab_course_number')),
    sa.ForeignKeyConstraint(['code', 'kind'], ['course.code', 'course.kind'], name='fk_lab_course_code_course', onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('code', name=op.f('pk_lab_course'))
    )
    op.create_table('lecture_course',
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), server_default='lecture', nullable=False),
    sa.Column('prefix', sa.Text(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('credits', sa.Integer(), nullable=True),
    sa.Column('department', sa.Text(), nullable=True),
    sa.CheckConstraint("kind = 'lecture'", name=op.f('ck_lecture_course_kind')),
    sa.CheckConstraint("prefix = upper(trim(prefix)) AND prefix <> ''", name=op.f('ck_lecture_course_prefix')),
    sa.CheckConstraint("substr(code, 1, length(prefix) + 4) = prefix || ' ' || printf('%03d', number)", name=op.f('ck_lecture_course_code_matches')),
    sa.CheckConstraint('credits IS NULL OR credits >= 0', name=op.f('ck_lecture_course_credits')),
    sa.CheckConstraint('number BETWEEN 0 AND 999', name=op.f('ck_lecture_course_number')),
    sa.ForeignKeyConstraint(['code', 'kind'], ['course.code', 'course.kind'], name='fk_lecture_course_code_course', onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('code', name=op.f('pk_lecture_course'))
    )
    op.create_table('person',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('last', sa.Text(), nullable=False),
    sa.Column('first', sa.Text(), server_default='', nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('rank', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("kind IN ('full_time', 'part_time')", name=op.f('ck_person_kind')),
    sa.CheckConstraint("trim(display_name) <> ''", name=op.f('ck_person_display_name')),
    sa.CheckConstraint("trim(last) <> ''", name=op.f('ck_person_last')),
    sa.ForeignKeyConstraint(['rank'], ['rank.name'], name=op.f('fk_person_rank_rank'), onupdate='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_person')),
    sa.UniqueConstraint('display_name', name=op.f('uq_person_display_name')),
    sa.UniqueConstraint('key', name=op.f('uq_person_key'))
    )
    # Starting list of ranks (editable; the real list will come from the faculty file).
    rank = sa.table("rank", sa.column("name", sa.Text))
    op.bulk_insert(rank, [{"name": n} for n in RANKS])


def downgrade() -> None:
    op.drop_table('person')
    op.drop_table('lecture_course')
    op.drop_table('lab_course')
    op.drop_table('cross_list')
    op.drop_table('user')
    op.drop_table('term')
    op.drop_table('rank')
    op.drop_table('course')

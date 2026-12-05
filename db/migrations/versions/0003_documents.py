"""Stage 3: documents library.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('document',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=True),
    sa.Column('catalogue_year', sa.Text(), nullable=True),
    sa.Column('filename', sa.Text(), nullable=False),
    sa.Column('stored_path', sa.Text(), nullable=True),
    sa.Column('sha256', sa.Text(), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('uploaded_at', sa.Text(), nullable=False),
    sa.Column('uploaded_by', sa.Integer(), nullable=True),
    sa.Column('status', sa.Text(), server_default='stored', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.CheckConstraint("CASE WHEN kind = 'catalogue_plan' THEN catalogue_year IS NOT NULL AND term_id IS NULL WHEN kind IN ('dept_schedule', 'planning_workbook', 'draft_timetable', 'registrar_export') THEN term_id IS NOT NULL AND catalogue_year IS NULL ELSE catalogue_year IS NULL END", name=op.f('ck_document_belongs_to')),
    sa.CheckConstraint("catalogue_year IS NULL OR (catalogue_year GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND CAST(substr(catalogue_year, 6, 2) AS INTEGER) = (CAST(substr(catalogue_year, 1, 4) AS INTEGER) + 1) % 100)", name=op.f('ck_document_catalogue_year')),
    sa.CheckConstraint("kind IN ('dept_schedule', 'planning_workbook', 'catalogue_plan', 'draft_timetable', 'faculty_list', 'registrar_export')", name=op.f('ck_document_kind')),
    sa.CheckConstraint("status IN ('stored', 'read', 'failed', 'removed')", name=op.f('ck_document_status')),
    sa.CheckConstraint("stored_path IS NULL OR stored_path IN (id || '.csv', id || '.xlsx')", name=op.f('ck_document_stored_path')),
    sa.CheckConstraint('length(sha256) = 64', name=op.f('ck_document_sha256')),
    sa.CheckConstraint('size > 0 AND size <= 10485760', name=op.f('ck_document_size')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_document_term_id_term')),
    sa.ForeignKeyConstraint(['uploaded_by'], ['user.id'], name=op.f('fk_document_uploaded_by_user')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document')),
    sa.UniqueConstraint('sha256', name=op.f('uq_document_sha256')),
    sa.UniqueConstraint('stored_path', name=op.f('uq_document_stored_path'))
    )


def downgrade() -> None:
    op.drop_table('document')

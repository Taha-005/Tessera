"""Data foundation B1: the workspace (one entry per term) and the app settings (current term).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('workspace',
    sa.Column('term_id', sa.String(length=6), nullable=False),
    sa.Column('data', sa.JSON(), nullable=False),
    sa.Column('version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.Column('updated_by', sa.Integer(), nullable=True),
    sa.CheckConstraint('version >= 1', name=op.f('ck_workspace_version')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_workspace_term_id_term')),
    sa.ForeignKeyConstraint(['updated_by'], ['user.id'], name=op.f('fk_workspace_updated_by_user')),
    sa.PrimaryKeyConstraint('term_id', name=op.f('pk_workspace'))
    )
    op.create_table('app_setting',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('current_term_id', sa.String(length=6), nullable=True),
    sa.CheckConstraint('id = 1', name=op.f('ck_app_setting_one_row')),
    sa.ForeignKeyConstraint(['current_term_id'], ['term.id'], name=op.f('fk_app_setting_current_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_app_setting'))
    )
    op.execute("INSERT INTO app_setting (id, current_term_id) VALUES (1, NULL)")


def downgrade() -> None:
    op.drop_table('app_setting')
    op.drop_table('workspace')

"""Stage 9: logs (change_log, llm_call), both add-only through triggers.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

# Logs are add-only.
TRIGGERS = [
    """CREATE TRIGGER change_log_add_only_update BEFORE UPDATE ON change_log
       BEGIN SELECT RAISE(ABORT, 'change_log is add-only: rows cannot be changed or deleted'); END""",
    """CREATE TRIGGER change_log_add_only_delete BEFORE DELETE ON change_log
       BEGIN SELECT RAISE(ABORT, 'change_log is add-only: rows cannot be changed or deleted'); END""",
    """CREATE TRIGGER llm_call_add_only_update BEFORE UPDATE ON llm_call
       BEGIN SELECT RAISE(ABORT, 'llm_call is add-only: rows cannot be changed or deleted'); END""",
    """CREATE TRIGGER llm_call_add_only_delete BEFORE DELETE ON llm_call
       BEGIN SELECT RAISE(ABORT, 'llm_call is add-only: rows cannot be changed or deleted'); END""",
]


def upgrade() -> None:
    op.create_table('llm_call',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('at', sa.Text(), nullable=False),
    sa.Column('term_id', sa.String(length=6), nullable=True),
    sa.Column('step', sa.Text(), server_default='', nullable=False),
    sa.Column('model', sa.Text(), nullable=True),
    sa.Column('seconds', sa.Float(), nullable=True),
    sa.Column('prompt_tokens', sa.Integer(), nullable=True),
    sa.Column('completion_tokens', sa.Integer(), nullable=True),
    sa.Column('cost_usd', sa.Float(), nullable=True),
    sa.Column('ok', sa.Boolean(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('retries', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('sent_text', sa.Text(), nullable=True),
    sa.CheckConstraint('(prompt_tokens IS NULL OR prompt_tokens >= 0) AND (completion_tokens IS NULL OR completion_tokens >= 0)', name=op.f('ck_llm_call_tokens')),
    sa.CheckConstraint('cost_usd IS NULL OR cost_usd >= 0', name=op.f('ck_llm_call_cost')),
    sa.CheckConstraint('ok = 1 OR error IS NOT NULL', name=op.f('ck_llm_call_error')),
    sa.CheckConstraint('retries >= 0', name=op.f('ck_llm_call_retries')),
    sa.CheckConstraint('seconds IS NULL OR seconds >= 0', name=op.f('ck_llm_call_seconds')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_llm_call_term_id_term')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_call'))
    )
    op.create_table('change_log',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('at', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('term_id', sa.String(length=6), nullable=True),
    sa.Column('what', sa.Text(), nullable=False),
    sa.Column('record_id', sa.Text(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('before', sa.JSON(), nullable=True),
    sa.Column('after', sa.JSON(), nullable=True),
    sa.Column('by', sa.Text(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("action IN ('create', 'update', 'delete', 'approve', 'import')", name=op.f('ck_change_log_action')),
    sa.CheckConstraint("by IN ('person', 'agent', 'import')", name=op.f('ck_change_log_by')),
    sa.CheckConstraint("trim(what) <> ''", name=op.f('ck_change_log_what')),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_change_log_document_id_document')),
    sa.ForeignKeyConstraint(['term_id'], ['term.id'], name=op.f('fk_change_log_term_id_term')),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_change_log_user_id_user')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_change_log'))
    )
    for sql in TRIGGERS:
        op.execute(sql)


def downgrade() -> None:
    for t in ("change_log", "llm_call"):
        for o in ("update", "delete"):
            op.execute(f"DROP TRIGGER IF EXISTS {t}_add_only_{o}")
    op.drop_table('change_log')
    op.drop_table('llm_call')

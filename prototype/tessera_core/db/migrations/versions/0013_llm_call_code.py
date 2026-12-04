"""Data foundation B6: llm_call_code (which professor code an LLM call held, and the person it stood for).
Add-only through triggers, like llm_call.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

TRIGGERS = [
    """CREATE TRIGGER llm_call_code_add_only_update BEFORE UPDATE ON llm_call_code
       BEGIN SELECT RAISE(ABORT, 'llm_call_code is add-only: rows cannot be changed or deleted'); END""",
    """CREATE TRIGGER llm_call_code_add_only_delete BEFORE DELETE ON llm_call_code
       BEGIN SELECT RAISE(ABORT, 'llm_call_code is add-only: rows cannot be changed or deleted'); END""",
]

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('llm_call_code',
    sa.Column('call_id', sa.Integer(), nullable=False),
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("code GLOB 'P[0-9]*'", name=op.f('ck_llm_call_code_code')),
    sa.ForeignKeyConstraint(['call_id'], ['llm_call.id'], name=op.f('fk_llm_call_code_call_id_llm_call')),
    sa.ForeignKeyConstraint(['person_id'], ['person.id'], name=op.f('fk_llm_call_code_person_id_person')),
    sa.PrimaryKeyConstraint('call_id', 'code', name=op.f('pk_llm_call_code'))
    )
    with op.batch_alter_table('llm_call_code', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_llm_call_code_person_id'), ['person_id'], unique=False)
    for t in TRIGGERS:
        op.execute(t)


def downgrade() -> None:
    for o in ("update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS llm_call_code_add_only_{o}")
    with op.batch_alter_table('llm_call_code', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_llm_call_code_person_id'))

    op.drop_table('llm_call_code')

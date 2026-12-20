"""Add durable outbox for approved Meko memory writes.

Revision ID: a31df47e9c20
Revises: f9c8b2a7d601
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a31df47e9c20"
down_revision: Union[str, None] = "f9c8b2a7d601"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meko_memory_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("memory_id", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("memory_text", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("operation", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("meko_memory_id", sa.String(length=255), nullable=True),
        sa.Column("shared", sa.Boolean(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["ticket_id"], ["tickets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["memory_id"], ["collective_memories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("idempotency_key", name="uq_meko_memory_outbox_idempotency_key"),
    )
    op.create_index("ix_meko_memory_outbox_id", "meko_memory_outbox", ["id"])
    op.create_index("ix_meko_memory_outbox_ticket_id", "meko_memory_outbox", ["ticket_id"])
    op.create_index("ix_meko_memory_outbox_status", "meko_memory_outbox", ["status"])


def downgrade() -> None:
    op.drop_index("ix_meko_memory_outbox_status", table_name="meko_memory_outbox")
    op.drop_index("ix_meko_memory_outbox_ticket_id", table_name="meko_memory_outbox")
    op.drop_index("ix_meko_memory_outbox_id", table_name="meko_memory_outbox")
    op.drop_table("meko_memory_outbox")

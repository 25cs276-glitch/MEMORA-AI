"""Add the cyclic foreign keys omitted from create_table DDL.

Revision ID: f9c8b2a7d601
Revises: 6c58a36e8f0f
"""

from typing import Sequence, Union

from alembic import op


revision: str = "f9c8b2a7d601"
down_revision: Union[str, None] = "6c58a36e8f0f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_memories_source_ticket",
        "collective_memories",
        "tickets",
        ["source_ticket_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_tickets_matched_memory",
        "tickets",
        "collective_memories",
        ["matched_memory_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_tickets_matched_memory",
        "tickets",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_memories_source_ticket",
        "collective_memories",
        type_="foreignkey",
    )

"""add conversation titles

Revision ID: c6a83208d9f1
Revises: 91b6f6e4c8a2
Create Date: 2026-08-04 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6a83208d9f1"
down_revision: str | Sequence[str] | None = "91b6f6e4c8a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the durable title displayed in the conversation sidebar."""

    op.add_column(
        "conversation_sessions",
        sa.Column("title", sa.String(length=120), server_default="新会话", nullable=False),
    )


def downgrade() -> None:
    """Remove conversation titles."""

    op.drop_column("conversation_sessions", "title")

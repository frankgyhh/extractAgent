"""add task retry state

Revision ID: 91b6f6e4c8a2
Revises: 4db3f51a2e9c
Create Date: 2026-08-04 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "91b6f6e4c8a2"
down_revision: str | Sequence[str] | None = "4db3f51a2e9c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist retry attempts and the last user-confirmed extraction plan."""

    op.add_column(
        "extraction_tasks",
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "conversation_sessions",
        sa.Column("confirmed_plan_json", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    """Remove task retry metadata."""

    op.drop_column("conversation_sessions", "confirmed_plan_json")
    op.drop_column("extraction_tasks", "attempt_count")

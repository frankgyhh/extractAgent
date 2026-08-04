"""add conversation memory

Revision ID: 4db3f51a2e9c
Revises: ca72b5e44b4d
Create Date: 2026-08-04 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4db3f51a2e9c"
down_revision: str | Sequence[str] | None = "ca72b5e44b4d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist conversation sessions and their complete message history."""

    op.create_table(
        "conversation_sessions",
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("stage", sa.String(length=40), nullable=False),
        sa.Column("active_paper_id", sa.String(length=128), nullable=True),
        sa.Column("active_task_id", sa.String(length=128), nullable=True),
        sa.Column("draft_json", sa.JSON(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["active_paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["active_task_id"], ["extraction_tasks.task_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.create_index(
        "ix_conversation_sessions_stage", "conversation_sessions", ["stage"], unique=False
    )
    op.create_table(
        "conversation_messages",
        sa.Column("message_id", sa.String(length=191), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=40), nullable=True),
        sa.Column("skill", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"], ["conversation_sessions.session_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("message_id"),
    )
    op.create_index(
        "ix_conversation_messages_session_created",
        "conversation_messages",
        ["session_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Remove durable conversation memory."""

    op.drop_index(
        "ix_conversation_messages_session_created", table_name="conversation_messages"
    )
    op.drop_table("conversation_messages")
    op.drop_index("ix_conversation_sessions_stage", table_name="conversation_sessions")
    op.drop_table("conversation_sessions")

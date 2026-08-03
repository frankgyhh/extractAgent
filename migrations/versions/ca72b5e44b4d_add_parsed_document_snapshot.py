"""add parsed document snapshot

Revision ID: ca72b5e44b4d
Revises: f0f327d330f1
Create Date: 2026-08-03 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ca72b5e44b4d"
down_revision: str | Sequence[str] | None = "f0f327d330f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow pre-parse uploads and persist the normalized parser snapshot."""

    with op.batch_alter_table("papers") as batch_op:
        batch_op.alter_column(
            "index_version",
            existing_type=sa.String(length=80),
            nullable=True,
        )
        batch_op.add_column(sa.Column("parsed_document_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Remove normalized parser snapshots and require every paper to be indexed."""

    with op.batch_alter_table("papers") as batch_op:
        batch_op.drop_column("parsed_document_json")
        batch_op.alter_column(
            "index_version",
            existing_type=sa.String(length=80),
            nullable=False,
        )

"""add version concurrency token to memories

Revision ID: 20261210_memory_version
Revises: 20261209_agent_sessions
Create Date: 2026-12-10

Adds the `version` column to the `memories` table: the optimistic
concurrency token returned on reads and accepted back on the memory
update path. It starts at 1 for every existing row (via the server
default) and increments on every successful mutation of the record.

The column type is a plain INTEGER on both supported databases, so no
dialect branch is needed, following 20260704_add_memory_usage_tracking.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261210_memory_version"
down_revision: str | Sequence[str] | None = "20261209_agent_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the version concurrency token column to memories."""
    op.add_column(
        "memories",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    """Remove the version concurrency token column from memories."""
    op.drop_column("memories", "version")

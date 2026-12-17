"""add version concurrency token to documents

Revision ID: 20261211_document_version
Revises: 20261210_memory_version
Create Date: 2026-12-11

Adds the `version` column to the `documents` table: the optimistic
concurrency token returned on reads and accepted back on the document
update path. It starts at 1 for every existing row (via the server
default) and increments on every successful mutation of the record.

The column type is a plain INTEGER on both supported databases, so no
dialect branch is needed, following 20261210_add_memory_version.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261211_document_version"
down_revision: str | Sequence[str] | None = "20261210_memory_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the version concurrency token column to documents."""
    op.add_column(
        "documents",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    """Remove the version concurrency token column from documents."""
    op.drop_column("documents", "version")

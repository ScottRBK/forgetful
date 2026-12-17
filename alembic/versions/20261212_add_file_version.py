"""add version concurrency token to files

Revision ID: 20261212_file_version
Revises: 20261211_document_version
Create Date: 2026-12-12

Adds the `version` column to the `files` table: the optimistic
concurrency token returned on reads and accepted back on the file
update path. It starts at 1 for every existing row (via the server
default) and increments on every successful mutation of the record.

The column type is a plain INTEGER on both supported databases, so no
dialect branch is needed, following 20261211_add_document_version.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261212_file_version"
down_revision: str | Sequence[str] | None = "20261211_document_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the version concurrency token column to files."""
    op.add_column(
        "files",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    """Remove the version concurrency token column from files."""
    op.drop_column("files", "version")

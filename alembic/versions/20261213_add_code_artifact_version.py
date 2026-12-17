"""add version concurrency token to code artifacts

Revision ID: 20261213_code_artifact_version
Revises: 20261212_file_version
Create Date: 2026-12-13

Adds the `version` column to the `code_artifacts` table: the optimistic
concurrency token returned on reads and accepted back on the code
artifact update path. It starts at 1 for every existing row (via the
server default) and increments on every successful mutation.

The column type is a plain INTEGER on both supported databases, so no
dialect branch is needed, following 20261212_add_file_version.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261213_code_artifact_version"
down_revision: str | Sequence[str] | None = "20261212_file_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the version concurrency token column to code artifacts."""
    op.add_column(
        "code_artifacts",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    """Remove the version concurrency token column from code artifacts."""
    op.drop_column("code_artifacts", "version")

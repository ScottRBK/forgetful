"""add version concurrency token to plans

Revision ID: 20261214_plan_version
Revises: 20261213_code_artifact_version
Create Date: 2026-12-14

Adds the `version` column to the `plans` table: the optimistic
concurrency token returned on reads and accepted back on the plan
update path. It starts at 1 for every existing row (via the server
default) and increments on every successful mutation of the record,
including automatic completion.

The column type is a plain INTEGER on both supported databases, so no
dialect branch is needed, following 20261213_add_code_artifact_version.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261214_plan_version"
down_revision: str | Sequence[str] | None = "20261213_code_artifact_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the version concurrency token column to plans."""
    op.add_column(
        "plans",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    """Remove the version concurrency token column from plans."""
    op.drop_column("plans", "version")

"""Persist ACP sessions, record retry keys, and project membership."""

import sqlalchemy as sa

from alembic import op

revision = "20261209_agent_sessions"
down_revision = "20261111_skill_bundle_merge"
branch_labels = None
depends_on = None


def upgrade():
    owner_type = sa.Uuid() if op.get_context().dialect.name == "postgresql" else sa.String(36)
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", owner_type, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("namespace", sa.Text(), nullable=False),
        sa.Column("native_id", sa.Text(), nullable=False),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("protocol_version", sa.Integer(), nullable=False),
        sa.Column("cwd", sa.Text(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("title", sa.Text()),
        sa.Column("source_updated_at", sa.Text()),
        sa.Column("prompt_preview", sa.Text()),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.UniqueConstraint("user_id", "namespace", "native_id", name="uq_agent_session_identity"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_agent_session_recency", "agent_sessions", ["user_id", "updated_at", "id"])
    op.create_table(
        "agent_session_records",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column(
            "session_id", sa.Integer(), sa.ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("stream_id", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("preview", sa.Text(), nullable=False),
        sa.Column("body_size", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.String(32), nullable=False),
        sa.UniqueConstraint("session_id", "stream_id", "record_id", name="uq_session_record_identity"),
    )
    op.create_index("ix_session_record_order", "agent_session_records", ["session_id", "id"])
    op.create_table(
        "agent_session_projects",
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("agent_sessions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True,
        ),
    )
    op.create_index("ix_session_project_lookup", "agent_session_projects", ["project_id", "session_id"])


def downgrade():
    for table in ("agent_session_projects", "agent_session_records", "agent_sessions"):
        op.drop_table(table)

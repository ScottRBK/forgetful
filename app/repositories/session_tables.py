"""Relational session tables shared by the SQLite and PostgreSQL mappings."""

from sqlalchemy import (
    BigInteger,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)


def session_tables(metadata):
    sessions = Table(
        "agent_sessions",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        Column("namespace", Text, nullable=False),
        Column("native_id", Text, nullable=False),
        Column("info", Text, nullable=False),
        Column("source", Text, nullable=False),
        Column("protocol_version", Integer, nullable=False),
        Column("cwd", Text, nullable=False),
        Column("agent", Text, nullable=False),
        Column("title", Text),
        Column("source_updated_at", Text),
        Column("prompt_preview", Text),
        Column("created_at", String(32), nullable=False),
        Column("updated_at", String(32), nullable=False),
        UniqueConstraint("user_id", "namespace", "native_id", name="uq_agent_session_identity"),
        Index("ix_agent_session_recency", "user_id", "updated_at", "id"),
        sqlite_autoincrement=True,
    )
    records = Table(
        "agent_session_records",
        metadata,
        Column("id", BigInteger().with_variant(Integer(), "sqlite"), primary_key=True),
        Column("session_id", ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False),
        Column("stream_id", Text, nullable=False),
        Column("record_id", Text, nullable=False),
        Column("body", Text, nullable=False),
        Column("preview", Text, nullable=False),
        Column("body_size", Integer, nullable=False),
        Column("recorded_at", String(32), nullable=False),
        UniqueConstraint("session_id", "stream_id", "record_id", name="uq_session_record_identity"),
        Index("ix_session_record_order", "session_id", "id"),
    )
    projects = Table(
        "agent_session_projects",
        metadata,
        Column("session_id", ForeignKey("agent_sessions.id", ondelete="CASCADE"), primary_key=True),
        Column("project_id", ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        Index("ix_session_project_lookup", "project_id", "session_id"),
    )
    return sessions, records, projects

"""SQLAlchemy ORM Models for Postgres database
"""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.config.settings import settings
from app.repositories.session_tables import session_tables


class Base(DeclarativeBase):
    """Base Class for all ORM models"""

memory_project_association = Table(
    "memory_project_association",
    Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("project_id", Integer, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between memories and code artifacts
memory_code_artifact_association = Table(
    "memory_code_artifact_association",
    Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("code_artifact_id", Integer, ForeignKey("code_artifacts.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between memories and documents
memory_document_association = Table(
    "memory_document_association",
    Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("document_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between memories and files
memory_file_association = Table(
    "memory_file_association",
    Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("file_id", Integer, ForeignKey("files.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between entities and files
entity_file_association = Table(
    "entity_file_association",
    Base.metadata,
    Column("entity_id", Integer, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True),
    Column("file_id", Integer, ForeignKey("files.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between memories and skills
memory_skill_association = Table(
    "memory_skill_association", Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("skill_id", Integer, ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between skills and files
skill_file_association = Table(
    "skill_file_association", Base.metadata,
    Column("skill_id", Integer, ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True),
    Column("file_id", Integer, ForeignKey("files.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between skills and code artifacts
skill_code_artifact_association = Table(
    "skill_code_artifact_association", Base.metadata,
    Column("skill_id", Integer, ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True),
    Column("code_artifact_id", Integer, ForeignKey("code_artifacts.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between skills and documents
skill_document_association = Table(
    "skill_document_association", Base.metadata,
    Column("skill_id", Integer, ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True),
    Column("document_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between memories and entities
memory_entity_association = Table(
    "memory_entity_association",
    Base.metadata,
    Column("memory_id", Integer, ForeignKey("memories.id", ondelete="CASCADE"), primary_key=True),
    Column("entity_id", Integer, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True),
)

# Association table for many-to-many relationship between entities and projects
entity_project_association = Table(
    "entity_project_association",
    Base.metadata,
    Column("entity_id", Integer, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True),
    Column("project_id", Integer, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
)

class UsersTable(Base):
    """User Table Model
    """
    __tablename__= "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    external_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))

    # Meta Data
    idp_metadata: Mapped[dict] = mapped_column(JSONB, nullable=True, default=dict)
    notes: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False)

    # Relationships
    memories:   Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    projects: Mapped[list["ProjectsTable"]] = relationship(
        "ProjectsTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    code_artifacts: Mapped[list["CodeArtifactsTable"]] = relationship(
        "CodeArtifactsTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    documents: Mapped[list["DocumentsTable"]] = relationship(
        "DocumentsTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    entities: Mapped[list["EntitiesTable"]] = relationship(
        "EntitiesTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    files: Mapped[list["FilesTable"]] = relationship(
        "FilesTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    plans: Mapped[list["PlansTable"]] = relationship(
        "PlansTable",
        back_populates="user",
        cascade="all, delete-orphan",
    )

class MemoryTable(Base):
    """Memory Table Model
    """

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    # Memory Content
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)

   # Meta Data
    importance: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[Vector] = mapped_column(Vector(settings.EMBEDDING_DIMENSIONS), nullable=False)

    # Provenance tracking (optional) - for tracing AI-generated content
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Lifecycle Management
    is_obsolete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    obsolete_reason: Mapped[str] = mapped_column(Text, nullable=True)
    superseded_by: Mapped[int] = mapped_column(Integer, ForeignKey("memories.id", ondelete="SET NULL"), nullable=True)
    obsoleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)

    # Optimistic-concurrency token: starts at 1, increments on every
    # successful mutation (update/obsolete/restore). Returned on reads and
    # accepted back on the update path; never written from caller-supplied
    # fields other than the compare-and-swap base in the repository.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Usage tracking (read-access telemetry). Mutated only by the internal
    # `record_memory_access` repository method so `updated_at` is not distorted.
    access_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="memories")
    projects: Mapped[list["ProjectsTable"]] = relationship(
        "ProjectsTable",
        secondary=memory_project_association,
        back_populates="memories",
    )
    code_artifacts: Mapped[list["CodeArtifactsTable"]] = relationship(
        "CodeArtifactsTable",
        secondary=memory_code_artifact_association,
        back_populates="memories",
    )
    documents: Mapped[list["DocumentsTable"]] = relationship(
        "DocumentsTable",
        secondary=memory_document_association,
        back_populates="memories",
    )
    files: Mapped[list["FilesTable"]] = relationship(
        "FilesTable",
        secondary=memory_file_association,
        back_populates="memories",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        secondary=memory_skill_association,
        back_populates="memories",
    )
    entities: Mapped[list["EntitiesTable"]] = relationship(
        "EntitiesTable",
        secondary=memory_entity_association,
        back_populates="memories",
    )

    linked_memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary="memory_links",
        primaryjoin="MemoryTable.id==MemoryLinkTable.source_id",
        secondaryjoin="MemoryTable.id==MemoryLinkTable.target_id",
        back_populates="linking_memories",
    )

    linking_memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary="memory_links",
        primaryjoin="MemoryTable.id==MemoryLinkTable.target_id",
        secondaryjoin="MemoryTable.id==MemoryLinkTable.source_id",
        back_populates="linked_memories",
        viewonly=True,
    )

    @property
    def linked_memory_ids(self) -> list[int]:
        """Compute linked memory IDs from bidirectional relationships.

        Combines IDs from both directions since links are bidirectional:
        - linked_memories: where this memory is the source
        - linking_memories: where this memory is the target

        Returns:
            List of linked memory IDs, or empty list if relationships not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        # Check if relationships are loaded to avoid lazy-loading in async context
        insp = inspect(self)
        result = []

        # Only access if already loaded (not NO_VALUE)
        if insp.attrs.linked_memories.loaded_value is not NO_VALUE:
            result.extend([m.id for m in self.linked_memories])

        if insp.attrs.linking_memories.loaded_value is not NO_VALUE:
            result.extend([m.id for m in self.linking_memories])

        return result

    @property
    def project_ids(self) -> list[int]:
        """Compute project IDs from projects relationship.

        Returns:
            List of project IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.projects.loaded_value is not NO_VALUE:
            return [p.id for p in self.projects]
        return []

    @property
    def code_artifact_ids(self) -> list[int]:
        """Compute code artifact IDs from code_artifacts relationship.

        Returns:
            List of code artifact IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.code_artifacts.loaded_value is not NO_VALUE:
            return [a.id for a in self.code_artifacts]
        return []

    @property
    def document_ids(self) -> list[int]:
        """Compute document IDs from documents relationship.

        Returns:
            List of document IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.documents.loaded_value is not NO_VALUE:
            return [d.id for d in self.documents]
        return []

    @property
    def file_ids(self) -> list[int]:
        """Compute file IDs from files relationship.

        Returns:
            List of file IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.files.loaded_value is not NO_VALUE:
            return [f.id for f in self.files]
        return []

    @property
    def skill_ids(self) -> list[int]:
        """Compute skill IDs from skills relationship.

        Returns:
            List of skill IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.skills.loaded_value is not NO_VALUE:
            return [s.id for s in self.skills]
        return []

    @property
    def entity_ids(self) -> list[int]:
        """Compute entity IDs from entities relationship.

        Returns:
            List of entity IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.entities.loaded_value is not NO_VALUE:
            return [e.id for e in self.entities]
        return []

    __table_args__ = (
        Index("ix_memories_user_id", "user_id"),
        Index("ix_memories_importance", "importance"),
        Index("ix_memories_tags", "tags", postgresql_using="gin"),
        Index("ix_memories_keywords", "keywords", postgresql_using="gin"),
        Index("ix_memories_embedding", "embedding", postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
        Index("ix_memories_is_obsolete", "is_obsolete"),
        Index("ix_memories_superseded_by", "superseded_by"),
        Index("ix_memories_confidence", "confidence"),
        Index("ix_memories_last_accessed_at", "last_accessed_at"),
    )

class MemoryLinkTable(Base):
    """Bidirectional links table for memories
    """
    __tablename__ = "memory_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source_id: Mapped[int] = mapped_column(Integer, ForeignKey("memories.id", ondelete="CASCADE"), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, ForeignKey("memories.id", ondelete="CASCADE"), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Ensure unique bidirectional links (prevent duplicates)
    __table_args__ = (
        Index("ix_memory_links_source_target", "source_id", "target_id", unique=True),
        Index("ix_memory_links_target_source", "target_id", "source_id"),
    )

class ProjectsTable(Base):
    """Project meta data for organising memories
    """

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    # Project information
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    project_type: Mapped[str] = mapped_column(String(50), nullable=True) # TODO: create a proper enum for this
    status: Mapped[str] = mapped_column(String(50), default="active", nullable=False) # TODO: create a proper enum for this
    repo_name: Mapped[str] = mapped_column(String(255), nullable=True)
    last_encoding_point: Mapped[str] = mapped_column(String(255), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=True)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="projects")
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_project_association,
        back_populates="projects",
    )
    code_artifacts: Mapped[list["CodeArtifactsTable"]] = relationship(
        "CodeArtifactsTable",
        back_populates="project",
    )
    documents: Mapped[list["DocumentsTable"]] = relationship(
        "DocumentsTable",
        back_populates="project",
    )
    entities: Mapped[list["EntitiesTable"]] = relationship(
        "EntitiesTable",
        secondary=entity_project_association,
        back_populates="projects",
    )
    files: Mapped[list["FilesTable"]] = relationship(
        "FilesTable",
        back_populates="project",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        back_populates="project",
    )
    plans: Mapped[list["PlansTable"]] = relationship(
        "PlansTable",
        back_populates="project",
    )

    # Computed properties for Pydantic conversion
    @hybrid_property
    def memory_count(self) -> int:
        """Return the count of memories linked to this project"""
        return len(self.memories)

    __table_args__ = (
        Index("ix_projects_user_id", "user_id"),
        Index("ix_projects_status", "status"),
    )

class CodeArtifactsTable(Base):
    """Table for maintaining artifacts

    Supports dual relationships:
    - Direct project link (project_id) for project-specific code
    - Memory references (many-to-many) for cross-project reuse
    """
    __tablename__ = "code_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)

    # Code Artifact information
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(100), nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Optimistic-concurrency token: starts at 1, increments on every
    # successful mutation. Returned on reads and accepted back on the
    # update path; never written from caller-supplied fields other than
    # the compare-and-swap base in the repository.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="code_artifacts")
    project: Mapped["ProjectsTable"] = relationship("ProjectsTable", back_populates="code_artifacts")
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_code_artifact_association,
        back_populates="code_artifacts",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        secondary=skill_code_artifact_association,
        back_populates="code_artifacts",
    )

    __table_args__ = (
        Index("ix_code_artifacts_user_id", "user_id"),
        Index("ix_code_artifacts_project_id", "project_id"),
        Index("ix_code_artifacts_language", "language"),
        Index("ix_code_artifacts_tags", "tags", postgresql_using="gin"),
    )

class DocumentsTable(Base):
    """Table for storing text documents and long-form content referenced by memories

    Supports dual relationships:
    - Direct project link (project_id) for project-specific documents
    - Memory references (many-to-many) for cross-project reuse
    """
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)

    # Document information
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    document_type: Mapped[str] = mapped_column(String(100), default="text", nullable=True)
    filename: Mapped[str] = mapped_column(String(500), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
     # Optimistic-concurrency token: starts at 1, increments on every
    # successful mutation. Returned on reads and accepted back on the
    # update path; never written from caller-supplied fields other than
    # the compare-and-swap base in the repository.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="documents")
    project: Mapped["ProjectsTable"] = relationship("ProjectsTable", back_populates="documents")
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_document_association,
        back_populates="documents",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        secondary=skill_document_association,
        back_populates="documents",
    )

    __table_args__ = (
       Index("ix_documents_user_id", "user_id"),
       Index("ix_documents_project_id", "project_id"),
       Index("ix_documents_document_type", "document_type"),
       Index("ix_documents_tags", "tags", postgresql_using="gin"),
    )


class FilesTable(Base):
    """Table for storing binary files (images, PDFs, fonts, etc.)

    Supports dual relationships:
    - Direct project link (project_id) for project-specific files
    - Memory references (many-to-many via memory_file_association) for cross-project reuse
    - Entity references (many-to-many via entity_file_association)
    """
    __tablename__ = "files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)

    # File information
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Optimistic-concurrency token: starts at 1, increments on every
    # successful mutation. Returned on reads and accepted back on the
    # update path; never written from caller-supplied fields other than
    # the compare-and-swap base in the repository.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="files")
    project: Mapped["ProjectsTable"] = relationship("ProjectsTable", back_populates="files")
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_file_association,
        back_populates="files",
    )
    entities: Mapped[list["EntitiesTable"]] = relationship(
        "EntitiesTable",
        secondary=entity_file_association,
        back_populates="files",
    )
    skills: Mapped[list["SkillsTable"]] = relationship(
        "SkillsTable",
        secondary=skill_file_association,
        back_populates="files",
    )

    __table_args__ = (
        Index("ix_files_user_id", "user_id"),
        Index("ix_files_project_id", "project_id"),
        Index("ix_files_mime_type", "mime_type"),
        Index("ix_files_tags", "tags", postgresql_using="gin"),
    )


class SkillsTable(Base):
    """Table for storing reusable skills/capabilities that can be linked to memories,
    files, code artifacts, and documents.

    Supports dual relationships:
    - Direct project link (project_id) for project-specific skills
    - Memory references (many-to-many via memory_skill_association) for cross-project reuse
    - File references (many-to-many via skill_file_association)
    - Code artifact references (many-to-many via skill_code_artifact_association)
    - Document references (many-to-many via skill_document_association)
    """
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)

    # Skill information
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(1024), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    license: Mapped[str] = mapped_column(String(100), nullable=True)
    compatibility: Mapped[str] = mapped_column(String(500), nullable=True)
    allowed_tools: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True, default=list)
    skill_metadata: Mapped[dict] = mapped_column(JSONB, nullable=True)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    importance: Mapped[int] = mapped_column(Integer, default=7, nullable=False)

    # Embedding
    embedding: Mapped[Vector] = mapped_column(Vector(settings.EMBEDDING_DIMENSIONS), nullable=False)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="skills")
    project: Mapped["ProjectsTable"] = relationship("ProjectsTable", back_populates="skills")
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_skill_association,
        back_populates="skills",
    )
    files: Mapped[list["FilesTable"]] = relationship(
        "FilesTable",
        secondary=skill_file_association,
        back_populates="skills",
    )
    code_artifacts: Mapped[list["CodeArtifactsTable"]] = relationship(
        "CodeArtifactsTable",
        secondary=skill_code_artifact_association,
        back_populates="skills",
    )
    documents: Mapped[list["DocumentsTable"]] = relationship(
        "DocumentsTable",
        secondary=skill_document_association,
        back_populates="skills",
    )

    __table_args__ = (
        Index("ix_skills_user_id", "user_id"),
        Index("ix_skills_project_id", "project_id"),
        Index("ix_skills_name", "name"),
        Index("ix_skills_tags", "tags", postgresql_using="gin"),
        Index("ix_skills_importance", "importance"),
        Index("ix_skills_embedding", "embedding", postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
    )


class EntitiesTable(Base):
    """Table for storing entities (organizations, individuals, teams, devices, etc.)
    that can be referenced by memories and related to each other through relationships

    Supports many-to-many relationships:
    - Projects (entity_project_association) for project-specific entities
    - Memory references (memory_entity_association) for cross-project reuse
    """
    __tablename__ = "entities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    # Entity information
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)  # Organization, Individual, Team, Device, System, Other
    custom_type: Mapped[str] = mapped_column(String(100), nullable=True)  # Used when entity_type is "Other"
    notes: Mapped[str] = mapped_column(Text, nullable=True)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    aka: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)  # Alternative names/aliases

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="entities")
    projects: Mapped[list["ProjectsTable"]] = relationship(
        "ProjectsTable",
        secondary=entity_project_association,
        back_populates="entities",
    )
    memories: Mapped[list["MemoryTable"]] = relationship(
        "MemoryTable",
        secondary=memory_entity_association,
        back_populates="entities",
    )
    files: Mapped[list["FilesTable"]] = relationship(
        "FilesTable",
        secondary=entity_file_association,
        back_populates="entities",
    )

    # Entity relationships (as source)
    outgoing_relationships: Mapped[list["EntityRelationshipsTable"]] = relationship(
        "EntityRelationshipsTable",
        foreign_keys="EntityRelationshipsTable.source_entity_id",
        back_populates="source_entity",
        cascade="all, delete-orphan",
    )

    # Entity relationships (as target)
    incoming_relationships: Mapped[list["EntityRelationshipsTable"]] = relationship(
        "EntityRelationshipsTable",
        foreign_keys="EntityRelationshipsTable.target_entity_id",
        back_populates="target_entity",
        cascade="all, delete-orphan",
    )

    @property
    def project_ids(self) -> list[int]:
        """Compute project IDs from projects relationship.

        Returns:
            List of project IDs, or empty list if relationship not loaded
        """
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.projects.loaded_value is not NO_VALUE:
            return [p.id for p in self.projects]
        return []

    __table_args__ = (
        Index("ix_entities_user_id", "user_id"),
        Index("ix_entities_entity_type", "entity_type"),
        Index("ix_entities_tags", "tags", postgresql_using="gin"),
        Index("ix_entities_aka", "aka", postgresql_using="gin"),
        Index("ix_entities_name", "name"),
    )


class EntityRelationshipsTable(Base):
    """Table for storing relationships between entities (knowledge graph edges)

    Supports weighted, typed relationships with confidence scores and metadata
    for building a rich knowledge graph of entity connections.
    """
    __tablename__ = "entity_relationships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    # Relationship endpoints
    source_entity_id: Mapped[int] = mapped_column(Integer, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    target_entity_id: Mapped[int] = mapped_column(Integer, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)

    # Relationship information
    relationship_type: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "works_at", "owns", "manages"
    strength: Mapped[float] = mapped_column(nullable=True)  # 0.0-1.0 relationship strength
    confidence: Mapped[float] = mapped_column(nullable=True)  # 0.0-1.0 confidence score
    relationship_metadata: Mapped[dict] = mapped_column(JSONB, nullable=True, default=dict)  # Flexible metadata (source, verification date, etc.)

    # Provenance tracking (optional) — confidence skipped (entity relationships have their own)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    source_entity: Mapped["EntitiesTable"] = relationship(
        "EntitiesTable",
        foreign_keys=[source_entity_id],
        back_populates="outgoing_relationships",
    )
    target_entity: Mapped["EntitiesTable"] = relationship(
        "EntitiesTable",
        foreign_keys=[target_entity_id],
        back_populates="incoming_relationships",
    )

    __table_args__ = (
        Index("ix_entity_relationships_user_id", "user_id"),
        Index("ix_entity_relationships_source_entity_id", "source_entity_id"),
        Index("ix_entity_relationships_target_entity_id", "target_entity_id"),
        Index("ix_entity_relationships_relationship_type", "relationship_type"),
        # Unique constraint to prevent duplicate relationships
        Index("ix_entity_relationships_unique", "source_entity_id", "target_entity_id", "relationship_type", unique=True),
    )


class PlansTable(Base):
    """Table for structured work plans within projects.
    Hierarchy: Project ← Plan ← Task ← Criterion
    """
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=True)
    context: Mapped[str] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    external_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Optimistic-concurrency token: starts at 1, increments on every
    # successful mutation. Returned on reads and accepted back on the
    # update path; never written from caller-supplied fields other than
    # the compare-and-swap base in the repository.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Relationships
    user: Mapped["UsersTable"] = relationship("UsersTable", back_populates="plans")
    project: Mapped["ProjectsTable"] = relationship("ProjectsTable", back_populates="plans")
    tasks: Mapped[list["TasksTable"]] = relationship(
        "TasksTable",
        back_populates="plan",
        cascade="all, delete-orphan",
    )

    @hybrid_property
    def task_count(self) -> int:
        return len(self.tasks)

    __table_args__ = (
        Index("ix_plans_user_id", "user_id"),
        Index("ix_plans_project_id", "project_id"),
        Index("ix_plans_status", "status"),
        Index("ix_plans_user_external_ref", "user_id", "external_ref", unique=True),
    )


class TasksTable(Base):
    """Table for work units within plans with state machine enforcement.
    """
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("plans.id", ondelete="CASCADE"), nullable=False)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String(20), default="todo", nullable=False)
    priority: Mapped[str] = mapped_column(String(5), default="P2", nullable=False)
    assigned_agent: Mapped[str] = mapped_column(String(200), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Provenance tracking (optional)
    source_repo: Mapped[str] = mapped_column(Text, nullable=True)
    source_files: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=True)
    encoding_agent: Mapped[str] = mapped_column(Text, nullable=True)
    encoding_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str] = mapped_column(Text, nullable=True)
    agent_version: Mapped[str] = mapped_column(Text, nullable=True)
    agent_model: Mapped[str] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    plan: Mapped["PlansTable"] = relationship("PlansTable", back_populates="tasks")
    criteria: Mapped[list["CriteriaTable"]] = relationship(
        "CriteriaTable",
        back_populates="task",
        cascade="all, delete-orphan",
    )

    @property
    def dependency_ids(self) -> list[int]:
        from sqlalchemy import inspect
        from sqlalchemy.orm.attributes import NO_VALUE

        insp = inspect(self)
        if insp.attrs.depends_on.loaded_value is not NO_VALUE:
            return [d.depends_on_task_id for d in self.depends_on]
        return []

    depends_on: Mapped[list["TaskDependenciesTable"]] = relationship(
        "TaskDependenciesTable",
        foreign_keys="TaskDependenciesTable.task_id",
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskDependenciesTable.depends_on_task_id",
    )

    __table_args__ = (
        Index("ix_tasks_user_id", "user_id"),
        Index("ix_tasks_plan_id", "plan_id"),
        Index("ix_tasks_state", "state"),
        Index("ix_tasks_priority", "priority"),
        Index("ix_tasks_assigned_agent", "assigned_agent"),
    )


class CriteriaTable(Base):
    """Table for acceptance criteria (boolean conditions on tasks).
    """
    __tablename__ = "criteria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)

    description: Mapped[str] = mapped_column(Text, nullable=False)
    met: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    met_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    task: Mapped["TasksTable"] = relationship("TasksTable", back_populates="criteria")

    __table_args__ = (
        Index("ix_criteria_task_id", "task_id"),
        Index("ix_criteria_met", "met"),
    )


class TaskDependenciesTable(Base):
    """Table for task dependency edges (task_id depends on depends_on_task_id).
    """
    __tablename__ = "task_dependencies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    depends_on_task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Relationships
    task: Mapped["TasksTable"] = relationship(
        "TasksTable",
        foreign_keys=[task_id],
        back_populates="depends_on",
    )

    __table_args__ = (
        Index("ix_task_deps_unique", "task_id", "depends_on_task_id", unique=True),
    )


class ActivityLogTable(Base):
    """Table for storing activity events (Issue #7: Event-driven Architecture).

    Tracks all entity lifecycle events (created, updated, deleted) and optionally
    read/query operations when ACTIVITY_TRACK_READS is enabled.

    Events include:
    - Full entity snapshots at event time
    - Change diffs for updates (old vs new values)
    - Actor tracking (user, system, llm-maintenance)
    """

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )

    # Event identification
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)  # memory, project, etc.
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 0 for links
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # created, updated, deleted, read, queried

    # Event payload (JSONB for better indexing in Postgres)
    changes: Mapped[dict] = mapped_column(JSONB, nullable=True)  # {field: {old: x, new: y}} for updates
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)  # Full entity state at event time

    # Actor tracking
    actor: Mapped[str] = mapped_column(String(50), nullable=False, default="user")
    actor_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # Additional context (named event_metadata to avoid SQLAlchemy reserved 'metadata')
    event_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=True)

    # Timestamp
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_activity_log_user_id", "user_id"),
        Index("ix_activity_log_entity_type", "entity_type"),
        Index("ix_activity_log_action", "action"),
        Index("ix_activity_log_entity_id", "entity_id"),
        Index("ix_activity_log_created_at", "created_at"),
        Index("ix_activity_log_actor", "actor"),
        # Composite indexes for common query patterns
        Index("ix_activity_log_user_entity", "user_id", "entity_type", "entity_id"),
        Index("ix_activity_log_user_created", "user_id", "created_at"),
    )



# Package membership is separate from ordinary graph links. Deleted members remain
# as tombstones so export reports an incomplete package rather than omitting files.
skill_bundle_resources = Table(
    "skill_bundle_resources", Base.metadata,
    Column("id", Integer, primary_key=True),
    Column("skill_id", Integer, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False),
    Column("path", String(500), nullable=False),
    Column("kind", String(20), nullable=False),
    Column("document_id", Integer, ForeignKey("documents.id", ondelete="SET NULL")),
    Column("code_artifact_id", Integer, ForeignKey("code_artifacts.id", ondelete="SET NULL")),
    Column("file_id", Integer, ForeignKey("files.id", ondelete="SET NULL")),
    UniqueConstraint("skill_id", "path", name="uq_skill_bundle_path"),
    CheckConstraint(
        "(kind = 'document' AND code_artifact_id IS NULL AND file_id IS NULL) OR (kind = 'code_artifact' AND document_id IS NULL AND file_id IS NULL) OR (kind = 'file' AND document_id IS NULL AND code_artifact_id IS NULL)",
        name="ck_skill_bundle_resource_kind",
    ),
)

agent_sessions, agent_session_records, agent_session_projects = session_tables(Base.metadata)

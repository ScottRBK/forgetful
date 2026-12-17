"""Pydantic models for Document entities

Documents store long-form text content, documentation, reports, and analysis
that can be referenced by memories for knowledge management.
"""
from datetime import UTC, datetime

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.config.settings import settings


class DocumentCreate(BaseModel):
    """Request model for creating a document

    Documents store long-form content like documentation, reports, meeting notes,
    analysis, and prose that can be linked to memories and projects for context.

    Examples:
        Architecture doc: title="Microservices Architecture Overview", document_type="markdown"
        Meeting notes: title="Q1 Planning Meeting Notes", document_type="text"
        Analysis: title="Performance Analysis Report", document_type="report"
    """
    title: str = Field(
        ...,
        min_length=1,
        max_length=settings.DOCUMENT_TITLE_MAX_LENGTH,
        description="Document title - searchable identifier (e.g., 'API Architecture Overview', 'Sprint Retrospective Notes')",
    )
    description: str = Field(
        ...,
        min_length=1,
        max_length=settings.DOCUMENT_DESCRIPTION_MAX_LENGTH,
        description="Document's purpose and summary. What does this document contain?",
    )
    content: str = Field(
        ...,
        min_length=1,
        max_length=settings.DOCUMENT_CONTENT_MAX_LENGTH,
        description="Complete document text content (markdown, plain text, etc.)",
    )
    document_type: str | None = Field(
        default="text",
        max_length=100,
        description="Document format type (e.g., 'markdown', 'text', 'report', 'notes', 'analysis')",
    )
    filename: str | None = Field(
        default=None,
        max_length=500,
        description="Original filename if imported (metadata only)",
    )
    size_bytes: int | None = Field(
        default=None,
        ge=0,
        description="Document size in bytes (metadata only, auto-calculated if not provided)",
    )
    tags: list[str] = Field(
        default_factory=list,
        max_length=settings.DOCUMENT_TAGS_MAX_COUNT,
        description="Tags for categorization and discovery (e.g., ['architecture', 'design', 'api'])",
    )
    project_id: int | None = Field(
        default=None,
        description="Optional project ID for immediate association with a project",
    )

    # Provenance tracking fields (optional)
    source_repo: str | None = Field(default=None, max_length=200, description="Repository/project source (e.g., 'owner/repo')")
    source_files: list[str] | None = Field(default=None, description="Files that informed this (JSON list of paths)")
    source_url: str | None = Field(default=None, max_length=2048, description="URL to original source material")
    confidence: float | None = Field(default=None, ge=0.0, le=1.0, description="Encoding confidence score (0.0-1.0)")
    encoding_agent: str | None = Field(default=None, max_length=100, description="Software running the agent")
    encoding_version: str | None = Field(default=None, max_length=50, description="Version of encoding software")
    agent_id: str | None = Field(default=None, max_length=100, description="Agent identity")
    agent_version: str | None = Field(default=None, max_length=50, description="Agent version")
    agent_model: str | None = Field(default=None, max_length=100, description="LLM model used")

    @field_validator("source_files")
    @classmethod
    def validate_source_files(cls, v):
        if v is None:
            return None
        return [item.strip() for item in v if item.strip()]

    @field_validator("title", "description", "content", "document_type", "filename")
    @classmethod
    def strip_whitespace(cls, v, info):
        """Strip whitespace from string fields"""
        if v is None:
            return v

        stripped = v.strip()

        # Ensure required fields are not empty after stripping
        if info.field_name in ["title", "description", "content"] and not stripped:
            raise ValueError(f"{info.field_name} cannot be empty or whitespace only")

        return stripped or None

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v):
        """Validate and clean tags"""
        if not v:
            return []

        # Strip whitespace and remove empty strings
        cleaned = [tag.strip() for tag in v if tag and tag.strip()]

        if len(cleaned) > settings.DOCUMENT_TAGS_MAX_COUNT:
            raise ValueError(f"Maximum {settings.DOCUMENT_TAGS_MAX_COUNT} tags allowed")

        return cleaned

    @field_validator("size_bytes", mode="before")
    @classmethod
    def calculate_size_bytes(cls, v, info):
        """Auto-calculate size_bytes from content if not provided"""
        if v is not None:
            return v

        # Access content from values if available
        content = info.data.get("content", "")
        if content:
            return len(content.encode("utf-8"))

        return None


class DocumentUpdate(BaseModel):
    """Request model for updating a document

    Follows PATCH semantics: only provided fields are updated.
    None/omitted values mean "don't change this field".

    Examples:
        Update content: DocumentUpdate(content="revised content...")
        Add tags: DocumentUpdate(tags=["tag1", "tag2", "tag3"])
        Change type: DocumentUpdate(document_type="markdown")
    """
    version: int | None = Field(
        None,
        ge=0,
        validation_alias=AliasChoices("version", "expected_version"),
        description=(
            "Concurrency token: the `version` returned when this document was read. "
            "If supplied and below the current version, the update is rejected as a "
            "conflict (409); if above the current version, it is rejected as a failed "
            "precondition (412). Omit to update without a token check."
        ),
    )
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=settings.DOCUMENT_TITLE_MAX_LENGTH,
        description="New title. Unchanged if null.",
    )
    description: str | None = Field(
        default=None,
        min_length=1,
        max_length=settings.DOCUMENT_DESCRIPTION_MAX_LENGTH,
        description="New description. Unchanged if null.",
    )
    content: str | None = Field(
        default=None,
        min_length=1,
        max_length=settings.DOCUMENT_CONTENT_MAX_LENGTH,
        description="New content. Unchanged if null.",
    )
    document_type: str | None = Field(
        default=None,
        max_length=100,
        description="New document type. Unchanged if null.",
    )
    filename: str | None = Field(
        default=None,
        max_length=500,
        description="New filename. Unchanged if null. Empty string clears.",
    )
    size_bytes: int | None = Field(
        default=None,
        ge=0,
        description="New size. Unchanged if null. Auto-calculated from content if content provided.",
    )
    tags: list[str] | None = Field(
        default=None,
        max_length=settings.DOCUMENT_TAGS_MAX_COUNT,
        description="New tags (replaces existing). Unchanged if null. Empty list [] clears tags.",
    )
    project_id: int | None = Field(
        default=None,
        description="New project association. Unchanged if null.",
    )

    # Provenance tracking fields (optional)
    source_repo: str | None = Field(default=None, max_length=200, description="New repository source. Unchanged if null.")
    source_files: list[str] | None = Field(default=None, description="New source files. Unchanged if null.")
    source_url: str | None = Field(default=None, max_length=2048, description="New source URL. Unchanged if null.")
    confidence: float | None = Field(default=None, ge=0.0, le=1.0, description="New confidence score. Unchanged if null.")
    encoding_agent: str | None = Field(default=None, max_length=100, description="New encoding agent. Unchanged if null.")
    encoding_version: str | None = Field(default=None, max_length=50, description="New encoding version. Unchanged if null.")
    agent_id: str | None = Field(default=None, max_length=100, description="New agent identity. Unchanged if null.")
    agent_version: str | None = Field(default=None, max_length=50, description="New agent version. Unchanged if null.")
    agent_model: str | None = Field(default=None, max_length=100, description="New LLM model. Unchanged if null.")

    @field_validator("source_files")
    @classmethod
    def validate_source_files(cls, v):
        if v is None:
            return None
        return [item.strip() for item in v if item.strip()]

    @field_validator("title", "description", "content", "document_type", "filename")
    @classmethod
    def strip_whitespace(cls, v, info):
        """Strip whitespace from string fields"""
        if v is None:
            return v

        stripped = v.strip()

        # Don't allow empty after stripping for required fields (if provided)
        if info.field_name in ["title", "description", "content"] and not stripped:
            raise ValueError(f"{info.field_name} cannot be empty or whitespace only")

        # For optional fields, empty string means "clear field"
        return stripped or None

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v):
        """Validate and clean tags"""
        if v is None:
            return None

        # Empty list is valid (clears tags)
        if not v:
            return []

        # Strip whitespace and remove empty strings
        cleaned = [tag.strip() for tag in v if tag and tag.strip()]

        if len(cleaned) > settings.DOCUMENT_TAGS_MAX_COUNT:
            raise ValueError(f"Maximum {settings.DOCUMENT_TAGS_MAX_COUNT} tags allowed")

        return cleaned

    model_config = ConfigDict(populate_by_name=True)


class Document(DocumentCreate):
    """Complete document model with generated fields

    Extends DocumentCreate with system-generated fields (id, timestamps, project_id).
    Used for responses that include full document details.

    Returned by:
    - create_document: After successfully creating a document
    - get_document: When retrieving a specific document by ID
    - update_document: After successfully updating a document
    """
    id: int = Field(
        ...,
        description="Unique document identifier (auto-generated)",
    )
    project_id: int | None = Field(
        default=None,
        description="Associated project ID. Null if not linked to a project.",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(tz=UTC),
        description="When the document was created (UTC)",
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(tz=UTC),
        description="When the document was last updated (UTC)",
    )
    version: int = Field(
        default=1,
        description=(
            "Concurrency token. Starts at 1 and increments on every successful "
            "mutation. Send it back as `version` on update to reject stale writes."
        ),
    )

    model_config = ConfigDict(from_attributes=True)


class DocumentSummary(BaseModel):
    """Lightweight document summary for list operations

    Excludes heavy content field to minimize token usage when listing
    multiple documents. Contains just enough info to identify and filter.

    Used by:
    - list_documents: When listing all documents or filtering by project/type/tags
    """
    id: int = Field(
        ...,
        description="Unique document identifier",
    )
    title: str = Field(
        ...,
        description="Document title",
    )
    description: str = Field(
        ...,
        description="Document description",
    )
    document_type: str | None = Field(
        default=None,
        description="Document format type",
    )
    filename: str | None = Field(
        default=None,
        description="Original filename if imported",
    )
    size_bytes: int = Field(
        ...,
        description="Document size in bytes",
    )
    tags: list[str] = Field(
        ...,
        description="Tags for categorization",
    )
    project_id: int | None = Field(
        default=None,
        description="Associated project ID",
    )
    created_at: datetime = Field(
        ...,
        description="When the document was created (UTC)",
    )
    updated_at: datetime = Field(
        ...,
        description="When the document was last updated (UTC)",
    )

    model_config = ConfigDict(from_attributes=True)


class DocumentTitleEntry(BaseModel):
    """Minimal identity of a document, for resolving references without a full read."""
    id: int
    title: str

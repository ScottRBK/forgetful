from datetime import UTC, datetime
from typing import Literal, get_args

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
)

from app.config.settings import settings


class MemoryCreate(BaseModel):
    """Request model for creating a memory
    
    Follows atomic memory principles (Zettlekasten)
    - ONE concept per memory (easily titled, understood at first glance)
    - for detailed analysis > 300 words, use create_document instead and
    create a smaller memory linking to the document

    Examples:
        Good (atomic): "TTS engine preferences: XTTS-v2"
        Bad (mega): "Complete TTS evaluation with all pros/cons/results" 
    """
    title: str = Field(
        ...,
        min_length=1,
        max_length=settings.MEMORY_TITLE_MAX_LENGTH,
        description="Concise, scannable title (5-50 words). Examples: 'Python QueueHandler prevents asyncio blocking', 'TTS preference: XTTS-v2'",
    )
    content: str = Field(
        ...,
        min_length=1,
        max_length=settings.MEMORY_CONTENT_MAX_LENGTH,
        description="ONE concept, self-contained (max ~400 words). If >300 words, use create_document and extract atomic memories instead.",
    )
    context: str = Field(
        ...,
        max_length=settings.MEMORY_CONTEXT_MAX_LENGTH,
        description="WHY this matters, HOW it relates to other concepts, WHAT implications. Enables intelligent auto-linking and semantic retrieval.",
    )
    keywords: list[str] = Field(
        ...,
        max_length=settings.MEMORY_KEYWORDS_MAX_COUNT,
        description="Search terms for semantic discovery (e.g., 'python', 'asyncio', 'logging'). Max 10.",
    )
    tags: list[str] = Field(
        ...,
        max_length=settings.MEMORY_TAGS_MAX_COUNT,
        description="Categories for grouping memories (e.g., 'pattern', 'decision', 'bug-fix'). Max 10.",
    )
    importance: int = Field(
        7,
        ge=1,
        le=10,
        description="Importance 1-10 (default 7): 9-10=personal facts/foundational patterns, 8-9=critical solutions/decisions, 7-8=useful patterns/preferences, 6-7=milestones/solutions, <6=discourage.",
    )
    project_ids: list[int] | None = Field(
        default=None,
        description="Link to project(s) for scoped queries. Enables 'show memories for Project X' filtering.",
    )
    code_artifact_ids: list[int] | None = Field(
        default=None,
        description="Code artifact IDs to link (create artifacts first). Links implementation examples to this memory.",
    )
    document_ids: list[int] | None = Field(
        default=None,
        description="Document IDs to link (create documents first). Links detailed analysis/narrative to this atomic memory.",
    )
    file_ids: list[int] | None = Field(
        default=None,
        description="File IDs to link (create files first). Links binary assets (images, PDFs, etc.) to this memory.",
    )
    skill_ids: list[int] | None = Field(
        default=None,
        description="Skill IDs to link (create skills first). Links procedural knowledge to this memory.",
    )

    # Provenance tracking fields (optional) - for tracing AI-generated content
    source_repo: str | None = Field(
        default=None,
        max_length=200,
        description="Repository/project source (e.g., 'owner/repo')",
    )
    source_files: list[str] | None = Field(
        default=None,
        description="Files that informed this memory (JSON list of paths)",
    )
    source_url: str | None = Field(
        default=None,
        max_length=2048,
        description="URL to original source material",
    )
    confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Encoding confidence score (0.0-1.0)",
    )
    encoding_agent: str | None = Field(
        default=None,
        max_length=100,
        description="Agent/process that created this memory",
    )
    encoding_version: str | None = Field(
        default=None,
        max_length=50,
        description="Version of encoding process/prompt",
    )
    agent_id: str | None = Field(
        default=None,
        max_length=100,
        description="Agent identity (e.g., 'CodeAgentUltra')",
    )
    agent_version: str | None = Field(
        default=None,
        max_length=50,
        description="Agent version (e.g., '1.0')",
    )
    agent_model: str | None = Field(
        default=None,
        max_length=100,
        description="LLM model used (e.g., 'claude-sonnet-4-6')",
    )

    @field_validator("keywords", "tags")
    @classmethod
    def validate_lists(cls, v, info):
        """Ensure the list doesn't contain empty strings and respect max count"""
        cleaned = [item.strip() for item in v if item.strip()]

        field_name = info.field_name
        max_count = settings.MEMORY_KEYWORDS_MAX_COUNT if field_name == "keywords" else settings.MEMORY_TAGS_MAX_COUNT

        if len(cleaned) > max_count:
            raise ValueError(f"Too many {field_name} ({len(cleaned)}, max {max_count})")

        return cleaned

    @field_validator("source_files")
    @classmethod
    def validate_source_files(cls, v):
        """Clean empty strings from source_files list"""
        if v is None:
            return None
        return [item.strip() for item in v if item.strip()]

class MemoryUpdate(BaseModel):
    """Request model for updating a memory"""
    version: int | None = Field(
        None,
        ge=0,
        validation_alias=AliasChoices("version", "expected_version"),
        description=(
            "Concurrency token: the `version` returned when this memory was read. "
            "If supplied and below the current version, the update is rejected as a "
            "conflict (409); if above the current version, it is rejected as a failed "
            "precondition (412). Omit to update without a token check."
        ),
    )
    title: str | None = Field(
        None,
        min_length=1,
        max_length=settings.MEMORY_TITLE_MAX_LENGTH,
        description="New title (5-50 words, scannable). Unchanged if null.",
    )
    content: str | None = Field(
        None,
        min_length=1,
        max_length=settings.MEMORY_CONTENT_MAX_LENGTH,
        description="New content (ONE concept, max ~400 words). Unchanged if null.",
    )
    context: str | None = Field(
        None,
        min_length=1,
        max_length=settings.MEMORY_CONTEXT_MAX_LENGTH,
        description="New context (WHY/HOW/WHAT for auto-linking). Unchanged if null.",
    )
    keywords: list[str] | None = Field(
        None,
        max_length=settings.MEMORY_KEYWORDS_MAX_COUNT,
        description="New search terms (max 10). Replaces existing if provided, unchanged if null.",
    )
    tags: list[str] | None = Field(
        None,
        max_length=settings.MEMORY_TAGS_MAX_COUNT,
        description="New categories (max 10). Replaces existing if provided, unchanged if null.",
    )
    importance: int | None = Field(
        None,
        ge=1,
        le=10,
        description="New importance 1-10: 9-10=personal/foundational, 8-9=critical, 7-8=useful, 6-7=milestones, <6=discourage. Unchanged if null.",
    )
    project_ids: list[int] | None = Field(
        None,
        description="New project associations. Replaces existing if provided, unchanged if null.",
    )
    code_artifact_ids: list[int] | None = Field(
        None,
        description="New code artifact links. Replaces existing if provided, unchanged if null.",
    )
    document_ids: list[int] | None = Field(
        None,
        description="New document links. Replaces existing if provided, unchanged if null.",
    )
    file_ids: list[int] | None = Field(
        None,
        description="New file links. Replaces existing if provided, unchanged if null.",
    )
    skill_ids: list[int] |None = Field(
        None,
        description="New skill IDs to link (create sklls first) to this memory",
    )

    # Provenance tracking fields (optional) - for tracing AI-generated content
    source_repo: str | None = Field(
        None,
        max_length=200,
        description="New repository/project source. Unchanged if null.",
    )
    source_files: list[str] | None = Field(
        None,
        description="New source files list. Replaces existing if provided, unchanged if null.",
    )
    source_url: str | None = Field(
        None,
        max_length=2048,
        description="New URL to source material. Unchanged if null.",
    )
    confidence: float | None = Field(
        None,
        ge=0.0,
        le=1.0,
        description="New encoding confidence score (0.0-1.0). Unchanged if null.",
    )
    encoding_agent: str | None = Field(
        None,
        max_length=100,
        description="New agent/process identifier. Unchanged if null.",
    )
    encoding_version: str | None = Field(
        None,
        max_length=50,
        description="New encoding process version. Unchanged if null.",
    )
    agent_id: str | None = Field(
        None,
        max_length=100,
        description="New agent identity. Unchanged if null.",
    )
    agent_version: str | None = Field(
        None,
        max_length=50,
        description="New agent version. Unchanged if null.",
    )
    agent_model: str | None = Field(
        None,
        max_length=100,
        description="New LLM model. Unchanged if null.",
    )

    @field_validator("keywords", "tags")
    @classmethod
    def validate_lists(cls, v, info):
        """Ensure the list doesn't contain empty strings and respect max count"""
        if v is None:
            return None  # Keep None for optional fields in update model

        cleaned = [item.strip() for item in v if item.strip()]

        field_name = info.field_name
        max_count = settings.MEMORY_KEYWORDS_MAX_COUNT if field_name == "keywords" else settings.MEMORY_TAGS_MAX_COUNT

        if len(cleaned) > max_count:
            raise ValueError(f"Too many {field_name} ({len(cleaned)}, max {max_count})")

        return cleaned

    @field_validator("source_files")
    @classmethod
    def validate_source_files(cls, v):
        """Clean empty strings from source_files list"""
        if v is None:
            return None
        return [item.strip() for item in v if item.strip()]

    model_config = ConfigDict(populate_by_name=True)


class MemoryObsoleteRequest(BaseModel):
    """Optional REST body for marking a memory obsolete."""

    reason: str = "Marked obsolete via API"
    superseded_by: int | None = None


class Memory(MemoryCreate):
    id: int
    created_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC), frozen=True)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    version: int = Field(
        default=1,
        description=(
            "Concurrency token. Starts at 1 and increments on every successful "
            "mutation. Send it back as `version` on update to reject stale writes."
        ),
    )
    project_ids: list[int] = Field(default_factory=list)
    linked_memory_ids: list[int] = Field(default_factory=list)
    code_artifact_ids: list[int] = Field(default_factory=list, description="Linked code artifact IDs")
    document_ids: list[int] = Field(default_factory=list, description="Linked document IDs")
    file_ids: list[int] = Field(default_factory=list, description="Linked file IDs")
    skill_ids: list[int] = Field(default_factory=list, description="Linked skill Ids")

    # Lifecycle management fields
    is_obsolete: bool = Field(default=False, description="Whether this memory has been marked obsolete")
    obsolete_reason: str | None = Field(default=None, description="Reason why this memory was marked obsolete")
    superseded_by: int | None = Field(default=None, description="ID of memory that supersedes this one")
    obsoleted_at: datetime | None = Field(default=None, description="When this memory was marked obsolete")

    # Usage tracking (read-only from the API surface; mutated only by the
    # internal `record_memory_access` repository method so `updated_at` is not
    # distorted and external callers cannot fake read counters).
    access_count: int = Field(default=0, description="Number of times this memory has been returned by a read path")
    last_accessed_at: datetime | None = Field(
        default=None,
        description="Last time this memory was returned by a read path (null = never accessed)",
    )

    model_config = ConfigDict(from_attributes=True)

class MemorySummary(BaseModel):
    """Lightweight memory summary for list views"""
    id: int
    title: str
    keywords: list[str]
    tags: list[str]
    importance: int
    created_at: datetime
    updated_at: datetime
    similarity: float | None = Field(
        default=None,
        description="Cosine similarity to the new memory when returned by create_memory",
    )

    model_config = ConfigDict(from_attributes=True)


class MemoryScore(BaseModel):
    """Retrieval score for one primary memory, aligned by index with primary_memories"""

    memory_id: int
    similarity: float = Field(..., description="1 - cosine distance to the query embedding")
    rerank_score: float | None = Field(
        default=None,
        description="Cross-encoder score when RERANKING_ENABLED, else null",
    )
    keyword_rank: int | None = Field(
        default=None,
        description="1-based rank in the keyword leg when HYBRID_SEARCH_ENABLED, omitted otherwise",
    )
    fusion_score: float | None = Field(
        default=None,
        description="Reciprocal Rank Fusion score when HYBRID_SEARCH_ENABLED, omitted otherwise",
    )

    @model_serializer(mode="wrap")
    def _serialize_memory_score(self, serializer, _info):
        data = serializer(self)
        if self.keyword_rank is None:
            data.pop("keyword_rank", None)
        if self.fusion_score is None:
            data.pop("fusion_score", None)
        return data


class ObsoleteMatch(BaseModel):
    """Obsolete memory whose embedding is at or above OBSOLETE_WARNING_THRESHOLD"""

    id: int
    title: str
    similarity: float
    obsolete_reason: str | None = None
    superseded_by: int | None = None
    obsoleted_at: datetime | None = None
    project_ids: list[int] = Field(default_factory=list)


class MemoryCreateResponse(BaseModel):
    """Lightweight response information to confirm memory creation"""
    id: int
    title: str
    version: int = Field(default=1, description="Concurrency token of the new memory (always 1 at creation)")
    linked_memory_ids: list[int] = Field(default_factory=list)
    project_ids: list[int] = Field(default_factory=list)
    code_artifact_ids: list[int] = Field(default_factory=list)
    document_ids: list[int] = Field(default_factory=list)
    file_ids: list[int] = Field(default_factory=list)
    skill_ids: list[int] = Field(default_factory=list)
    similar_memories: list[MemorySummary] = Field(
        default_factory=list,
        description="Summaries of similar memories that were auto-linked for review",
    )
    obsolete_matches: list[ObsoleteMatch] = Field(
        default_factory=list,
        description=(
            "Obsolete memories at or above OBSOLETE_WARNING_THRESHOLD when OBSOLETE_WARNING_ENABLED; "
            "always [] when OBSOLETE_WARNING_ENABLED is false; check superseded_by before keeping this memory"
        ),
    )


class MemoryListResponse(BaseModel):
    """Paginated list of memories for REST API"""
    memories: list[Memory]
    total: int = Field(..., description="Total count of memories matching filters")
    limit: int = Field(..., description="Maximum results per page")
    offset: int = Field(..., description="Number of results skipped")

class MemoryQueryRequest(BaseModel):
    """Request model for querying memories"""
    query: str = Field(
        ...,
        min_length=1,
        description="Natural language query for semantic search (e.g., 'Python logging best practices')",
    )
    query_context: str | None = Field(
        None,
        description=(
            "Optional context explaining why you are searching for this information. "
            "An agent can state the reasoning behind a search, which is appended to the rerank "
            "query and can sharpen the ranking. Omit it when there is no such reasoning to give, "
            "for example a search box: the query is then reranked on its own."
        ),
    )

    k: int = Field(
        3,
        ge=1,
        le=20,
        description="Number of top semantic matches to return (primary results)",
    )
    include_links: int = Field(
        1,
        ge=0,
        le=5,
        description="Graph traversal depth (0=no links, 1=direct neighbors, 2+=exponential context bloat). Recommended: 0-1.",
    )
    token_context_threshold: int = Field(
        8000,
        ge=4000,
        le=25000,
        description="Max tokens before truncating results (8K default fits most LLM contexts)",
    )
    max_links_per_primary: int = Field(
        5,
        ge=0,
        le=10,
        description="Max linked memories per primary result (controls context expansion)",
    )
    importance_threshold: int | None = Field(
        None,
        ge=1,
        le=10,
        description="Filter out memories below this importance (e.g., 7=only important memories)",
    )
    project_ids: list[int] | None = Field(
        None,
        description="Filter results to specific projects (scoped search within project context)",
    )
    strict_project_filter: bool = Field(
        False,
        description="Opt out flag to exclude memories from being retrieved from outside of the project",
    )

    @field_validator("query_context")
    @classmethod
    def normalise_query_context(cls, value: str | None) -> str | None:
        """Treat a context that says nothing as absent.

        Everything downstream tests this field for truthiness before composing
        the rerank query, so a whitespace-only value would be appended to the
        query as if it carried meaning, and would be written to the activity
        trail as though the caller had given a reason. Normalising here keeps
        one definition of blank for the REST, MCP and CLI paths.
        """
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class LinkedMemory(BaseModel):
    """Memory with linked context"""
    memory: Memory
    link_source_id: int = Field(..., description="ID of memory this is linked from")

    model_config = ConfigDict(from_attributes=True)

class MemoryQueryResult(BaseModel):
    """Response Model for memory query"""
    query: str
    primary_memories: list[Memory]
    linked_memories: list[LinkedMemory] = Field(default_factory=list)
    scores: list[MemoryScore] = Field(
        default_factory=list,
        description="One entry per primary memory, same order",
    )
    total_count: int
    token_count: int
    truncated: bool = Field(False, description="Whether the results were truncated due to token budget")


QueryMemoryResponseFormat = Literal["full", "compact"]


class CompactQueryMemory(BaseModel):
    """Token-economy projection of a primary memory in query_memory compact mode."""

    id: int
    title: str
    content: str
    context: str
    importance: int
    tags: list[str]
    project_ids: list[int]


class CompactLinkedQueryMemory(CompactQueryMemory):
    """Flattened linked memory row for query_memory compact mode."""

    link_source_id: int


class CompactMemoryScore(BaseModel):
    """Token-economy score row for query_memory compact mode."""

    memory_id: int
    similarity: float
    fusion_score: float | None = None

    @model_serializer(mode="wrap")
    def _serialize_compact_memory_score(self, serializer, _info):
        data = serializer(self)
        if self.fusion_score is None:
            data.pop("fusion_score", None)
        return data


class MemoryQueryCompactResult(BaseModel):
    """Compact response model for memory query."""

    query: str
    primary_memories: list[CompactQueryMemory]
    linked_memories: list[CompactLinkedQueryMemory] = Field(default_factory=list)
    scores: list[CompactMemoryScore] = Field(default_factory=list)
    total_count: int
    token_count: int
    truncated: bool = Field(False, description="Whether the results were truncated due to token budget")


def _memory_to_compact_query_memory(memory: Memory) -> CompactQueryMemory:
    return CompactQueryMemory.model_validate(
        memory.model_dump(include=set(CompactQueryMemory.model_fields)),
    )


def compact_memory_query_result(result: MemoryQueryResult) -> MemoryQueryCompactResult:
    """Project a full query result into compact MCP response shape."""

    return MemoryQueryCompactResult(
        query=result.query,
        primary_memories=[
            _memory_to_compact_query_memory(memory) for memory in result.primary_memories
        ],
        linked_memories=[
            CompactLinkedQueryMemory(
                **_memory_to_compact_query_memory(linked.memory).model_dump(),
                link_source_id=linked.link_source_id,
            )
            for linked in result.linked_memories
        ],
        scores=[
            CompactMemoryScore(
                memory_id=score.memory_id,
                similarity=score.similarity,
                fusion_score=score.fusion_score,
            )
            for score in result.scores
        ],
        total_count=result.total_count,
        token_count=result.token_count,
        truncated=result.truncated,
    )


def parse_query_memory_response_format(value: str) -> QueryMemoryResponseFormat:
    """Return value as a QueryMemoryResponseFormat; raise ValueError otherwise."""
    allowed = get_args(QueryMemoryResponseFormat)
    if value not in allowed:
        raise ValueError(
            f"response_format must be one of {allowed!r}, got {value!r}",
        )
    return value


class MemoryLinkRequest(BaseModel):
    """Request model for linking memories"""
    memory_id: int = Field(..., description="Source memory ID")
    related_ids: list[int] = Field(..., min_length=1, description="Target memory IDs to link")

    @field_validator("related_ids")
    @classmethod
    def validate_related_ids(cls, v, info):
        """Ensure memory is not linking to itself"""
        if "memory_id" in info.data and info.data["memory_id"] in v:
            raise ValueError("Cannot link memory to itself")
        return v


class MemoryTitleEntry(BaseModel):
    """Minimal identity of a memory, for resolving references without a full read."""
    id: int
    title: str

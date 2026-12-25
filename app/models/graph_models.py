"""Pydantic models for graph visualization and subgraph traversal.

Used by the /api/v1/graph/subgraph endpoint and by the narrow
projection queries behind the compact graph response.
"""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class GraphProjectionEntry(BaseModel):
    """One node row selected for the compact graph projection.

    Only the columns the compact payload ships are present: identity,
    label, the painted/projected ``data`` fields (``importance``,
    ``project_id``, ``plan_id``) and, for memories, the relation id
    lists the edge builders need as endpoints. Everything else (full
    content, embeddings, tags, timestamps) is never selected.
    """

    id: int
    label: str
    importance: int | None = None
    project_id: int | None = None
    plan_id: int | None = None
    is_obsolete: bool = False
    obsolete_reason: str | None = None
    obsoleted_at: datetime | None = None
    superseded_by: int | None = None
    updated_at: datetime | None = None
    project_ids: list[int] = Field(default_factory=list)
    document_ids: list[int] = Field(default_factory=list)
    code_artifact_ids: list[int] = Field(default_factory=list)
    file_ids: list[int] = Field(default_factory=list)
    skill_ids: list[int] = Field(default_factory=list)


class SubgraphNode(BaseModel):
    """A node in the subgraph with depth information from center."""

    id: str = Field(
        ...,
        description="Prefixed node ID in format 'memory_123', 'entity_456', 'project_789', 'document_123', 'code_artifact_456', 'file_789', 'skill_123', 'plan_456', or 'task_789'",
    )
    type: Literal["memory", "entity", "project", "document", "code_artifact", "file", "skill", "plan", "task"] = Field(
        ...,
        description="Node type: 'memory', 'entity', 'project', 'document', 'code_artifact', 'file', 'skill', 'plan', or 'task'",
    )
    depth: int = Field(
        ...,
        ge=0,
        description="Distance from center node (0 = center node)",
    )
    label: str = Field(
        ...,
        description="Display label (memory title, entity name, project name, document title, or artifact title)",
    )
    data: dict[str, Any] = Field(
        default_factory=dict,
        description="Full node data including all relevant fields",
    )


class SubgraphEdge(BaseModel):
    """An edge connecting two nodes in the subgraph."""

    id: str = Field(
        ...,
        description="Unique edge identifier",
    )
    source: str = Field(
        ...,
        description="Source node ID (prefixed)",
    )
    target: str = Field(
        ...,
        description="Target node ID (prefixed)",
    )
    type: Literal[
        "memory_link",
        "entity_memory",
        "entity_relationship",
        "entity_project",
        "memory_project",
        "document_project",
        "code_artifact_project",
        "memory_document",
        "memory_skill",
        "memory_code_artifact",
        "memory_file",
        "file_project",
        "entity_file",
        "skill_project",
        "skill_file",
        "skill_code_artifact",
        "skill_document",
        "plan_project",
        "plan_task",
    ] = Field(
        ...,
        description="Edge type indicating relationship kind",
    )
    data: dict[str, Any] | None = Field(
        default=None,
        description="Additional edge metadata (for entity_relationship: relationship_type, strength, confidence)",
    )


class SubgraphMeta(BaseModel):
    """Metadata about the subgraph traversal result."""

    center_node_id: str = Field(
        ...,
        description="The center node ID used for traversal",
    )
    depth: int = Field(
        ...,
        description="The depth parameter used for traversal",
    )
    node_types: list[str] = Field(
        ...,
        description="Node types included in traversal",
    )
    max_nodes: int = Field(
        ...,
        description="Maximum nodes limit used",
    )
    # Node counts
    memory_count: int = Field(
        ...,
        ge=0,
        description="Number of memory nodes in result",
    )
    entity_count: int = Field(
        ...,
        ge=0,
        description="Number of entity nodes in result",
    )
    project_count: int = Field(
        default=0,
        ge=0,
        description="Number of project nodes in result",
    )
    document_count: int = Field(
        default=0,
        ge=0,
        description="Number of document nodes in result",
    )
    code_artifact_count: int = Field(
        default=0,
        ge=0,
        description="Number of code artifact nodes in result",
    )
    file_count: int = Field(
        default=0,
        ge=0,
        description="Number of file nodes in result",
    )
    # Edge counts
    edge_count: int = Field(
        ...,
        ge=0,
        description="Total number of edges in result",
    )
    memory_link_count: int = Field(
        ...,
        ge=0,
        description="Number of memory-to-memory edges",
    )
    entity_relationship_count: int = Field(
        ...,
        ge=0,
        description="Number of entity-to-entity edges",
    )
    entity_memory_count: int = Field(
        ...,
        ge=0,
        description="Number of entity-to-memory edges",
    )
    entity_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of entity-to-project edges",
    )
    memory_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of memory-to-project edges",
    )
    document_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of document-to-project edges",
    )
    code_artifact_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of code_artifact-to-project edges",
    )
    memory_document_count: int = Field(
        default=0,
        ge=0,
        description="Number of memory-to-document edges",
    )
    memory_code_artifact_count: int = Field(
        default=0,
        ge=0,
        description="Number of memory-to-code_artifact edges",
    )
    memory_file_count: int = Field(
        default=0,
        ge=0,
        description="Number of memory-to-file edges",
    )
    file_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of file-to-project edges",
    )
    entity_file_count: int = Field(
        default=0,
        ge=0,
        description="Number of entity-to-file edges",
    )
    skill_count: int = Field(
        default=0,
        ge=0,
        description="Number of skills",
    )
    memory_skill_count: int = Field(
        default=0,
        ge=0,
        description="Number of memory-to-skill edges",
    )
    skill_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of skill-to-project edges",
    )
    skill_file_count: int = Field(
        default=0,
        ge=0,
        description="Number of skill-to-file edges",
    )
    skill_code_artifact_count: int = Field(
        default=0,
        ge=0,
        description="Number of skill-to-code-artifact edges",
    )
    skill_document_count: int = Field(
        default=0,
        ge=0,
        description="Number of skill-to-document edges",
    )
    plan_count: int = Field(
        default=0,
        ge=0,
        description="Number of plan nodes in result",
    )
    task_count: int = Field(
        default=0,
        ge=0,
        description="Number of task nodes in result",
    )
    plan_project_count: int = Field(
        default=0,
        ge=0,
        description="Number of plan-to-project edges",
    )
    plan_task_count: int = Field(
        default=0,
        ge=0,
        description="Number of plan-to-task edges",
    )
    truncated: bool = Field(
        False,
        description="True if max_nodes limit was reached and result is incomplete",
    )


class SubgraphResponse(BaseModel):
    """Complete response for subgraph traversal."""

    nodes: list[SubgraphNode] = Field(
        ...,
        description="List of nodes in the subgraph with depth info",
    )
    edges: list[SubgraphEdge] = Field(
        ...,
        description="List of edges between nodes in the subgraph",
    )
    meta: SubgraphMeta = Field(
        ...,
        description="Metadata about the traversal",
    )

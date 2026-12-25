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


def _patch_node(node_type: str, entity_id: int, label: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"{node_type}_{entity_id}", "type": node_type, "label": label, "data": data}


def _patch_edge(edge_type: str, source: str, target: str) -> dict[str, Any]:
    # Graph edge ids are owner-first, except same-type links which
    # canonicalise on the numeric id pair (memory_link,
    # entity_relationship), matching the graph assembly.
    if source.rpartition("_")[0] == target.rpartition("_")[0]:
        def sort_key(node_id: str):
            prefix, _, suffix = node_id.rpartition("_")
            return (prefix, int(suffix)) if suffix.isdigit() else (prefix, suffix)

        source, target = sorted((source, target), key=sort_key)
    return {"id": f"{source}_{target}", "source": source, "target": target, "type": edge_type}


def _patch_timestamp(value: Any) -> Any:
    if isinstance(value, str) and value.endswith("Z"):
        return value[:-1] + "+00:00"
    return value


def build_graph_patch(
    entity_type: str, entity_id: int, action: str, snapshot: dict[str, Any],
) -> dict[str, Any] | None:
    """Compact node/edge triples a client can apply without a refetch.

    Built from the event snapshot alone: the node in compact graph
    shape plus every edge derivable from the snapshot's own relation
    fields. Anything not derivable that way (reverse associations)
    is left to the client's next fetch. Returns None for actions and
    entity types with nothing patchable; deletions carry only the
    removed edge for link-like events, since the entity removal is
    already named by the event's own type and id.
    """
    if action not in ("created", "updated", "deleted"):
        return None
    snap = snapshot or {}
    if entity_type == "link":
        source_id, target_id = snap.get("source_id"), snap.get("target_id")
        if source_id is None or target_id is None:
            return None
        return {"node": None, "edges": [_patch_edge("memory_link", f"memory_{source_id}", f"memory_{target_id}")]}
    if entity_type == "entity_relationship":
        source_id = snap.get("source_entity_id")
        target_id = snap.get("target_entity_id")
        if source_id is None or target_id is None:
            return None
        edge = _patch_edge("entity_relationship", f"entity_{source_id}", f"entity_{target_id}")
        if snap.get("relationship_type") is not None:
            edge["data"] = {"relationship_type": snap["relationship_type"]}
        return {"node": None, "edges": [edge]}
    if action == "deleted":
        return None
    node: dict[str, Any] | None = None
    edges: list[dict[str, Any]] = []
    if entity_type == "memory":
        data: dict[str, Any] = {}
        if snap.get("importance") is not None:
            data["importance"] = snap["importance"]
        data["is_obsolete"] = bool(snap.get("is_obsolete", False))
        data["project_ids"] = list(snap.get("project_ids") or [])
        for field in ("obsolete_reason", "obsoleted_at", "superseded_by", "updated_at"):
            if snap.get(field) is not None:
                data[field] = _patch_timestamp(snap[field])
        node = _patch_node("memory", entity_id, str(snap.get("title") or ""), data)
        for linked_id in snap.get("linked_memory_ids") or []:
            edges.append(_patch_edge("memory_link", f"memory_{entity_id}", f"memory_{linked_id}"))
        for project_id in snap.get("project_ids") or []:
            edges.append(_patch_edge("memory_project", f"memory_{entity_id}", f"project_{project_id}"))
        for field, edge_type, target_type in (
            ("document_ids", "memory_document", "document"),
            ("code_artifact_ids", "memory_code_artifact", "code_artifact"),
            ("file_ids", "memory_file", "file"),
            ("skill_ids", "memory_skill", "skill"),
        ):
            for target_id in snap.get(field) or []:
                edges.append(_patch_edge(edge_type, f"memory_{entity_id}", f"{target_type}_{target_id}"))
    elif entity_type == "entity":
        project_ids = list(snap.get("project_ids") or [])
        node = _patch_node("entity", entity_id, str(snap.get("name") or ""), {"project_ids": project_ids})
        for project_id in project_ids:
            edges.append(_patch_edge("entity_project", f"entity_{entity_id}", f"project_{project_id}"))
    elif entity_type == "project":
        node = _patch_node("project", entity_id, str(snap.get("name") or ""), {})
    elif entity_type in ("document", "code_artifact", "file", "skill", "plan"):
        label_field = "filename" if entity_type == "file" else "name" if entity_type == "skill" else "title"
        data = {}
        if entity_type == "skill" and snap.get("importance") is not None:
            data["importance"] = snap["importance"]
        if snap.get("project_id") is not None:
            data["project_id"] = snap["project_id"]
            edges.append(_patch_edge(f"{entity_type}_project", f"{entity_type}_{entity_id}", f"project_{snap['project_id']}"))
        node = _patch_node(entity_type, entity_id, str(snap.get(label_field) or ""), data)
    elif entity_type == "task":
        data = {}
        if snap.get("plan_id") is not None:
            data["plan_id"] = snap["plan_id"]
            edges.append(_patch_edge("plan_task", f"plan_{snap['plan_id']}", f"task_{entity_id}"))
        node = _patch_node("task", entity_id, str(snap.get("title") or ""), data)
    if node is None:
        return None
    return {"node": node, "edges": edges}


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

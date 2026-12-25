"""REST API endpoints for Graph visualization.

Phase 4 of the Web UI foundation (Issue #3).
Provides graph data (nodes and edges) for visualization UI.
"""
import logging
from typing import Any

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config.settings import settings
from app.exceptions import NotFoundError
from app.middleware.auth import get_user_from_request
from app.routes.api.params import parse_path_int

logger = logging.getLogger(__name__)

GRAPH_NODE_TYPES = (
    "memory", "entity", "project", "document", "code_artifact",
    "file", "skill", "plan", "task",
)

# Fields of the per-node ``data`` payload that graph clients paint or
# scope by: importance sizes memory nodes, project_id/plan_id and
# entity project_ids drive project scoping and plan/task nesting,
# and the obsolete fields let a client tell superseded memories
# apart when they are requested. Everything else in the default
# payload (tags, timestamps, descriptions, statuses) is detail-panel
# material, fetched on selection via the detail routes.
_COMPACT_NODE_DATA_FIELDS = (
    "importance", "project_id", "plan_id", "is_obsolete",
    "obsolete_reason", "obsoleted_at", "superseded_by", "project_ids",
    "updated_at",
)

COMPACT_MAX_NODES_CAP = 100_000
COMPACT_DEFAULT_MAX_NODES = 10_000


def _graph_meta_counts(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Per-type node/edge counts for the overview meta block."""
    node_counts = dict.fromkeys(GRAPH_NODE_TYPES, 0)
    for node in nodes:
        if node["type"] in node_counts:
            node_counts[node["type"]] += 1
    edge_counts: dict[str, int] = {}
    for edge in edges:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1
    return {
        "memory_count": node_counts["memory"],
        "entity_count": node_counts["entity"],
        "project_count": node_counts["project"],
        "document_count": node_counts["document"],
        "code_artifact_count": node_counts["code_artifact"],
        "file_count": node_counts["file"],
        "skill_count": node_counts["skill"],
        "plan_count": node_counts["plan"],
        "task_count": node_counts["task"],
        "edge_count": len(edges),
        "memory_link_count": edge_counts.get("memory_link", 0),
        "entity_relationship_count": edge_counts.get("entity_relationship", 0),
        "entity_memory_count": edge_counts.get("entity_memory", 0),
        "entity_project_count": edge_counts.get("entity_project", 0),
        "memory_project_count": edge_counts.get("memory_project", 0),
        "document_project_count": edge_counts.get("document_project", 0),
        "code_artifact_project_count": edge_counts.get("code_artifact_project", 0),
        "memory_document_count": edge_counts.get("memory_document", 0),
        "memory_code_artifact_count": edge_counts.get("memory_code_artifact", 0),
        "memory_file_count": edge_counts.get("memory_file", 0),
        "file_project_count": edge_counts.get("file_project", 0),
        "entity_file_count": edge_counts.get("entity_file", 0),
        "memory_skill_count": edge_counts.get("memory_skill", 0),
        "skill_project_count": edge_counts.get("skill_project", 0),
        "skill_file_count": edge_counts.get("skill_file", 0),
        "skill_code_artifact_count": edge_counts.get("skill_code_artifact", 0),
        "skill_document_count": edge_counts.get("skill_document", 0),
        "plan_project_count": edge_counts.get("plan_project", 0),
        "plan_task_count": edge_counts.get("plan_task", 0),
    }


def _compact_node(node: dict[str, Any]) -> dict[str, Any]:
    data = {
        field: node["data"][field]
        for field in _COMPACT_NODE_DATA_FIELDS
        if isinstance(node.get("data"), dict) and node["data"].get(field) is not None
    }
    return {"id": node["id"], "type": node["type"], "label": node["label"], "data": data}


def _compact_edge(edge: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {
        "id": edge["id"],
        "source": edge["source"],
        "target": edge["target"],
        "type": edge["type"],
    }
    # The relationship subtype is the one edge datum clients paint
    # (hover text); strength/confidence/metadata are not.
    if edge["type"] == "entity_relationship" and isinstance(edge.get("data"), dict):
        subtype = edge["data"].get("relationship_type")
        if subtype is not None:
            compact["data"] = {"relationship_type": subtype}
    return compact


def _sample_graph_nodes(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]], max_nodes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Bound a graph to ``max_nodes`` by degree-and-type sampling.

    Selection order, all deterministic (degree desc, then type, then id):
    project anchors first (highest degree), then a per-type floor taken
    by degree so rare types and outliers survive, then a global
    highest-degree fill so the connected skeleton is kept. Edges are
    the induced subgraph on the selected nodes, in input order.
    Returns (nodes, edges, sampled).
    """
    if len(nodes) <= max_nodes:
        return nodes, edges, False
    degree: dict[str, int] = {}
    for edge in edges:
        degree[edge["source"]] = degree.get(edge["source"], 0) + 1
        degree[edge["target"]] = degree.get(edge["target"], 0) + 1

    def rank(node: dict[str, Any]) -> tuple[int, str, str]:
        return (-degree.get(node["id"], 0), node["type"], node["id"])

    selected: set[str] = set()
    projects = sorted((n for n in nodes if n["type"] == "project"), key=rank)
    for node in projects:
        if len(selected) >= max_nodes:
            break
        selected.add(node["id"])
    by_type: dict[str, list[dict[str, Any]]] = {}
    for node in sorted(nodes, key=rank):
        by_type.setdefault(node["type"], []).append(node)
    present_types = sorted(by_type)
    remaining = max_nodes - len(selected)
    if remaining > 0 and present_types:
        floor = max(1, remaining // (2 * len(present_types)))
        for node_type in present_types:
            for node in by_type[node_type][:floor]:
                if len(selected) >= max_nodes:
                    break
                selected.add(node["id"])
    for node in sorted(nodes, key=rank):
        if len(selected) >= max_nodes:
            break
        selected.add(node["id"])
    kept_nodes = [n for n in nodes if n["id"] in selected]
    kept_edges = [
        e for e in edges if e["source"] in selected and e["target"] in selected
    ]
    return kept_nodes, kept_edges, True


def _compact_graph_response(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    total_memory_count: int,
    max_nodes: int,
    collection_totals: dict[str, int] | None = None,
    collection_returned: dict[str, int] | None = None,
    collection_mode: str = "bounded",
    collection_limit: int | None = None,
) -> dict[str, Any]:
    """Compact projection body: slim nodes/edges plus honest totals.

    ``collection_totals``/``collection_returned`` are the shared
    assembly's full filtered counts and returned counts, so a compact
    response cut by GRAPH_COLLECTION_LIMIT reports the same bounded
    truncation the default response reports, on top of any sampling
    truncation ``max_nodes`` causes.
    """
    totals = dict.fromkeys(GRAPH_NODE_TYPES, 0)
    for node in nodes:
        if node["type"] in totals:
            totals[node["type"]] += 1
    if collection_totals:
        totals.update(collection_totals)
    truncated_types = sorted(
        node_type
        for node_type, total in (collection_totals or {}).items()
        if node_type != "memory"
        and (collection_returned or {}).get(node_type, 0) < total
    )
    kept_nodes, kept_edges, sampled = _sample_graph_nodes(nodes, edges, max_nodes)
    compact_nodes = [_compact_node(n) for n in kept_nodes]
    compact_edges = [_compact_edge(e) for e in kept_edges]
    meta = {
        **_graph_meta_counts(compact_nodes, compact_edges),
        "total_memory_count": total_memory_count,
        "offset": 0,
        "limit": max_nodes,
        "has_more": sampled or bool(truncated_types),
        "projection": "compact",
        "sampled": sampled,
        "truncated": sampled or bool(truncated_types),
        "max_nodes": max_nodes,
        "nodes_total": len(nodes),
        "edges_total": len(edges),
        "totals": totals,
        "collection_limits": {
            "mode": collection_mode,
            "limit_per_type": (
                collection_limit if collection_mode == "bounded" else None
            ),
            "truncated": bool(truncated_types),
            "truncated_types": truncated_types,
            "totals": collection_totals or {},
        },
    }
    return {"nodes": compact_nodes, "edges": compact_edges, "meta": meta}


def register(mcp: FastMCP):
    """Register graph REST routes with FastMCP"""
    # Constants for valid node types
    ALL_NODE_TYPES = {"memory", "entity", "project", "document", "code_artifact", "file", "skill", "plan", "task"}

    # Map node type to (service attr, feature flag name) for feature-flag checks.
    # Types not listed here are always available (memory/entity/project/etc.).
    FLAG_GATED_TYPES = {
        "file": ("file_service", "FILES_ENABLED"),
        "skill": ("skill_service", "SKILLS_ENABLED"),
        "plan": ("plan_service", "PLANNING_ENABLED"),
        "task": ("task_service", "PLANNING_ENABLED"),
    }

    def _resolve_available_node_types() -> set[str]:
        """Return the set of node types available given current feature flags."""
        available = set(ALL_NODE_TYPES)
        for node_type, (service_attr, _flag_name) in FLAG_GATED_TYPES.items():
            if getattr(mcp, service_attr, None) is None:
                available.discard(node_type)
        return available

    def _parse_obsolete_filter(params):
        """Shared obsolete filter parsing for the subgraph routes.

        Returns (include_obsolete, obsolete_only), or a 400 response
        for an invalid value. Legacy include_obsolete=true maps to
        "all" when the explicit parameter is absent.
        """
        obsolete_filter = params.get("obsolete")
        if obsolete_filter is not None and obsolete_filter not in ("active", "all", "obsolete"):
            return JSONResponse(
                {"error": f"Invalid obsolete: {obsolete_filter}. Valid values: active, all, obsolete"},
                status_code=400,
            )
        if obsolete_filter is None:
            obsolete_filter = (
                "all" if params.get("include_obsolete", "false").lower() == "true" else "active"
            )
        return obsolete_filter in ("all", "obsolete"), obsolete_filter == "obsolete"

    async def _assemble_graph_page(
        user,
        *,
        include_memories: bool,
        include_entities: bool,
        include_projects: bool,
        include_documents: bool,
        include_code_artifacts: bool,
        include_files: bool,
        include_skills: bool,
        include_plans: bool,
        include_tasks: bool,
        limit: int,
        offset: int,
        project_ids: list[int] | None,
        scoped_project_id: int | None,
        sort_by: str,
        sort_order: str,
        cross_page_edges: bool,
        collection_mode: str = "bounded",
        collection_limit: int | None = None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, dict[str, int], dict[str, int]]:
        """Assemble one overview graph page (or the whole graph when
        limit covers every memory) from the domain services.

        This is the pre-existing assembly, extracted so the default
        paginated response and the opt-in compact projection share one
        implementation, carrying the estate-pin behaviour: every
        project-owned collection is scoped by ``scoped_project_id``
        and bounded per type at ``collection_limit`` (or collected in
        full when ``collection_mode`` is "unbounded"), with full
        filtered totals reported alongside the returned counts.
        Returns (nodes, edges, total_memory_count, collection_totals,
        collection_returned).
        """
        if collection_limit is None:
            collection_limit = settings.GRAPH_COLLECTION_LIMIT
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_memory_ids = set()
        seen_edge_ids = set()
        seen_project_ids = set()
        seen_document_ids = set()
        seen_code_artifact_ids = set()
        seen_file_ids = set()
        seen_skill_ids = set()
        seen_plan_ids = set()
        seen_task_ids = set()
        memories = []  # Store for edge building

        # Per-type totals for the bounded-collection report in meta. Returned
        # counts stay in the existing *_count keys; totals here are the full
        # filtered counts, so truncated types are visible to the caller.
        collection_totals: dict[str, int] = {}
        collection_returned: dict[str, int] = {}

        async def _collect_page(fetch_page) -> tuple[list, int]:
            """Fetch one collection through its (items, total) page method.

            Bounded mode takes the first configured page. Unbounded mode
            pages with the configured bound as page size until the total
            is collected, preserving the previous full-result behaviour.
            """
            if collection_mode == "bounded":
                return await fetch_page(limit=collection_limit, offset=0)
            items: list = []
            offset = 0
            total = 0
            while True:
                batch, total = await fetch_page(limit=collection_limit, offset=offset)
                items.extend(batch)
                offset += len(batch)
                if len(items) >= total or not batch:
                    return items, total

        # Get memories with pagination
        total_memory_count = 0
        if include_memories:
            memories, total_memory_count = await mcp.memory_service.list_memories(
                user_id=user.id,
                limit=limit,
                offset=offset,
                project_ids=project_ids,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
                sort_by=sort_by,
                sort_order=sort_order,
            )

            collection_totals["memory"] = total_memory_count

            # Add memory nodes
            for memory in memories:
                seen_memory_ids.add(memory.id)
                nodes.append({
                    "id": f"memory_{memory.id}",
                    "type": "memory",
                    "label": memory.title,
                    "data": {
                        "id": memory.id,
                        "title": memory.title,
                        "importance": memory.importance,
                        "tags": memory.tags,
                        "created_at": memory.created_at.isoformat() if memory.created_at else None,
                        "updated_at": memory.updated_at.isoformat() if memory.updated_at else None,
                        "is_obsolete": memory.is_obsolete,
                        "obsolete_reason": memory.obsolete_reason,
                        "obsoleted_at": memory.obsoleted_at.isoformat() if memory.obsoleted_at else None,
                        "superseded_by": memory.superseded_by,
                        "project_ids": list(memory.project_ids or []),
                    },
                })

            # Add edges for memory links.
            #
            # Default (cross_page_edges=false) keeps the original page-scoped rule:
            # an edge is emitted only when both endpoints are on this page, so every
            # edge endpoint is a node in the same response. That is what clients
            # written against earlier versions expect.
            #
            # With cross_page_edges=true the rule widens to the filtered memory set:
            # a link is emitted when either endpoint is on this page. The repository
            # applies the same ownership, obsolete and project predicates as the
            # memory query, so an edge always points at a memory the client will see
            # while paging. Consequence: an edge can reference a node on another page,
            # and the same edge can appear on more than one page. Clients dedupe by
            # edge id.
            if cross_page_edges and seen_memory_ids:
                memory_links = await mcp.memory_service.get_memory_links_incident_to(
                    user_id=user.id,
                    memory_ids=sorted(seen_memory_ids),
                    project_ids=project_ids,
                    include_obsolete=include_obsolete,
                    obsolete_only=obsolete_only,
                )
                for source_id, target_id in memory_links:
                    low, high = sorted((source_id, target_id))
                    edge_id = f"memory_{low}_memory_{high}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"memory_{low}",
                            "target": f"memory_{high}",
                            "type": "memory_link",
                        })
            else:
                for memory in memories:
                    for linked_id in memory.linked_memory_ids:
                        if linked_id in seen_memory_ids:
                            edge_id = f"memory_{min(memory.id, linked_id)}_memory_{max(memory.id, linked_id)}"
                            if edge_id not in seen_edge_ids:
                                seen_edge_ids.add(edge_id)
                                edges.append({
                                    "id": edge_id,
                                    "source": f"memory_{memory.id}",
                                    "target": f"memory_{linked_id}",
                                    "type": "memory_link",
                                })

        # Add entity nodes and edges if requested
        seen_entity_ids = set()
        if include_entities:
            entities, entity_total = await _collect_page(
                lambda limit, offset: mcp.entity_service.list_entities(
                    user_id=user.id, limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["entity"] = entity_total
            collection_returned["entity"] = len(entities)

            for entity in entities:
                seen_entity_ids.add(entity.id)
                nodes.append({
                    "id": f"entity_{entity.id}",
                    "type": "entity",
                    "label": entity.name,
                    "data": {
                        "id": entity.id,
                        "name": entity.name,
                        "entity_type": entity.entity_type,
                        "created_at": entity.created_at.isoformat() if entity.created_at else None,
                        "project_ids": list(entity.project_ids or []),
                    },
                })

            # Add entity-relationship edges (with deduplication for bidirectional display)
            entity_relationships = await mcp.entity_service.get_all_entity_relationships(
                user_id=user.id,
            )

            for rel in entity_relationships:
                # Only add edge if both entities are in result set
                if rel.source_entity_id in seen_entity_ids and rel.target_entity_id in seen_entity_ids:
                    # Canonical edge ID for deduplication (bidirectional visualization)
                    min_id = min(rel.source_entity_id, rel.target_entity_id)
                    max_id = max(rel.source_entity_id, rel.target_entity_id)
                    edge_id = f"entity_{min_id}_entity_{max_id}"

                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"entity_{rel.source_entity_id}",
                            "target": f"entity_{rel.target_entity_id}",
                            "type": "entity_relationship",
                            "data": {
                                "relationship_type": rel.relationship_type,
                                "strength": rel.strength,
                                "confidence": rel.confidence,
                                "metadata": rel.metadata,
                            },
                        })

            # Add entity-memory edges
            entity_memory_links = await mcp.entity_service.get_all_entity_memory_links(
                user_id=user.id,
            )

            for entity_id, mem_id in entity_memory_links:
                # Only add edge if both entity and memory are in result set
                if entity_id in seen_entity_ids and mem_id in seen_memory_ids:
                    # Entity always first for consistent edge ID format
                    edge_id = f"entity_{entity_id}_memory_{mem_id}"

                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"entity_{entity_id}",
                            "target": f"memory_{mem_id}",
                            "type": "entity_memory",
                        })

        # Add project nodes
        projects = []
        if include_projects:
            projects, project_total = await _collect_page(
                lambda limit, offset: mcp.project_service.list_projects_page(
                    user_id=user.id, limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["project"] = project_total
            collection_returned["project"] = len(projects)

            for project in projects:
                seen_project_ids.add(project.id)
                nodes.append({
                    "id": f"project_{project.id}",
                    "type": "project",
                    "label": project.name,
                    "data": {
                        "id": project.id,
                        "name": project.name,
                        "project_type": project.project_type.value if hasattr(project.project_type, "value") else project.project_type,
                        "status": project.status.value if hasattr(project.status, "value") else project.status,
                        "created_at": project.created_at.isoformat() if project.created_at else None,
                    },
                })

        # Add document nodes
        documents = []
        if include_documents:
            documents, document_total = await _collect_page(
                lambda limit, offset: mcp.document_service.list_documents_page(
                    user_id=user.id, project_id=scoped_project_id,
                    limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["document"] = document_total
            collection_returned["document"] = len(documents)

            for document in documents:
                seen_document_ids.add(document.id)
                nodes.append({
                    "id": f"document_{document.id}",
                    "type": "document",
                    "label": document.title,
                    "data": {
                        "id": document.id,
                        "title": document.title,
                        "description": document.description,
                        "document_type": document.document_type,
                        "tags": document.tags,
                        "created_at": document.created_at.isoformat() if document.created_at else None,
                        "project_id": document.project_id,
                    },
                })

        # Add code artifact nodes
        code_artifacts = []
        if include_code_artifacts:
            code_artifacts, artifact_total = await _collect_page(
                lambda limit, offset: mcp.code_artifact_service.list_code_artifacts_page(
                    user_id=user.id, project_id=scoped_project_id,
                    limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["code_artifact"] = artifact_total
            collection_returned["code_artifact"] = len(code_artifacts)

            for artifact in code_artifacts:
                seen_code_artifact_ids.add(artifact.id)
                nodes.append({
                    "id": f"code_artifact_{artifact.id}",
                    "type": "code_artifact",
                    "label": artifact.title,
                    "data": {
                        "id": artifact.id,
                        "title": artifact.title,
                        "description": artifact.description,
                        "language": artifact.language,
                        "tags": artifact.tags,
                        "created_at": artifact.created_at.isoformat() if artifact.created_at else None,
                        "project_id": artifact.project_id,
                    },
                })

        # Add file nodes
        files = []
        if include_files and getattr(mcp, "file_service", None):
            files, file_total = await _collect_page(
                lambda limit, offset: mcp.file_service.list_files_page(
                    user_id=user.id, project_id=scoped_project_id,
                    limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["file"] = file_total
            collection_returned["file"] = len(files)

            for file_summary in files:
                seen_file_ids.add(file_summary.id)
                nodes.append({
                    "id": f"file_{file_summary.id}",
                    "type": "file",
                    "label": file_summary.filename,
                    "data": {
                        "id": file_summary.id,
                        "filename": file_summary.filename,
                        "description": file_summary.description,
                        "mime_type": file_summary.mime_type,
                        "size_bytes": file_summary.size_bytes,
                        "tags": file_summary.tags,
                        "project_id": file_summary.project_id,
                        "created_at": file_summary.created_at.isoformat() if file_summary.created_at else None,
                    },
                })

        # Add skill nodes
        skills = []
        if include_skills and getattr(mcp, "skill_service", None):
            skills, skill_total = await _collect_page(
                lambda limit, offset: mcp.skill_service.list_skills_page(
                    user_id=user.id, project_id=scoped_project_id,
                    limit=limit, offset=offset, internal=True,
                ),
            )
            collection_totals["skill"] = skill_total
            collection_returned["skill"] = len(skills)

            for skill_summary in skills:
                seen_skill_ids.add(skill_summary.id)
                nodes.append({
                    "id": f"skill_{skill_summary.id}",
                    "type": "skill",
                    "label": skill_summary.name,
                    "data": {
                        "id": skill_summary.id,
                        "name": skill_summary.name,
                        "description": skill_summary.description,
                        "tags": skill_summary.tags,
                        "importance": skill_summary.importance,
                        "project_id": skill_summary.project_id,
                        "created_at": skill_summary.created_at.isoformat() if skill_summary.created_at else None,
                    },
                })

        # Add plan nodes
        plans = []
        if include_plans and getattr(mcp, "plan_service", None):
            plans, plan_total = await _collect_page(
                lambda limit, offset: mcp.plan_service.list_plans_page(
                    user_id=user.id, project_id=scoped_project_id,
                    limit=limit, offset=offset,
                ),
            )
            collection_totals["plan"] = plan_total
            collection_returned["plan"] = len(plans)
            for plan_summary in plans:
                seen_plan_ids.add(plan_summary.id)
                nodes.append({
                    "id": f"plan_{plan_summary.id}",
                    "type": "plan",
                    "label": plan_summary.title,
                    "data": {
                        "id": plan_summary.id,
                        "title": plan_summary.title,
                        "status": plan_summary.status.value if hasattr(plan_summary.status, "value") else plan_summary.status,
                        "project_id": plan_summary.project_id,
                        "task_count": plan_summary.task_count,
                        "created_at": plan_summary.created_at.isoformat() if plan_summary.created_at else None,
                        "updated_at": plan_summary.updated_at.isoformat() if plan_summary.updated_at else None,
                    },
                })

        # Add task nodes
        tasks = []
        if include_tasks and getattr(mcp, "task_service", None):
            # Scope tasks to the returned plans when plans are requested. With a
            # project filter but no plan nodes, derive the plan ids for that
            # project instead, so tasks stay project-scoped either way. When
            # the bounded plan page was truncated, derive every in-scope plan
            # id so the reported task total is the true filtered total, not
            # just the tasks inside the returned plan page.
            if include_plans:
                plans_truncated = (
                    collection_mode == "bounded"
                    and collection_totals.get("plan", len(plans)) > len(plans)
                )
                if plans_truncated and getattr(mcp, "plan_service", None):
                    all_plans = await mcp.plan_service.list_plans(
                        user_id=user.id, project_id=scoped_project_id,
                    )
                    task_filter = sorted(plan.id for plan in all_plans)
                else:
                    task_filter = sorted(seen_plan_ids)
            elif scoped_project_id is not None:
                project_plans = await mcp.plan_service.list_plans(
                    user_id=user.id, project_id=scoped_project_id,
                )
                task_filter = sorted(plan.id for plan in project_plans)
            else:
                task_filter = None
            all_tasks = await mcp.task_service.list_tasks_for_user(
                user_id=user.id, plan_ids=task_filter,
            )
            # No multi-plan page method exists; the scoped set is fetched
            # server-side and the configured bound applies to the response,
            # with the full scoped count reported in meta totals.
            collection_totals["task"] = len(all_tasks)
            tasks = (
                all_tasks[:collection_limit]
                if collection_mode == "bounded" else all_tasks
            )
            collection_returned["task"] = len(tasks)
            for task_summary in tasks:
                seen_task_ids.add(task_summary.id)
                nodes.append({
                    "id": f"task_{task_summary.id}",
                    "type": "task",
                    "label": task_summary.title,
                    "data": {
                        "id": task_summary.id,
                        "title": task_summary.title,
                        "plan_id": task_summary.plan_id,
                        "state": task_summary.state.value if hasattr(task_summary.state, "value") else task_summary.state,
                        "priority": task_summary.priority.value if hasattr(task_summary.priority, "value") else task_summary.priority,
                        "assigned_agent": task_summary.assigned_agent,
                        "criteria_met": task_summary.criteria_met,
                        "criteria_total": task_summary.criteria_total,
                        "blocked": task_summary.blocked,
                        "created_at": task_summary.created_at.isoformat() if task_summary.created_at else None,
                        "updated_at": task_summary.updated_at.isoformat() if task_summary.updated_at else None,
                    },
                })

        # Add memory-project edges (from memory.project_ids)
        if include_memories and include_projects:
            for memory in memories:
                for proj_id in (memory.project_ids or []):
                    if proj_id in seen_project_ids:
                        edge_id = f"memory_{memory.id}_project_{proj_id}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"project_{proj_id}",
                                "type": "memory_project",
                            })

        # Add document-project edges (from document.project_id)
        if include_documents and include_projects:
            for document in documents:
                if document.project_id and document.project_id in seen_project_ids:
                    edge_id = f"document_{document.id}_project_{document.project_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"document_{document.id}",
                            "target": f"project_{document.project_id}",
                            "type": "document_project",
                        })

        # Add code_artifact-project edges (from artifact.project_id)
        if include_code_artifacts and include_projects:
            for artifact in code_artifacts:
                if artifact.project_id and artifact.project_id in seen_project_ids:
                    edge_id = f"code_artifact_{artifact.id}_project_{artifact.project_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"code_artifact_{artifact.id}",
                            "target": f"project_{artifact.project_id}",
                            "type": "code_artifact_project",
                        })

        # Add entity-project edges (from entity_project_association)
        if include_entities and include_projects:
            entity_project_links = await mcp.entity_service.get_all_entity_project_links(
                user_id=user.id,
            )
            for entity_id, proj_id in entity_project_links:
                if entity_id in seen_entity_ids and proj_id in seen_project_ids:
                    edge_id = f"entity_{entity_id}_project_{proj_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"entity_{entity_id}",
                            "target": f"project_{proj_id}",
                            "type": "entity_project",
                        })

        # Add memory-document edges (from memory.document_ids)
        if include_memories and include_documents:
            for memory in memories:
                for doc_id in (memory.document_ids or []):
                    if doc_id in seen_document_ids:
                        edge_id = f"memory_{memory.id}_document_{doc_id}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"document_{doc_id}",
                                "type": "memory_document",
                            })

        # Add memory-code_artifact edges (from memory.code_artifact_ids)
        if include_memories and include_code_artifacts:
            for memory in memories:
                for artifact_id in (memory.code_artifact_ids or []):
                    if artifact_id in seen_code_artifact_ids:
                        edge_id = f"memory_{memory.id}_code_artifact_{artifact_id}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"code_artifact_{artifact_id}",
                                "type": "memory_code_artifact",
                            })

        # Add memory-file edges (from memory.file_ids)
        if include_memories and include_files:
            for memory in memories:
                for fid in (memory.file_ids or []):
                    if fid in seen_file_ids:
                        edge_id = f"memory_{memory.id}_file_{fid}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"file_{fid}",
                                "type": "memory_file",
                            })

        # Add file-project edges (from file.project_id)
        if include_files and include_projects:
            for file_summary in files:
                if file_summary.project_id and file_summary.project_id in seen_project_ids:
                    edge_id = f"file_{file_summary.id}_project_{file_summary.project_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"file_{file_summary.id}",
                            "target": f"project_{file_summary.project_id}",
                            "type": "file_project",
                        })

        # Add entity-file edges (from entity_file_association)
        if include_entities and include_files:
            entity_file_links = await mcp.entity_service.get_all_entity_file_links(
                user_id=user.id,
            )
            for entity_id, fid in entity_file_links:
                if entity_id in seen_entity_ids and fid in seen_file_ids:
                    edge_id = f"entity_{entity_id}_file_{fid}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"entity_{entity_id}",
                            "target": f"file_{fid}",
                            "type": "entity_file",
                        })

        # Add memory-skill edges (from memory.skill_ids)
        if include_memories and include_skills:
            for memory in memories:
                for sid in (memory.skill_ids or []):
                    if sid in seen_skill_ids:
                        edge_id = f"memory_{memory.id}_skill_{sid}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"skill_{sid}",
                                "type": "memory_skill",
                            })

        # Add skill-project edges (from skill.project_id)
        if include_skills and include_projects:
            for skill_summary in skills:
                if skill_summary.project_id and skill_summary.project_id in seen_project_ids:
                    edge_id = f"skill_{skill_summary.id}_project_{skill_summary.project_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"skill_{skill_summary.id}",
                            "target": f"project_{skill_summary.project_id}",
                            "type": "skill_project",
                        })

        # Add skill-file edges (from skill_file_association)
        if include_skills and include_files and getattr(mcp, "skill_service", None):
            skill_file_links = await mcp.skill_service.get_all_skill_file_links(
                user_id=user.id,
            )
            for skill_id, fid in skill_file_links:
                if skill_id in seen_skill_ids and fid in seen_file_ids:
                    edge_id = f"skill_{skill_id}_file_{fid}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"skill_{skill_id}",
                            "target": f"file_{fid}",
                            "type": "skill_file",
                        })

        # Add skill-code_artifact edges (from skill_code_artifact_association)
        if include_skills and include_code_artifacts and getattr(mcp, "skill_service", None):
            skill_artifact_links = await mcp.skill_service.get_all_skill_code_artifact_links(
                user_id=user.id,
            )
            for skill_id, artifact_id in skill_artifact_links:
                if skill_id in seen_skill_ids and artifact_id in seen_code_artifact_ids:
                    edge_id = f"skill_{skill_id}_code_artifact_{artifact_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"skill_{skill_id}",
                            "target": f"code_artifact_{artifact_id}",
                            "type": "skill_code_artifact",
                        })

        # Add skill-document edges (from skill_document_association)
        if include_skills and include_documents and getattr(mcp, "skill_service", None):
            skill_doc_links = await mcp.skill_service.get_all_skill_document_links(
                user_id=user.id,
            )
            for skill_id, doc_id in skill_doc_links:
                if skill_id in seen_skill_ids and doc_id in seen_document_ids:
                    edge_id = f"skill_{skill_id}_document_{doc_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"skill_{skill_id}",
                            "target": f"document_{doc_id}",
                            "type": "skill_document",
                        })

        # Add plan-project edges (from plan.project_id)
        if include_plans and include_projects:
            for plan_summary in plans:
                if plan_summary.project_id and plan_summary.project_id in seen_project_ids:
                    edge_id = f"plan_{plan_summary.id}_project_{plan_summary.project_id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"plan_{plan_summary.id}",
                            "target": f"project_{plan_summary.project_id}",
                            "type": "plan_project",
                        })

        # Add plan-task edges (from task.plan_id)
        if include_plans and include_tasks:
            for task_summary in tasks:
                if task_summary.plan_id in seen_plan_ids and task_summary.id in seen_task_ids:
                    edge_id = f"plan_{task_summary.plan_id}_task_{task_summary.id}"
                    if edge_id not in seen_edge_ids:
                        seen_edge_ids.add(edge_id)
                        edges.append({
                            "id": edge_id,
                            "source": f"plan_{task_summary.plan_id}",
                            "target": f"task_{task_summary.id}",
                            "type": "plan_task",
                        })
        return nodes, edges, total_memory_count, collection_totals, collection_returned


    async def _assemble_compact_graph_page(
        user,
        *,
        include_memories: bool,
        include_entities: bool,
        include_projects: bool,
        include_documents: bool,
        include_code_artifacts: bool,
        include_files: bool,
        include_skills: bool,
        include_plans: bool,
        include_tasks: bool,
        project_ids: list[int] | None,
        scoped_project_id: int | None,
        sort_by: str,
        sort_order: str,
        collection_mode: str = "bounded",
        collection_limit: int | None = None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, dict[str, int], dict[str, int]]:
        """Assemble the whole graph from narrow projection rows.

        Compact-only path: every collection is selected through
        ``list_graph_entries`` (identity, label and the few shipped
        attributes, with the user predicate in the query), so no
        complete domain objects are hydrated for fields the compact
        payload discards. Node and edge sets, ordering, dedupe and
        scoping mirror ``_assemble_graph_page`` with
        ``cross_page_edges=True`` exactly; only the selected columns
        differ. Project-owned collections are scoped by
        ``scoped_project_id`` and bounded per type at
        ``collection_limit`` exactly as in ``_assemble_graph_page``,
        with full filtered totals reported alongside returned counts.
        Returns (nodes, edges, total_memory_count, collection_totals,
        collection_returned) with nodes already in compact shape.
        """
        if collection_limit is None:
            collection_limit = settings.GRAPH_COLLECTION_LIMIT
        collection_totals: dict[str, int] = {}
        collection_returned: dict[str, int] = {}

        async def _collect_entries(fetch_page):
            if collection_mode == "bounded":
                return await fetch_page(limit=collection_limit, offset=0)
            items: list = []
            offset = 0
            total = 0
            while True:
                batch, total = await fetch_page(limit=collection_limit, offset=offset)
                items.extend(batch)
                offset += len(batch)
                if len(items) >= total or not batch:
                    return items, total
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_edge_ids: set[str] = set()
        seen_memory_ids: set[int] = set()
        seen_project_ids: set[int] = set()
        seen_document_ids: set[int] = set()
        seen_code_artifact_ids: set[int] = set()
        seen_file_ids: set[int] = set()
        seen_skill_ids: set[int] = set()
        seen_plan_ids: set[int] = set()
        seen_task_ids: set[int] = set()
        seen_entity_ids: set[int] = set()

        def _add_edge(edge: dict[str, Any]) -> None:
            if edge["id"] not in seen_edge_ids:
                seen_edge_ids.add(edge["id"])
                edges.append(edge)

        memory_entries = []
        total_memory_count = 0
        if include_memories:
            memory_entries, total_memory_count = await mcp.memory_service.list_graph_entries(
                user_id=user.id,
                project_ids=project_ids,
                sort_by=sort_by,
                sort_order=sort_order,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
            collection_totals["memory"] = total_memory_count
            for entry in memory_entries:
                seen_memory_ids.add(entry.id)
                data: dict[str, Any] = {}
                if entry.importance is not None:
                    data["importance"] = entry.importance
                data["is_obsolete"] = entry.is_obsolete
                data["project_ids"] = entry.project_ids
                if entry.obsolete_reason is not None:
                    data["obsolete_reason"] = entry.obsolete_reason
                if entry.obsoleted_at is not None:
                    data["obsoleted_at"] = entry.obsoleted_at.isoformat()
                if entry.superseded_by is not None:
                    data["superseded_by"] = entry.superseded_by
                if entry.updated_at is not None:
                    data["updated_at"] = entry.updated_at.isoformat()
                nodes.append({
                    "id": f"memory_{entry.id}",
                    "type": "memory",
                    "label": entry.label,
                    "data": data,
                })
            if seen_memory_ids:
                memory_links = await mcp.memory_service.get_memory_links_incident_to(
                    user_id=user.id,
                    memory_ids=sorted(seen_memory_ids),
                    project_ids=project_ids,
                    include_obsolete=include_obsolete,
                    obsolete_only=obsolete_only,
                )
                for source_id, target_id in memory_links:
                    low, high = sorted((source_id, target_id))
                    _add_edge({
                        "id": f"memory_{low}_memory_{high}",
                        "source": f"memory_{low}",
                        "target": f"memory_{high}",
                        "type": "memory_link",
                    })

        if include_entities:
            entity_entries, entity_total = await _collect_entries(
                lambda limit, offset: mcp.entity_service.list_graph_entries(user_id=user.id, limit=limit, offset=offset),
            )
            collection_totals["entity"] = entity_total
            collection_returned["entity"] = len(entity_entries)
            for entry in entity_entries:
                seen_entity_ids.add(entry.id)
                nodes.append({
                    "id": f"entity_{entry.id}",
                    "type": "entity",
                    "label": entry.label,
                    "data": {"project_ids": entry.project_ids},
                })
            entity_relationships = await mcp.entity_service.get_all_entity_relationships(
                user_id=user.id,
            )
            for rel in entity_relationships:
                if rel.source_entity_id in seen_entity_ids and rel.target_entity_id in seen_entity_ids:
                    min_id = min(rel.source_entity_id, rel.target_entity_id)
                    max_id = max(rel.source_entity_id, rel.target_entity_id)
                    _add_edge({
                        "id": f"entity_{min_id}_entity_{max_id}",
                        "source": f"entity_{rel.source_entity_id}",
                        "target": f"entity_{rel.target_entity_id}",
                        "type": "entity_relationship",
                        "data": {
                            "relationship_type": rel.relationship_type,
                            "strength": rel.strength,
                            "confidence": rel.confidence,
                            "metadata": rel.metadata,
                        },
                    })
            entity_memory_links = await mcp.entity_service.get_all_entity_memory_links(
                user_id=user.id,
            )
            for entity_id, mem_id in entity_memory_links:
                if entity_id in seen_entity_ids and mem_id in seen_memory_ids:
                    _add_edge({
                        "id": f"entity_{entity_id}_memory_{mem_id}",
                        "source": f"entity_{entity_id}",
                        "target": f"memory_{mem_id}",
                        "type": "entity_memory",
                    })

        project_entries = []
        if include_projects:
            project_entries, project_total = await _collect_entries(
                lambda limit, offset: mcp.project_service.list_graph_entries(user_id=user.id, limit=limit, offset=offset),
            )
            collection_totals["project"] = project_total
            collection_returned["project"] = len(project_entries)
            for entry in project_entries:
                seen_project_ids.add(entry.id)
                nodes.append({
                    "id": f"project_{entry.id}",
                    "type": "project",
                    "label": entry.label,
                    "data": {},
                })

        document_entries = []
        if include_documents:
            document_entries, document_total = await _collect_entries(
                lambda limit, offset: mcp.document_service.list_graph_entries(user_id=user.id, project_id=scoped_project_id, limit=limit, offset=offset),
            )
            collection_totals["document"] = document_total
            collection_returned["document"] = len(document_entries)
            for entry in document_entries:
                seen_document_ids.add(entry.id)
                nodes.append({
                    "id": f"document_{entry.id}",
                    "type": "document",
                    "label": entry.label,
                    "data": {"project_id": entry.project_id} if entry.project_id is not None else {},
                })

        code_artifact_entries = []
        if include_code_artifacts:
            code_artifact_entries, code_artifact_total = await _collect_entries(
                lambda limit, offset: mcp.code_artifact_service.list_graph_entries(user_id=user.id, project_id=scoped_project_id, limit=limit, offset=offset),
            )
            collection_totals["code_artifact"] = code_artifact_total
            collection_returned["code_artifact"] = len(code_artifact_entries)
            for entry in code_artifact_entries:
                seen_code_artifact_ids.add(entry.id)
                nodes.append({
                    "id": f"code_artifact_{entry.id}",
                    "type": "code_artifact",
                    "label": entry.label,
                    "data": {"project_id": entry.project_id} if entry.project_id is not None else {},
                })

        file_entries = []
        if include_files and getattr(mcp, "file_service", None):
            file_entries, file_total = await _collect_entries(
                lambda limit, offset: mcp.file_service.list_graph_entries(user_id=user.id, project_id=scoped_project_id, limit=limit, offset=offset),
            )
            collection_totals["file"] = file_total
            collection_returned["file"] = len(file_entries)
            for entry in file_entries:
                seen_file_ids.add(entry.id)
                nodes.append({
                    "id": f"file_{entry.id}",
                    "type": "file",
                    "label": entry.label,
                    "data": {"project_id": entry.project_id} if entry.project_id is not None else {},
                })

        skill_entries = []
        if include_skills and getattr(mcp, "skill_service", None):
            skill_entries, skill_total = await _collect_entries(
                lambda limit, offset: mcp.skill_service.list_graph_entries(user_id=user.id, project_id=scoped_project_id, limit=limit, offset=offset),
            )
            collection_totals["skill"] = skill_total
            collection_returned["skill"] = len(skill_entries)
            for entry in skill_entries:
                seen_skill_ids.add(entry.id)
                skill_data: dict[str, Any] = {}
                if entry.importance is not None:
                    skill_data["importance"] = entry.importance
                if entry.project_id is not None:
                    skill_data["project_id"] = entry.project_id
                nodes.append({
                    "id": f"skill_{entry.id}",
                    "type": "skill",
                    "label": entry.label,
                    "data": skill_data,
                })

        plan_entries = []
        if include_plans and getattr(mcp, "plan_service", None):
            plan_entries, plan_total = await _collect_entries(
                lambda limit, offset: mcp.plan_service.list_graph_entries(user_id=user.id, project_id=scoped_project_id, limit=limit, offset=offset),
            )
            collection_totals["plan"] = plan_total
            collection_returned["plan"] = len(plan_entries)
            for entry in plan_entries:
                seen_plan_ids.add(entry.id)
                nodes.append({
                    "id": f"plan_{entry.id}",
                    "type": "plan",
                    "label": entry.label,
                    "data": {"project_id": entry.project_id} if entry.project_id is not None else {},
                })

        task_entries = []
        if include_tasks and getattr(mcp, "task_service", None):
            if include_plans:
                plans_truncated = (
                    collection_mode == "bounded"
                    and collection_totals.get("plan", len(plan_entries)) > len(plan_entries)
                )
                if plans_truncated:
                    all_plan_entries, _plan_total = await mcp.plan_service.list_graph_entries(
                        user_id=user.id, project_id=scoped_project_id,
                    )
                    task_filter = sorted(e.id for e in all_plan_entries)
                else:
                    task_filter = sorted(seen_plan_ids)
            elif scoped_project_id is not None:
                project_plans, _plan_total = await mcp.plan_service.list_graph_entries(
                    user_id=user.id, project_id=scoped_project_id,
                )
                task_filter = sorted(e.id for e in project_plans)
            else:
                task_filter = None
            all_task_entries, task_total = await mcp.task_service.list_graph_entries(
                user_id=user.id, plan_ids=task_filter,
            )
            collection_totals["task"] = task_total
            task_entries = (
                all_task_entries[:collection_limit]
                if collection_mode == "bounded" else all_task_entries
            )
            collection_returned["task"] = len(task_entries)
            for entry in task_entries:
                seen_task_ids.add(entry.id)
                nodes.append({
                    "id": f"task_{entry.id}",
                    "type": "task",
                    "label": entry.label,
                    "data": {"plan_id": entry.plan_id} if entry.plan_id is not None else {},
                })

        if include_memories and include_projects:
            for entry in memory_entries:
                for proj_id in entry.project_ids:
                    if proj_id in seen_project_ids:
                        _add_edge({
                            "id": f"memory_{entry.id}_project_{proj_id}",
                            "source": f"memory_{entry.id}",
                            "target": f"project_{proj_id}",
                            "type": "memory_project",
                        })
        if include_documents and include_projects:
            for entry in document_entries:
                if entry.project_id and entry.project_id in seen_project_ids:
                    _add_edge({
                        "id": f"document_{entry.id}_project_{entry.project_id}",
                        "source": f"document_{entry.id}",
                        "target": f"project_{entry.project_id}",
                        "type": "document_project",
                    })
        if include_code_artifacts and include_projects:
            for entry in code_artifact_entries:
                if entry.project_id and entry.project_id in seen_project_ids:
                    _add_edge({
                        "id": f"code_artifact_{entry.id}_project_{entry.project_id}",
                        "source": f"code_artifact_{entry.id}",
                        "target": f"project_{entry.project_id}",
                        "type": "code_artifact_project",
                    })
        if include_entities and include_projects:
            entity_project_links = await mcp.entity_service.get_all_entity_project_links(
                user_id=user.id,
            )
            for entity_id, proj_id in entity_project_links:
                if entity_id in seen_entity_ids and proj_id in seen_project_ids:
                    _add_edge({
                        "id": f"entity_{entity_id}_project_{proj_id}",
                        "source": f"entity_{entity_id}",
                        "target": f"project_{proj_id}",
                        "type": "entity_project",
                    })
        if include_memories and include_documents:
            for entry in memory_entries:
                for doc_id in entry.document_ids:
                    if doc_id in seen_document_ids:
                        _add_edge({
                            "id": f"memory_{entry.id}_document_{doc_id}",
                            "source": f"memory_{entry.id}",
                            "target": f"document_{doc_id}",
                            "type": "memory_document",
                        })
        if include_memories and include_code_artifacts:
            for entry in memory_entries:
                for artifact_id in entry.code_artifact_ids:
                    if artifact_id in seen_code_artifact_ids:
                        _add_edge({
                            "id": f"memory_{entry.id}_code_artifact_{artifact_id}",
                            "source": f"memory_{entry.id}",
                            "target": f"code_artifact_{artifact_id}",
                            "type": "memory_code_artifact",
                        })
        if include_memories and include_files:
            for entry in memory_entries:
                for fid in entry.file_ids:
                    if fid in seen_file_ids:
                        _add_edge({
                            "id": f"memory_{entry.id}_file_{fid}",
                            "source": f"memory_{entry.id}",
                            "target": f"file_{fid}",
                            "type": "memory_file",
                        })
        if include_files and include_projects:
            for entry in file_entries:
                if entry.project_id and entry.project_id in seen_project_ids:
                    _add_edge({
                        "id": f"file_{entry.id}_project_{entry.project_id}",
                        "source": f"file_{entry.id}",
                        "target": f"project_{entry.project_id}",
                        "type": "file_project",
                    })
        if include_entities and include_files:
            entity_file_links = await mcp.entity_service.get_all_entity_file_links(
                user_id=user.id,
            )
            for entity_id, fid in entity_file_links:
                if entity_id in seen_entity_ids and fid in seen_file_ids:
                    _add_edge({
                        "id": f"entity_{entity_id}_file_{fid}",
                        "source": f"entity_{entity_id}",
                        "target": f"file_{fid}",
                        "type": "entity_file",
                    })
        if include_memories and include_skills:
            for entry in memory_entries:
                for sid in entry.skill_ids:
                    if sid in seen_skill_ids:
                        _add_edge({
                            "id": f"memory_{entry.id}_skill_{sid}",
                            "source": f"memory_{entry.id}",
                            "target": f"skill_{sid}",
                            "type": "memory_skill",
                        })
        if include_skills and include_projects:
            for entry in skill_entries:
                if entry.project_id and entry.project_id in seen_project_ids:
                    _add_edge({
                        "id": f"skill_{entry.id}_project_{entry.project_id}",
                        "source": f"skill_{entry.id}",
                        "target": f"project_{entry.project_id}",
                        "type": "skill_project",
                    })
        if include_skills and include_files and getattr(mcp, "skill_service", None):
            skill_file_links = await mcp.skill_service.get_all_skill_file_links(user_id=user.id)
            for skill_id, fid in skill_file_links:
                if skill_id in seen_skill_ids and fid in seen_file_ids:
                    _add_edge({
                        "id": f"skill_{skill_id}_file_{fid}",
                        "source": f"skill_{skill_id}",
                        "target": f"file_{fid}",
                        "type": "skill_file",
                    })
        if include_skills and include_code_artifacts and getattr(mcp, "skill_service", None):
            skill_artifact_links = await mcp.skill_service.get_all_skill_code_artifact_links(user_id=user.id)
            for skill_id, artifact_id in skill_artifact_links:
                if skill_id in seen_skill_ids and artifact_id in seen_code_artifact_ids:
                    _add_edge({
                        "id": f"skill_{skill_id}_code_artifact_{artifact_id}",
                        "source": f"skill_{skill_id}",
                        "target": f"code_artifact_{artifact_id}",
                        "type": "skill_code_artifact",
                    })
        if include_skills and include_documents and getattr(mcp, "skill_service", None):
            skill_doc_links = await mcp.skill_service.get_all_skill_document_links(user_id=user.id)
            for skill_id, doc_id in skill_doc_links:
                if skill_id in seen_skill_ids and doc_id in seen_document_ids:
                    _add_edge({
                        "id": f"skill_{skill_id}_document_{doc_id}",
                        "source": f"skill_{skill_id}",
                        "target": f"document_{doc_id}",
                        "type": "skill_document",
                    })
        if include_plans and include_projects:
            for entry in plan_entries:
                if entry.project_id and entry.project_id in seen_project_ids:
                    _add_edge({
                        "id": f"plan_{entry.id}_project_{entry.project_id}",
                        "source": f"plan_{entry.id}",
                        "target": f"project_{entry.project_id}",
                        "type": "plan_project",
                    })
        if include_plans and include_tasks:
            for entry in task_entries:
                if entry.plan_id in seen_plan_ids and entry.id in seen_task_ids:
                    _add_edge({
                        "id": f"plan_{entry.plan_id}_task_{entry.id}",
                        "source": f"plan_{entry.plan_id}",
                        "target": f"task_{entry.id}",
                        "type": "plan_task",
                    })
        return nodes, edges, total_memory_count, collection_totals, collection_returned

    @mcp.custom_route("/api/v1/graph", methods=["GET"])
    async def get_graph(request: Request) -> JSONResponse:
        """Get graph data for visualization.

        Returns nodes (memories, entities, projects, documents, code_artifacts) and edges.

        Query params:
            project_id: Filter to a specific project (optional). Scopes memories
                      and every project-owned collection: documents, code
                      artifacts, files, skills, plans and their tasks
            node_types: Comma-separated list of node types to include
                       (default: memory,entity,project,document,code_artifact)
            include_entities: Legacy param, deprecated in favor of node_types
            limit: Max memories to include (default 100, minimum 1, max configurable
                   via MAX_GRAPH_LIMIT setting / env var, defaults to 2000)
            offset: Number of memories to skip for pagination (default 0)
            sort_by: Sort field - created_at, updated_at, importance (default created_at)
            sort_order: Sort direction - asc, desc (default desc)
            unbounded: "true" returns every non-memory collection in full,
                       preserving the pre-bound behaviour. Default false caps
                       each non-memory collection at GRAPH_COLLECTION_LIMIT;
                       meta.collection_limits reports per-type totals, the
                       mode, and whether anything was truncated either way.
                       Applies to the compact projection too.
            obsolete: active (default), all, or obsolete only. Legacy
                      include_obsolete=true maps to all when obsolete
                      is absent.            projection: Opt-in "compact" returns one bounded whole-graph
                      response with slim node/edge payloads (see below);
                      any other value is rejected. Absent keeps the
                      paginated default response unchanged.
            max_nodes: Compact mode only. Bound on returned nodes
                       (default 10000, clamped to 100000). When the
                       graph exceeds it, nodes are sampled by degree
                       and type and meta.sampled is true with per-type
                       totals in meta.totals.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        params = request.query_params
        project_id_str = params.get("project_id")
        limit_str = params.get("limit", "100")
        offset_str = params.get("offset", "0")
        sort_by = params.get("sort_by", "created_at")
        sort_order = params.get("sort_order", "desc")
        # Opt-in only, matching the include_entities convention: anything other than
        # an explicit "true" keeps the page-scoped edge rule that shipped before.
        cross_page_edges = params.get("cross_page_edges", "false").lower() == "true"
        collection_mode = (
            "unbounded" if params.get("unbounded", "false").lower() == "true" else "bounded"
        )
        collection_limit = settings.GRAPH_COLLECTION_LIMIT
        # Obsolete filter: explicit param wins, legacy
        # include_obsolete=true maps to "all". Default stays active-only.
        obsolete_filter = params.get("obsolete")
        if obsolete_filter is not None and obsolete_filter not in ("active", "all", "obsolete"):
            return JSONResponse(
                {"error": f"Invalid obsolete: {obsolete_filter}. Valid values: active, all, obsolete"},
                status_code=400,
            )
        if obsolete_filter is None:
            obsolete_filter = (
                "all" if params.get("include_obsolete", "false").lower() == "true" else "active"
            )
        include_obsolete = obsolete_filter in ("all", "obsolete")
        obsolete_only = obsolete_filter == "obsolete"
        # Parse node_types parameter (new approach)
        available_types = _resolve_available_node_types()
        node_types_str = params.get("node_types")
        if node_types_str:
            # node_types takes precedence over include_entities
            requested_types = {t.strip() for t in node_types_str.split(",") if t.strip()}
            invalid_types = requested_types - ALL_NODE_TYPES
            if invalid_types:
                return JSONResponse(
                    {"error": f"Invalid node_types: {invalid_types}. Valid values: {', '.join(sorted(ALL_NODE_TYPES))}"},
                    status_code=400,
                )
            disabled_types = requested_types - available_types
            if disabled_types:
                disabled_flags = sorted({
                    FLAG_GATED_TYPES[t][1] for t in disabled_types if t in FLAG_GATED_TYPES
                })
                return JSONResponse(
                    {"error": f"Node type(s) {sorted(disabled_types)} are disabled. Enable {', '.join(disabled_flags)} to use."},
                    status_code=400,
                )
            include_memories = "memory" in requested_types
            include_entities = "entity" in requested_types
            include_projects = "project" in requested_types
            include_documents = "document" in requested_types
            include_code_artifacts = "code_artifact" in requested_types
            include_files = "file" in requested_types
            include_skills = "skill" in requested_types
            include_plans = "plan" in requested_types
            include_tasks = "task" in requested_types
        else:
            # Fallback to legacy include_entities param; default to ALL available types
            include_entities_str = params.get("include_entities", "true").lower()
            include_memories = True
            include_entities = include_entities_str == "true"
            include_projects = True
            include_documents = True
            include_code_artifacts = True
            include_files = "file" in available_types
            include_skills = "skill" in available_types
            include_plans = "plan" in available_types
            include_tasks = "task" in available_types

        # Validate limit parameter (cap at configurable MAX_GRAPH_LIMIT, see issue #23)
        try:
            limit = min(int(limit_str), settings.MAX_GRAPH_LIMIT)
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid limit: {limit_str}. Must be an integer."},
                status_code=400,
            )

        # Reject non-positive limits: SQLite reads LIMIT -1 as "no limit", so a
        # negative value would bypass MAX_GRAPH_LIMIT entirely.
        if limit < 1:
            return JSONResponse(
                {"error": "limit must be at least 1"},
                status_code=400,
            )

        # Validate offset parameter
        try:
            offset = int(offset_str)
            if offset < 0:
                return JSONResponse(
                    {"error": "offset must be non-negative"},
                    status_code=400,
                )
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid offset: {offset_str}. Must be an integer."},
                status_code=400,
            )

        # Validate sort_by parameter
        VALID_SORT_BY = {"created_at", "updated_at", "importance"}
        if sort_by not in VALID_SORT_BY:
            return JSONResponse(
                {"error": f"sort_by must be one of: {', '.join(sorted(VALID_SORT_BY))}"},
                status_code=400,
            )

        # Validate sort_order parameter
        VALID_SORT_ORDER = {"asc", "desc"}
        if sort_order not in VALID_SORT_ORDER:
            return JSONResponse(
                {"error": f"sort_order must be one of: {', '.join(sorted(VALID_SORT_ORDER))}"},
                status_code=400,
            )

        # Validate project_id parameter
        project_ids = None
        scoped_project_id = None
        if project_id_str:
            try:
                scoped_project_id = int(project_id_str)
                project_ids = [scoped_project_id]
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid project_id: {project_id_str}. Must be an integer."},
                    status_code=400,
                )

        # Opt-in compact projection: one bounded whole-graph response
        # instead of the paginated walk. Nothing changes unless the
        # caller asks for projection=compact explicitly.
        projection = params.get("projection")
        if projection is not None and projection != "compact":
            return JSONResponse(
                {"error": f"Invalid projection: {projection}. Valid values: compact"},
                status_code=400,
            )
        if projection == "compact":
            max_nodes_str = params.get("max_nodes", str(COMPACT_DEFAULT_MAX_NODES))
            try:
                max_nodes = int(max_nodes_str)
                if max_nodes < 1:
                    return JSONResponse(
                        {"error": "max_nodes must be at least 1"},
                        status_code=400,
                    )
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid max_nodes: {max_nodes_str}. Must be an integer."},
                    status_code=400,
                )
            max_nodes = min(max_nodes, COMPACT_MAX_NODES_CAP)
            all_nodes, all_edges, total_memory_count, collection_totals, collection_returned = await _assemble_compact_graph_page(
                user,
                include_memories=include_memories,
                include_entities=include_entities,
                include_projects=include_projects,
                include_documents=include_documents,
                include_code_artifacts=include_code_artifacts,
                include_files=include_files,
                include_skills=include_skills,
                include_plans=include_plans,
                include_tasks=include_tasks,
                project_ids=project_ids,
                scoped_project_id=scoped_project_id,
                sort_by=sort_by,
                sort_order=sort_order,
                collection_mode=collection_mode,
                collection_limit=collection_limit,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
            return JSONResponse(_compact_graph_response(
                all_nodes, all_edges, total_memory_count, max_nodes,
                collection_totals=collection_totals,
                collection_returned=collection_returned,
                collection_mode=collection_mode,
                collection_limit=collection_limit,
            ))

        nodes, edges, total_memory_count, collection_totals, collection_returned = await _assemble_graph_page(
            user,
            include_memories=include_memories,
            include_entities=include_entities,
            include_projects=include_projects,
            include_documents=include_documents,
            include_code_artifacts=include_code_artifacts,
            include_files=include_files,
            include_skills=include_skills,
            include_plans=include_plans,
            include_tasks=include_tasks,
            limit=limit,
            offset=offset,
            project_ids=project_ids,
            scoped_project_id=scoped_project_id,
            sort_by=sort_by,
            sort_order=sort_order,
            cross_page_edges=cross_page_edges,
            collection_mode=collection_mode,
            collection_limit=collection_limit,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )

        counts = _graph_meta_counts(nodes, edges)
        memory_count = counts["memory_count"]
        memory_link_count = counts["memory_link_count"]
        entity_relationship_count = counts["entity_relationship_count"]
        entity_memory_count = counts["entity_memory_count"]
        entity_project_count = counts["entity_project_count"]
        memory_project_count = counts["memory_project_count"]
        document_project_count = counts["document_project_count"]
        code_artifact_project_count = counts["code_artifact_project_count"]
        memory_document_count = counts["memory_document_count"]
        memory_code_artifact_count = counts["memory_code_artifact_count"]
        memory_file_count = counts["memory_file_count"]
        file_project_count = counts["file_project_count"]
        entity_file_count = counts["entity_file_count"]
        memory_skill_count = counts["memory_skill_count"]
        skill_project_count = counts["skill_project_count"]
        skill_file_count = counts["skill_file_count"]
        skill_code_artifact_count = counts["skill_code_artifact_count"]
        skill_document_count = counts["skill_document_count"]
        plan_project_count = counts["plan_project_count"]
        plan_task_count = counts["plan_task_count"]

        truncated_types = sorted(
            node_type
            for node_type, total in collection_totals.items()
            if node_type != "memory"
            and collection_returned.get(node_type, 0) < total        )

        return JSONResponse({
            "nodes": nodes,
            "edges": edges,
            "meta": {
                "memory_count": memory_count,
                "total_memory_count": total_memory_count,
                "offset": offset,
                "limit": limit,
                "has_more": offset + memory_count < total_memory_count,
                "entity_count": len([n for n in nodes if n["type"] == "entity"]),
                "project_count": len([n for n in nodes if n["type"] == "project"]),
                "document_count": len([n for n in nodes if n["type"] == "document"]),
                "code_artifact_count": len([n for n in nodes if n["type"] == "code_artifact"]),
                "file_count": len([n for n in nodes if n["type"] == "file"]),
                "skill_count": len([n for n in nodes if n["type"] == "skill"]),
                "edge_count": len(edges),
                "memory_link_count": memory_link_count,
                "entity_relationship_count": entity_relationship_count,
                "entity_memory_count": entity_memory_count,
                "entity_project_count": entity_project_count,
                "memory_project_count": memory_project_count,
                "document_project_count": document_project_count,
                "code_artifact_project_count": code_artifact_project_count,
                "memory_document_count": memory_document_count,
                "memory_code_artifact_count": memory_code_artifact_count,
                "memory_file_count": memory_file_count,
                "file_project_count": file_project_count,
                "entity_file_count": entity_file_count,
                "memory_skill_count": memory_skill_count,
                "skill_project_count": skill_project_count,
                "skill_file_count": skill_file_count,
                "skill_code_artifact_count": skill_code_artifact_count,
                "skill_document_count": skill_document_count,
                "plan_count": len([n for n in nodes if n["type"] == "plan"]),
                "task_count": len([n for n in nodes if n["type"] == "task"]),
                "plan_project_count": plan_project_count,
                "plan_task_count": plan_task_count,
                "collection_limits": {
                    "mode": collection_mode,
                    "limit_per_type": (
                        collection_limit if collection_mode == "bounded" else None
                    ),
                    "truncated": bool(truncated_types),
                    "truncated_types": truncated_types,
                    "totals": collection_totals,
                },
            },
        })

    @mcp.custom_route("/api/v1/graph/memory/{memory_id}", methods=["GET"])
    async def get_memory_subgraph(request: Request) -> JSONResponse:
        """Get subgraph centered on a specific memory.

        Returns the memory, its linked memories, and related entities.

        Query params:
            depth: Link traversal depth (1-3, default 1)
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        # Validate memory_id path parameter
        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        params = request.query_params
        depth_str = params.get("depth", "1")

        # Validate depth parameter
        try:
            depth = min(int(depth_str), 3)
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid depth: {depth_str}. Must be an integer."},
                status_code=400,
            )

        obsolete_parsed = _parse_obsolete_filter(params)
        if isinstance(obsolete_parsed, JSONResponse):
            return obsolete_parsed
        include_obsolete, obsolete_only = obsolete_parsed

        # Get center memory
        try:
            center_memory = await mcp.memory_service.get_memory(
                user_id=user.id,
                memory_id=memory_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_memory_ids = set()

        async def add_memory_node(memory, level: int):
            if memory.id in seen_memory_ids:
                return
            seen_memory_ids.add(memory.id)

            nodes.append({
                "id": f"memory_{memory.id}",
                "type": "memory",
                "label": memory.title,
                "level": level,
                "data": {
                    "id": memory.id,
                    "title": memory.title,
                    "importance": memory.importance,
                    "tags": memory.tags,
                    "created_at": memory.created_at.isoformat() if memory.created_at else None,
                    "updated_at": memory.updated_at.isoformat() if memory.updated_at else None,
                    "project_ids": list(memory.project_ids or []),
                    "is_obsolete": memory.is_obsolete,
                    "obsolete_reason": memory.obsolete_reason,
                    "obsoleted_at": memory.obsoleted_at.isoformat() if memory.obsoleted_at else None,
                    "superseded_by": memory.superseded_by,
                },
            })

            # Recurse for linked memories if within depth
            if level < depth:
                for linked_id in memory.linked_memory_ids:
                    if linked_id not in seen_memory_ids:
                        linked_memory = await mcp.memory_service.get_memory(
                            user_id=user.id,
                            memory_id=linked_id,
                        )
                        if linked_memory:
                            if obsolete_only and not linked_memory.is_obsolete:
                                continue
                            if not include_obsolete and linked_memory.is_obsolete:
                                continue
                            await add_memory_node(linked_memory, level + 1)

                            # Add edge
                            edge_id = f"memory_{min(memory.id, linked_id)}_memory_{max(memory.id, linked_id)}"
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory.id}",
                                "target": f"memory_{linked_id}",
                                "type": "memory_link",
                            })

        # Build subgraph starting from center
        await add_memory_node(center_memory, 0)

        # Add edges between already-seen memories
        seen_edge_ids = set()
        for memory_id_val in seen_memory_ids:
            memory = await mcp.memory_service.get_memory(
                user_id=user.id,
                memory_id=memory_id_val,
            )
            if memory:
                for linked_id in memory.linked_memory_ids:
                    if linked_id in seen_memory_ids:
                        edge_id = f"memory_{min(memory_id_val, linked_id)}_memory_{max(memory_id_val, linked_id)}"
                        if edge_id not in seen_edge_ids:
                            seen_edge_ids.add(edge_id)
                            edges.append({
                                "id": edge_id,
                                "source": f"memory_{memory_id_val}",
                                "target": f"memory_{linked_id}",
                                "type": "memory_link",
                            })

        # Add entities linked to memories in subgraph
        seen_entity_ids = set()
        entity_memory_links = await mcp.entity_service.get_all_entity_memory_links(
            user_id=user.id,
        )

        # Identify entities linked to subgraph memories
        relevant_entity_ids = set()
        for entity_id, mem_id in entity_memory_links:
            if mem_id in seen_memory_ids:
                relevant_entity_ids.add(entity_id)

        # Add entity nodes for relevant entities
        for entity_id in relevant_entity_ids:
            entity = await mcp.entity_service.get_entity(
                user_id=user.id,
                entity_id=entity_id,
            )
            if entity:
                seen_entity_ids.add(entity.id)
                nodes.append({
                    "id": f"entity_{entity.id}",
                    "type": "entity",
                    "label": entity.name,
                    "data": {
                        "id": entity.id,
                        "name": entity.name,
                        "entity_type": entity.entity_type.value if hasattr(entity.entity_type, "value") else entity.entity_type,
                        "created_at": entity.created_at.isoformat() if entity.created_at else None,
                    },
                })

        # Add entity-memory edges
        for entity_id, mem_id in entity_memory_links:
            if entity_id in seen_entity_ids and mem_id in seen_memory_ids:
                edge_id = f"entity_{entity_id}_memory_{mem_id}"
                if edge_id not in seen_edge_ids:
                    seen_edge_ids.add(edge_id)
                    edges.append({
                        "id": edge_id,
                        "source": f"entity_{entity_id}",
                        "target": f"memory_{mem_id}",
                        "type": "entity_memory",
                    })

        # Add entity-entity relationships for entities in subgraph
        entity_relationships = await mcp.entity_service.get_all_entity_relationships(
            user_id=user.id,
        )

        for rel in entity_relationships:
            if rel.source_entity_id in seen_entity_ids and rel.target_entity_id in seen_entity_ids:
                min_id = min(rel.source_entity_id, rel.target_entity_id)
                max_id = max(rel.source_entity_id, rel.target_entity_id)
                edge_id = f"entity_{min_id}_entity_{max_id}"

                if edge_id not in seen_edge_ids:
                    seen_edge_ids.add(edge_id)
                    edges.append({
                        "id": edge_id,
                        "source": f"entity_{rel.source_entity_id}",
                        "target": f"entity_{rel.target_entity_id}",
                        "type": "entity_relationship",
                        "data": {
                            "relationship_type": rel.relationship_type,
                            "strength": rel.strength,
                            "confidence": rel.confidence,
                            "metadata": rel.metadata,
                        },
                    })

        # Count by type
        memory_count = len([n for n in nodes if n["type"] == "memory"])
        entity_count = len([n for n in nodes if n["type"] == "entity"])
        memory_link_count = len([e for e in edges if e["type"] == "memory_link"])
        entity_relationship_count = len([e for e in edges if e["type"] == "entity_relationship"])
        entity_memory_count = len([e for e in edges if e["type"] == "entity_memory"])

        return JSONResponse({
            "nodes": nodes,
            "edges": edges,
            "center_memory_id": memory_id,
            "meta": {
                "memory_count": memory_count,
                "entity_count": entity_count,
                "edge_count": len(edges),
                "memory_link_count": memory_link_count,
                "entity_relationship_count": entity_relationship_count,
                "entity_memory_count": entity_memory_count,
                "depth": depth,
            },
        })

    @mcp.custom_route("/api/v1/graph/subgraph", methods=["GET"])
    async def get_subgraph(request: Request) -> JSONResponse:
        """Get subgraph centered on any node (memory or entity).

        Uses recursive CTE for efficient multi-hop traversal across all edge types.
        This is the recommended endpoint for graph visualization - replaces the
        older /graph/memory/{id} endpoint with better performance and entity support.

        Query params:
            node_id: Center node in format "memory_{id}", "entity_{id}", "project_{id}", "document_{id}", "code_artifact_{id}", "file_{id}", "skill_{id}", "plan_{id}", or "task_{id}" (required)
            depth: Traversal depth 1-3 (default 2)
            node_types: Comma-separated list of types to include (default: "memory,entity,project,document,code_artifact,file,skill,plan,task")
            max_nodes: Safety limit (default 200, max configurable via
                       MAX_GRAPH_LIMIT setting / env var, defaults to 2000)

        Returns:
            nodes: List with depth field on each node
            edges: All edges between returned nodes
            meta: Includes center_node_id and truncated flag
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        params = request.query_params

        # Validate required node_id parameter
        node_id = params.get("node_id")
        if not node_id:
            return JSONResponse(
                {"error": "Missing required parameter: node_id. Format: 'memory_{id}', 'entity_{id}', 'project_{id}', 'document_{id}', 'code_artifact_{id}', 'file_{id}', 'skill_{id}', 'plan_{id}', or 'task_{id}'"},
                status_code=400,
            )

        # Validate depth parameter
        depth_str = params.get("depth", "2")
        try:
            depth = int(depth_str)
            if depth < 1:
                return JSONResponse(
                    {"error": f"Invalid depth: {depth}. Must be at least 1."},
                    status_code=400,
                )
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid depth: {depth_str}. Must be an integer."},
                status_code=400,
            )

        # Parse node_types parameter — gated by feature flags
        available_types = _resolve_available_node_types()
        node_types_param = params.get("node_types")
        if node_types_param is None:
            # Default: every available type (silently omit disabled types)
            node_types = sorted(available_types)
        else:
            node_types = [t.strip() for t in node_types_param.split(",") if t.strip()]
            invalid_types = set(node_types) - ALL_NODE_TYPES
            if invalid_types:
                return JSONResponse(
                    {"error": f"Invalid node_types: {invalid_types}. Valid values: {', '.join(sorted(ALL_NODE_TYPES))}"},
                    status_code=400,
                )
            disabled_types = set(node_types) - available_types
            if disabled_types:
                disabled_flags = sorted({
                    FLAG_GATED_TYPES[t][1] for t in disabled_types if t in FLAG_GATED_TYPES
                })
                return JSONResponse(
                    {"error": f"Node type(s) {sorted(disabled_types)} are disabled. Enable {', '.join(disabled_flags)} to use."},
                    status_code=400,
                )
            if not node_types:
                node_types = sorted(available_types)

        obsolete_parsed = _parse_obsolete_filter(params)
        if isinstance(obsolete_parsed, JSONResponse):
            return obsolete_parsed
        include_obsolete, obsolete_only = obsolete_parsed

        # Validate max_nodes parameter
        max_nodes_str = params.get("max_nodes", "200")
        try:
            max_nodes = int(max_nodes_str)
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid max_nodes: {max_nodes_str}. Must be an integer."},
                status_code=400,
            )

        # Call graph service
        try:
            result = await mcp.graph_service.get_subgraph(
                user_id=user.id,
                center_node_id=node_id,
                depth=depth,
                node_types=node_types,
                max_nodes=max_nodes,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
        except ValueError as e:
            # Invalid node_id format
            return JSONResponse({"error": str(e)}, status_code=400)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except Exception as e:
            # Log and return detailed error for debugging
            logger.exception(f"Subgraph query failed: {e}")
            return JSONResponse({"error": f"Internal error: {e!s}"}, status_code=500)

        # Convert Pydantic models to dicts for JSON response
        return JSONResponse({
            "nodes": [node.model_dump() for node in result.nodes],
            "edges": [edge.model_dump() for edge in result.edges],
            "meta": result.meta.model_dump(),
        })

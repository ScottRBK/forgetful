"""REST API endpoints for Memory operations.

Phase 1 of the Web UI foundation (Issue #3).
Provides CRUD operations for memories with pagination, filtering, and semantic search.
"""
import logging
from datetime import UTC, datetime
from typing import Any

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    InvalidStateTransitionError,
    NotFoundError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_request
from app.models.memory_models import (
    MemoryCreate,
    MemoryListResponse,
    MemoryObsoleteRequest,
    MemoryQueryRequest,
    MemoryUpdate,
)
from app.models.write_plugin_models import MemoryLinkResult
from app.routes.api.params import parse_int_list_param, parse_int_param, parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.write_plugin_responses import (
    MemoryCreateWriteResponse,
    MemoryLifecycleResponse,
    MemoryUpdateResponse,
)
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)

# Valid values for query parameters
VALID_SORT_BY = {"created_at", "updated_at", "importance", "title", "project_name"}
VALID_SORT_ORDER = {"asc", "desc"}


def parse_datetime_param(params: Any, name: str) -> datetime | None:
    """Parse a timezone-aware ISO 8601 query parameter."""
    raw = params.get(name)
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        raise ValueError(
            f"Invalid value for '{name}': must be an ISO 8601 datetime with a timezone",
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(
            f"Invalid value for '{name}': must be an ISO 8601 datetime with a timezone",
        )
    try:
        parsed.astimezone(UTC)
    except (OSError, OverflowError):
        raise ValueError(f"Invalid value for '{name}': UTC conversion overflow")
    return parsed


def register(mcp: FastMCP):
    """Register memory REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/memories", methods=["GET"])
    async def list_memories(request: Request) -> JSONResponse:
        """List memories with pagination, sorting, and filtering.

        Query params:
            limit: Max results per page (1-100, default 20)
            offset: Skip N results (default 0)
            sort_by: Sort field - created_at, updated_at, importance, title, project_name
            sort_order: Sort direction - asc, desc (default desc)
            project_id: Filter by project (optional)
            importance_min: Minimum importance 1-10 (optional)
            importance_max: Maximum importance 1-10 (optional)
            q: Literal substring over title, content and context (optional)
            updated_from: Inclusive updated-at floor, ISO 8601 with timezone (optional)
            updated_to: Inclusive updated-at ceiling, ISO 8601 with timezone (optional)
            tags: Comma-separated tags (optional)
            include_obsolete: Include obsolete memories (default false)
            obsolete: active (default), all, or obsolete only. Takes
                      precedence over include_obsolete when supplied.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        params = request.query_params

        # Parse and validate query params with strict validation
        try:
            limit = parse_int_param(params, "limit", 20)
            offset = parse_int_param(params, "offset", 0)
            importance_min = parse_int_param(params, "importance_min")
            importance_max = parse_int_param(params, "importance_max")
            project_id = parse_int_param(params, "project_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        # Validate limit range
        if limit < 1 or limit > 100:
            return JSONResponse(
                {"error": "limit must be between 1 and 100"},
                status_code=400,
            )

        # Validate offset is non-negative
        if offset < 0:
            return JSONResponse(
                {"error": "offset must be non-negative"},
                status_code=400,
            )

        if importance_min is not None and not 1 <= importance_min <= 10:
            return JSONResponse(
                {"error": "importance_min must be between 1 and 10"},
                status_code=400,
            )

        if importance_max is not None and not 1 <= importance_max <= 10:
            return JSONResponse(
                {"error": "importance_max must be between 1 and 10"},
                status_code=400,
            )

        if (
            importance_min is not None
            and importance_max is not None
            and importance_min > importance_max
        ):
            return JSONResponse(
                {"error": "importance_min must not exceed importance_max"},
                status_code=400,
            )

        # Validate sort_by
        sort_by = params.get("sort_by", "created_at")
        if sort_by not in VALID_SORT_BY:
            return JSONResponse(
                {"error": f"sort_by must be one of: {', '.join(VALID_SORT_BY)}"},
                status_code=400,
            )

        # Validate sort_order
        sort_order = params.get("sort_order", "desc")
        if sort_order not in VALID_SORT_ORDER:
            return JSONResponse(
                {"error": f"sort_order must be one of: {', '.join(VALID_SORT_ORDER)}"},
                status_code=400,
            )

        # Parse tags (comma-separated)
        tags_raw = params.get("tags")
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else None

        # Parse obsolete filter: explicit param wins, legacy
        # include_obsolete=true maps to "all".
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

        q = params.get("q")
        if q == "":
            q = None
        if q is not None and "\x00" in q:
            return JSONResponse(
                {"error": "q must not contain NUL"},
                status_code=400,
            )

        try:
            updated_from = parse_datetime_param(params, "updated_from")
            updated_to = parse_datetime_param(params, "updated_to")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        if updated_from is not None and updated_to is not None and updated_from > updated_to:
            return JSONResponse(
                {"error": "updated_from must not be after updated_to"},
                status_code=400,
            )

        # Convert project_id to list if provided
        project_ids = [project_id] if project_id else None

        memories, total = await mcp.memory_service.list_memories(
            user_id=user.id,
            limit=limit,
            offset=offset,
            project_ids=project_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
            sort_by=sort_by,
            sort_order=sort_order,
            tags=tags,
            importance_min=importance_min,
            importance_max=importance_max,
            q=q,
            updated_from=updated_from,
            updated_to=updated_to,
        )

        response = MemoryListResponse(
            memories=memories,
            total=total,
            limit=limit,
            offset=offset,
        )

        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories/resolve", methods=["GET"])
    async def resolve_memories(request: Request) -> JSONResponse:
        """Resolve memory IDs to titles.

        Registered before /api/v1/memories/{memory_id} so the literal path wins.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_ids = parse_int_list_param(request.query_params, "ids", 100)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        if memory_ids is None:
            return JSONResponse({"error": "ids query param is required"}, status_code=400)

        entries = await mcp.memory_service.list_titles_by_ids(
            user_id=user.id,
            memory_ids=memory_ids,
        )
        return JSONResponse({
            "memories": [entry.model_dump(mode="json") for entry in entries],
        })

    @mcp.custom_route("/api/v1/memories/{memory_id}", methods=["GET"])
    async def get_memory(request: Request) -> JSONResponse:
        """Get a single memory by ID."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            memory = await mcp.memory_service.get_memory(
                user_id=user.id,
                memory_id=memory_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        if not memory:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        return JSONResponse(memory.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories", methods=["POST"])
    @writes_enabled_only
    async def create_memory(request: Request) -> JSONResponse:
        """Create a new memory."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            body = await request.json()
            memory_data = MemoryCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)
        except Exception as e:
            return JSONResponse({"error": f"Invalid request body: {e!s}"}, status_code=400)

        try:
            write_result = await mcp.memory_service.create_memory(
                user_id=user.id,
                memory_data=memory_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ValidationError:
            return JSONResponse({"error": "Invalid memory write candidate"}, status_code=400)
        memory = write_result.memory
        similar_memories = write_result.similar_memories
        obsolete_matches = await mcp.memory_service.find_obsolete_matches(
            user_id=user.id,
            memory_id=memory.id,
        )

        response = MemoryCreateWriteResponse(
            id=memory.id,
            title=memory.title,
            linked_memory_ids=memory.linked_memory_ids,
            project_ids=memory.project_ids,
            code_artifact_ids=memory.code_artifact_ids,
            document_ids=memory.document_ids,
            file_ids=memory.file_ids,
            similar_memories=similar_memories,
            obsolete_matches=obsolete_matches,
            plugin_warnings=write_result.plugin_warnings,
            link_outcomes=write_result.link_outcomes,
        )

        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/memories/{memory_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_memory(request: Request) -> JSONResponse:
        """Update an existing memory."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = MemoryUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)
        except Exception as e:
            return JSONResponse({"error": f"Invalid request body: {e!s}"}, status_code=400)

        try:
            write_result = await mcp.memory_service.update_memory(
                user_id=user.id,
                memory_id=memory_id,
                updated_memory=update_data,
            )
            memory = write_result.memory
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ValidationError:
            return JSONResponse({"error": "Invalid memory write candidate"}, status_code=400)
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        if not memory:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        response = MemoryUpdateResponse(
            **memory.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories/{memory_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_memory(request: Request) -> JSONResponse:
        """Mark a memory as obsolete (soft delete)."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.body()
            obsolete = MemoryObsoleteRequest.model_validate_json(body or b"{}", strict=True)
        except ValidationError:
            return JSONResponse({
                "error": "Invalid obsolete request: expected a JSON object with a string reason "
                         "and an integer or null superseded_by",
            }, status_code=400)

        try:
            result = await mcp.memory_service.mark_memory_obsolete(
                user_id=user.id,
                memory_id=memory_id,
                reason=obsolete.reason,
                superseded_by=obsolete.superseded_by,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        if not result.success:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        return JSONResponse(MemoryLifecycleResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories/{memory_id}/restore", methods=["POST"])
    @writes_enabled_only
    async def restore_memory(request: Request) -> JSONResponse:
        """Undo a soft delete, returning the memory to lists and search results.

        The same lifecycle transition the unobsolete_memory tool performs: the obsolete flag,
        reason, superseding memory and obsolescence timestamp are all cleared. Restoring a
        memory that is not obsolete is a state error, not a silent no-op, matching the tool.
        No request body is read.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.memory_service.unobsolete_memory(
                user_id=user.id,
                memory_id=memory_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)
        except InvalidStateTransitionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)

        return JSONResponse(MemoryLifecycleResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories/search", methods=["POST"])
    async def search_memories(request: Request) -> JSONResponse:
        """Semantic search across memories.

        The obsolete filter is a body field (``obsolete`` / legacy
        ``include_obsolete``), matching ``MemoryQueryRequest``. The same
        parameters are also honoured as query params, in the shape the
        GET list and graph surfaces use them, so a client can send the
        filter either way; a body value wins over the query string, and
        an invalid value in either shape returns 400. When neither shape
        supplies it the default is active-only.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        query_obsolete = request.query_params.get("obsolete")
        if query_obsolete is not None and query_obsolete not in ("active", "all", "obsolete"):
            return JSONResponse(
                {"error": f"Invalid obsolete: {query_obsolete}. Valid values: active, all, obsolete"},
                status_code=400,
            )

        try:
            body = await request.json()
            if isinstance(body, dict):
                # Query-string fallback, only where the body is silent:
                # the body shape is the primary one for this POST endpoint.
                if body.get("obsolete") is None and query_obsolete is not None:
                    body["obsolete"] = query_obsolete
                if "include_obsolete" not in body:
                    query_include = request.query_params.get("include_obsolete")
                    if query_include is not None:
                        body["include_obsolete"] = query_include.lower() == "true"
            query_request = MemoryQueryRequest(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)
        except Exception as e:
            return JSONResponse({"error": f"Invalid request body: {e!s}"}, status_code=400)

        result = await mcp.memory_service.query_memory(
            user_id=user.id,
            memory_query=query_request,
        )

        return JSONResponse(result.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/memories/{memory_id}/links", methods=["POST"])
    @writes_enabled_only
    async def link_memories(request: Request) -> JSONResponse:
        """Link memories together (appends to existing links)."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            related_ids = body.get("related_ids", [])
        except Exception:
            return JSONResponse({"error": "Invalid request body"}, status_code=400)

        if not related_ids:
            return JSONResponse({"error": "related_ids is required"}, status_code=400)

        try:
            linked_ids = await mcp.memory_service.link_memories(
                user_id=user.id,
                memory_id=memory_id,
                related_ids=related_ids,
            )
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        if isinstance(linked_ids, MemoryLinkResult):
            return JSONResponse({"linked_ids": linked_ids.created_ids, **linked_ids.response_fields()})
        return JSONResponse({"linked_ids": linked_ids})

    @mcp.custom_route("/api/v1/memories/{memory_id}/links", methods=["GET"])
    async def get_memory_links(request: Request) -> JSONResponse:
        """Get memories linked to this memory."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        params = request.query_params
        try:
            limit = min(parse_int_param(params, "limit", 20), 100)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        # Get the memory first to access linked_memory_ids
        try:
            memory = await mcp.memory_service.get_memory(
                user_id=user.id,
                memory_id=memory_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        if not memory:
            return JSONResponse({"error": "Memory not found"}, status_code=404)

        # Fetch linked memories
        linked_memories = []
        for linked_id in memory.linked_memory_ids[:limit]:
            try:
                linked_memory = await mcp.memory_service.get_memory(
                    user_id=user.id,
                    memory_id=linked_id,
                )
                if linked_memory:
                    linked_memories.append(linked_memory)
            except NotFoundError:
                # Skip if linked memory no longer exists
                continue

        return JSONResponse({
            "memory_id": memory_id,
            "linked_memories": [m.model_dump(mode="json") for m in linked_memories],
        })

    @mcp.custom_route("/api/v1/memories/{memory_id}/links/{target_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_memory_link(request: Request) -> JSONResponse:
        """Remove a specific link between memories."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            memory_id = parse_path_int(request, "memory_id")
            target_id = parse_path_int(request, "target_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            success = await mcp.memory_service.unlink_memories(
                user_id=user.id,
                memory_id=memory_id,
                target_id=target_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Memory not found"}, status_code=404)
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        if isinstance(success, MemoryLinkResult):
            if not success.all_removed:
                return JSONResponse(
                    {"error": "Link not found", **success.response_fields()}, status_code=404,
                )
            return JSONResponse({"success": True, **success.response_fields()})
        if not success:
            return JSONResponse({"error": "Link not found"}, status_code=404)

        return JSONResponse({"success": True})

"""REST API endpoints for Entity operations.

Phase 2 of the Web UI foundation (Issue #3).
Provides CRUD operations for entities with relationships and memory links.
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    NotFoundError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_request
from app.models.entity_models import (
    EntityCreate,
    EntityListResponse,
    EntityRelationshipCreate,
    EntityRelationshipUpdate,
    EntityType,
    EntityUpdate,
)
from app.routes.api.params import parse_int_param, parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.write_plugin_responses import (
    EntityDeleteResponse,
    EntityRelationshipWriteResponse,
    EntityWriteResponse,
)
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register entity REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/entities", methods=["GET"])
    async def list_entities(request: Request) -> JSONResponse:
        """List entities with optional filtering and pagination.

        Query params:
            entity_type: Filter by type (individual, organization, team, device, other)
            limit: Maximum results per page (1-100, default 20)
            offset: Number of results to skip (default 0)
            q: Literal substring filter on name or one AKA value (ASCII case fold only)
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        params = request.query_params

        # Parse and validate pagination parameters
        try:
            limit = parse_int_param(params, "limit", 20)
            offset = parse_int_param(params, "offset", 0)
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

        entity_type_str = params.get("entity_type")

        # Convert string to EntityType enum if provided
        entity_type = None
        if entity_type_str:
            try:
                entity_type = EntityType(entity_type_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid entity_type: {entity_type_str}. Valid values: Individual, Organization, Team, Device, System, Other"},
                    status_code=400,
                )

        q = params.get("q")
        if q == "":
            q = None
        if q is not None and "\x00" in q:
            return JSONResponse(
                {"error": "q must not contain NUL"},
                status_code=400,
            )

        entities, total = await mcp.entity_service.list_entities(
            user_id=user.id,
            entity_type=entity_type,
            q=q,
            limit=limit,
            offset=offset,
        )

        response = EntityListResponse(
            entities=entities,
            total=total,
            limit=limit,
            offset=offset,
        )

        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/entities/{entity_id}", methods=["GET"])
    async def get_entity(request: Request) -> JSONResponse:
        """Get a single entity by ID."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            entity = await mcp.entity_service.get_entity(
                user_id=user.id,
                entity_id=entity_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Entity not found"}, status_code=404)

        return JSONResponse(entity.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/entities", methods=["POST"])
    @writes_enabled_only
    async def create_entity(request: Request) -> JSONResponse:
        """Create a new entity."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
            entity_data = EntityCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.entity_service.create_entity(
                user_id=user.id,
                entity_data=entity_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        response = EntityWriteResponse(
            **write_result.entity.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/entities/{entity_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_entity(request: Request) -> JSONResponse:
        """Update an existing entity."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = EntityUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.entity_service.update_entity(
                user_id=user.id,
                entity_id=entity_id,
                entity_data=update_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Entity not found"}, status_code=404)

        response = EntityWriteResponse(
            **write_result.entity.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/entities/{entity_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_entity(request: Request) -> JSONResponse:
        """Delete an entity."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            delete_result = await mcp.entity_service.delete_entity(
                user_id=user.id,
                entity_id=entity_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        if not delete_result.deleted:
            return JSONResponse({"error": "Entity not found"}, status_code=404)

        response = EntityDeleteResponse(
            success=True, plugin_warnings=delete_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/entities/search", methods=["POST"])
    async def search_entities(request: Request) -> JSONResponse:
        """Search entities by name or description."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
            query = body.get("query", "")
            entity_type_str = body.get("entity_type")
            limit = min(int(body.get("limit", 10)), 100)
        except Exception:
            return JSONResponse({"error": "Invalid request body"}, status_code=400)

        if not query:
            return JSONResponse({"error": "query is required"}, status_code=400)

        # Convert string to EntityType enum if provided
        entity_type = None
        if entity_type_str:
            try:
                entity_type = EntityType(entity_type_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid entity_type: {entity_type_str}. Valid values: Individual, Organization, Team, Device, System, Other"},
                    status_code=400,
                )

        entities = await mcp.entity_service.search_entities(
            user_id=user.id,
            search_query=query,
            entity_type=entity_type,
            limit=limit,
        )

        return JSONResponse({
            "entities": [e.model_dump(mode="json") for e in entities],
            "total": len(entities),
        })

    # Entity-Memory Links
    @mcp.custom_route("/api/v1/entities/{entity_id}/memories", methods=["POST"])
    @writes_enabled_only
    async def link_entity_to_memory(request: Request) -> JSONResponse:
        """Link an entity to a memory."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            memory_id = body.get("memory_id")
        except Exception:
            return JSONResponse({"error": "Invalid request body"}, status_code=400)

        if not memory_id:
            return JSONResponse({"error": "memory_id is required"}, status_code=400)

        try:
            success = await mcp.entity_service.link_entity_to_memory(
                user_id=user.id,
                entity_id=entity_id,
                memory_id=memory_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        return JSONResponse({"success": success})

    @mcp.custom_route("/api/v1/entities/{entity_id}/memories/{memory_id}", methods=["DELETE"])
    @writes_enabled_only
    async def unlink_entity_from_memory(request: Request) -> JSONResponse:
        """Remove link between entity and memory."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
            memory_id = parse_path_int(request, "memory_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            success = await mcp.entity_service.unlink_entity_from_memory(
                user_id=user.id,
                entity_id=entity_id,
                memory_id=memory_id,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        if not success:
            return JSONResponse({"error": "Link not found"}, status_code=404)

        return JSONResponse({"success": True})

    @mcp.custom_route("/api/v1/entities/{entity_id}/memories", methods=["GET"])
    async def get_entity_memories(request: Request) -> JSONResponse:
        """Get all memories linked to an entity."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            memory_ids, count, memories = await mcp.entity_service.get_entity_memories(
                user_id=user.id,
                entity_id=entity_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Entity not found"}, status_code=404)

        return JSONResponse({
            "memory_ids": memory_ids,
            "count": count,
            "memories": [{"id": mid, "title": title} for mid, title in memories],
        })

    # Entity Relationships
    @mcp.custom_route("/api/v1/entities/{entity_id}/relationships", methods=["GET"])
    async def get_entity_relationships(request: Request) -> JSONResponse:
        """Get relationships for an entity."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            relationships = await mcp.entity_service.get_entity_relationships(
                user_id=user.id,
                entity_id=entity_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Entity not found"}, status_code=404)

        return JSONResponse({
            "relationships": [r.model_dump(mode="json") for r in relationships],
            "total": len(relationships),
        })

    @mcp.custom_route("/api/v1/entities/{entity_id}/relationships", methods=["POST"])
    @writes_enabled_only
    async def create_entity_relationship(request: Request) -> JSONResponse:
        """Create a relationship between entities."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            source_entity_id = parse_path_int(request, "entity_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            # Add source_entity_id to body for validation
            body["source_entity_id"] = source_entity_id
            relationship_data = EntityRelationshipCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.entity_service.create_entity_relationship(
                user_id=user.id,
                relationship_data=relationship_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        response = EntityRelationshipWriteResponse(
            **write_result.relationship.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/entities/relationships/{relationship_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_entity_relationship(request: Request) -> JSONResponse:
        """Update an entity relationship."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            relationship_id = parse_path_int(request, "relationship_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = EntityRelationshipUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.entity_service.update_entity_relationship(
                user_id=user.id,
                relationship_id=relationship_id,
                relationship_data=update_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Relationship not found"}, status_code=404)

        response = EntityRelationshipWriteResponse(
            **write_result.relationship.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/entities/relationships/{relationship_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_entity_relationship(request: Request) -> JSONResponse:
        """Delete an entity relationship."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:entities")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            relationship_id = parse_path_int(request, "relationship_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            delete_result = await mcp.entity_service.delete_entity_relationship(
                user_id=user.id,
                relationship_id=relationship_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Relationship not found"}, status_code=404)

        if not delete_result.deleted:
            return JSONResponse({"error": "Relationship not found"}, status_code=404)

        response = EntityDeleteResponse(
            success=True, plugin_warnings=delete_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

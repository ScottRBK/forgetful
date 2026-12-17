"""REST API endpoints for Code Artifact operations.

Phase 3c of the Web UI foundation (Issue #3).
Provides CRUD operations for code artifacts.
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_request
from app.models.code_artifact_models import (
    CodeArtifactCreate,
    CodeArtifactUpdate,
)
from app.routes.api.list_pagination import parse_list_pagination
from app.routes.api.params import parse_int_list_param, parse_int_param, parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.write_plugin_responses import (
    CodeArtifactDeleteResponse,
    CodeArtifactWriteResponse,
)
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register code artifact REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/code-artifacts", methods=["GET"])
    async def list_code_artifacts(request: Request) -> JSONResponse:
        """List code artifacts with optional filtering.

        Query params:
            limit: Results per page (1-100, default 20)
            offset: Results to skip (default 0)
            project_id: Filter by project
            language: Filter by programming language
            tags: Comma-separated tags (OR logic)
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        params = request.query_params
        try:
            limit, offset = parse_list_pagination(params)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        project_id_str = params.get("project_id")
        language = params.get("language")
        tags_str = params.get("tags")

        project_id = None
        if project_id_str:
            try:
                project_id = int(project_id_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid project_id: {project_id_str}. Must be an integer."},
                    status_code=400,
                )
        tags = [t.strip() for t in tags_str.split(",")] if tags_str else None

        artifacts, total = await mcp.code_artifact_service.list_code_artifacts_page(
            user_id=user.id,
            limit=limit,
            offset=offset,
            project_id=project_id,
            language=language,
            tags=tags,
        )

        return JSONResponse({
            "code_artifacts": [a.model_dump(mode="json") for a in artifacts],
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @mcp.custom_route("/api/v1/code-artifacts/resolve", methods=["GET"])
    async def resolve_code_artifacts(request: Request) -> JSONResponse:
        """Resolve code artifact IDs to titles.

        Registered before /api/v1/code-artifacts/{artifact_id} so the literal path wins.
        """
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            artifact_ids = parse_int_list_param(request.query_params, "ids", 100)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        if artifact_ids is None:
            return JSONResponse({"error": "ids query param is required"}, status_code=400)

        entries = await mcp.code_artifact_service.list_titles_by_ids(
            user_id=user.id,
            artifact_ids=artifact_ids,
        )
        return JSONResponse({
            "code_artifacts": [entry.model_dump(mode="json") for entry in entries],
        })

    @mcp.custom_route("/api/v1/code-artifacts/{artifact_id}", methods=["GET"])
    async def get_code_artifact(request: Request) -> JSONResponse:
        """Get a single code artifact by ID."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            artifact_id = parse_path_int(request, "artifact_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            artifact = await mcp.code_artifact_service.get_code_artifact(
                user_id=user.id,
                artifact_id=artifact_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Code artifact not found"}, status_code=404)

        return JSONResponse(artifact.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/code-artifacts", methods=["POST"])
    @writes_enabled_only
    async def create_code_artifact(request: Request) -> JSONResponse:
        """Create a new code artifact."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            body = await request.json()
            artifact_data = CodeArtifactCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.code_artifact_service.create_code_artifact(
                user_id=user.id,
                artifact_data=artifact_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        response = CodeArtifactWriteResponse(
            **write_result.artifact.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/code-artifacts/{artifact_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_code_artifact(request: Request) -> JSONResponse:
        """Update an existing code artifact."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            artifact_id = parse_path_int(request, "artifact_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = CodeArtifactUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.code_artifact_service.update_code_artifact(
                user_id=user.id,
                artifact_id=artifact_id,
                artifact_data=update_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ConflictError as exc:
            return JSONResponse(
                {"error": str(exc), "error_code": "version_conflict"}, status_code=409,
            )
        except PreconditionFailedError as exc:
            return JSONResponse(
                {"error": str(exc), "error_code": "precondition_failed"}, status_code=412,
            )
        except NotFoundError:
            return JSONResponse({"error": "Code artifact not found"}, status_code=404)

        response = CodeArtifactWriteResponse(
            **write_result.artifact.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/code-artifacts/{artifact_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_code_artifact(request: Request) -> JSONResponse:
        """Delete a code artifact."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            artifact_id = parse_path_int(request, "artifact_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            expected_version = parse_int_param(request.query_params, "version")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            delete_result = await mcp.code_artifact_service.delete_code_artifact(
                user_id=user.id,
                artifact_id=artifact_id,
                expected_version=expected_version,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except ConflictError as exc:
            return JSONResponse(
                {"error": str(exc), "error_code": "version_conflict"}, status_code=409,
            )
        except PreconditionFailedError as exc:
            return JSONResponse(
                {"error": str(exc), "error_code": "precondition_failed"}, status_code=412,
            )
        except NotFoundError:
            return JSONResponse({"error": "Code artifact not found"}, status_code=404)

        if not delete_result.deleted:
            return JSONResponse({"error": "Code artifact not found"}, status_code=404)

        response = CodeArtifactDeleteResponse(
            success=True, plugin_warnings=delete_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

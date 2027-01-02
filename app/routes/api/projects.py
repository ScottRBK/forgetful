"""REST API endpoints for Project operations.

Phase 3a of the Web UI foundation (Issue #3).
Provides CRUD operations for projects.
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import NotFoundError
from app.middleware.auth import get_user_from_request
from app.models.project_models import (
    ProjectCreate,
    ProjectStatus,
    ProjectUpdate,
)
from app.routes.api.list_pagination import parse_list_pagination
from app.routes.api.params import parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register project REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/projects", methods=["GET"])
    async def list_projects(request: Request) -> JSONResponse:
        """List projects with optional filtering.

        Query params:
            limit: Results per page (1-100, default 20)
            offset: Results to skip (default 0)
            status: Filter by status (active, archived, completed)
            repo_name: Match equivalent repository addresses or literal identifiers
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:projects")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        params = request.query_params
        try:
            limit, offset = parse_list_pagination(params)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        status_str = params.get("status")
        repo_name = params.get("repo_name")

        # Parse status enum if provided
        status = None
        if status_str:
            try:
                status = ProjectStatus(status_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid status: {status_str}. Valid values: active, archived, completed"},
                    status_code=400,
                )

        projects, total = await mcp.project_service.list_projects_page(
            user_id=user.id,
            limit=limit,
            offset=offset,
            status=status,
            repo_name=repo_name,
        )

        return JSONResponse({
            "projects": [p.model_dump(mode="json") for p in projects],
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @mcp.custom_route("/api/v1/projects/{project_id}", methods=["GET"])
    async def get_project(request: Request) -> JSONResponse:
        """Get a single project by ID."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:projects")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            project_id = parse_path_int(request, "project_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            project = await mcp.project_service.get_project(
                user_id=user.id,
                project_id=project_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Project not found"}, status_code=404)

        return JSONResponse(project.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/projects", methods=["POST"])
    @writes_enabled_only
    async def create_project(request: Request) -> JSONResponse:
        """Create a new project."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:projects")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
            project_data = ProjectCreate(**body)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_errors(e, include_context=False)},
                status_code=400,
            )

        project = await mcp.project_service.create_project(
            user_id=user.id,
            project_data=project_data,
        )

        return JSONResponse(project.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/projects/{project_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_project(request: Request) -> JSONResponse:
        """Update an existing project."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:projects")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            project_id = parse_path_int(request, "project_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = ProjectUpdate(**body)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_errors(e, include_context=False)},
                status_code=400,
            )

        try:
            project = await mcp.project_service.update_project(
                user_id=user.id,
                project_id=project_id,
                project_data=update_data,
            )
        except NotFoundError:
            return JSONResponse({"error": "Project not found"}, status_code=404)

        if not project:
            return JSONResponse({"error": "Project not found"}, status_code=404)

        return JSONResponse(project.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/projects/{project_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_project(request: Request) -> JSONResponse:
        """Delete a project (preserves associated memories)."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:projects")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            project_id = parse_path_int(request, "project_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            success = await mcp.project_service.delete_project(
                user_id=user.id,
                project_id=project_id,
            )
        except NotFoundError:
            return JSONResponse({"error": "Project not found"}, status_code=404)

        if not success:
            return JSONResponse({"error": "Project not found"}, status_code=404)

        return JSONResponse({"success": True})

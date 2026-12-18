"""REST API endpoints for Plan operations.
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    PlanPluginRejectedError,
    PlanPluginStateChangedError,
    PlanPluginUnavailableError,
    PreconditionFailedError,
)
from app.middleware.auth import get_user_from_request
from app.models.plan_models import PlanCreate, PlanStatus, PlanUpdate
from app.routes.api.list_pagination import parse_list_pagination
from app.routes.api.params import parse_int_param, parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.plan_plugin_responses import PlanningDeleteResponse, PlanWriteResponse
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register plan REST routes with FastMCP"""

    @mcp.custom_route("/api/v1/plans", methods=["GET"])
    async def list_plans(request: Request) -> JSONResponse:
        """List plans with optional filtering.

        Pagination: limit 1-100 (default 20), offset >= 0 (default 0).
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
        status_str = params.get("status")

        try:
            project_id = parse_int_param(params, "project_id") if project_id_str else None
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        status = None
        if status_str:
            try:
                status = PlanStatus(status_str)
            except ValueError:
                return JSONResponse(
                    {"error": f"Invalid status: {status_str}. Valid: draft, active, completed, archived"},
                    status_code=400,
                )

        try:
            plans, total = await mcp.plan_service.list_plans_page(
                user_id=user.id,
                project_id=project_id,
                status=status,
                limit=limit,
                offset=offset,
                external_ref=params.get("external_ref"),
            )
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)
        return JSONResponse({
            "plans": [p.model_dump(mode="json") for p in plans],
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @mcp.custom_route("/api/v1/plans/{plan_id}", methods=["GET"])
    async def get_plan(request: Request) -> JSONResponse:
        """Get a single plan by ID."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            plan_id = parse_path_int(request, "plan_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        try:
            plan = await mcp.plan_service.get_plan(user_id=user.id, plan_id=plan_id)
        except NotFoundError:
            return JSONResponse({"error": "Plan not found"}, status_code=404)
        return JSONResponse(plan.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/plans", methods=["POST"])
    @writes_enabled_only
    async def create_plan(request: Request) -> JSONResponse:
        """Create a new plan."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            body = await request.json()
            plan_data = PlanCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            result = await mcp.plan_service.create_plan(user_id=user.id, plan_data=plan_data)
        except PlanPluginRejectedError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except PlanPluginUnavailableError as e:
            return JSONResponse({"error": str(e)}, status_code=503)
        except PlanPluginStateChangedError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except ConflictError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        payload = PlanWriteResponse(**result.plan.model_dump(), plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/plans/{plan_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_plan(request: Request) -> JSONResponse:
        """Update an existing plan."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            plan_id = parse_path_int(request, "plan_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = PlanUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            result = await mcp.plan_service.update_plan(
                user_id=user.id, plan_id=plan_id, plan_data=update_data,
            )
        except PlanPluginRejectedError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except PlanPluginUnavailableError as e:
            return JSONResponse({"error": str(e)}, status_code=503)
        except PlanPluginStateChangedError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except InvalidStateTransitionError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except ConflictError as e:
            # Token conflicts carry error_code="version_conflict"; the
            # pre-existing external_ref conflict keeps its plain shape.
            body = {"error": str(e)}
            if getattr(e, "error_code", None):
                body["error_code"] = e.error_code
            return JSONResponse(body, status_code=409)
        except PreconditionFailedError as e:
            body = {"error": str(e)}
            if getattr(e, "error_code", None):
                body["error_code"] = e.error_code
            return JSONResponse(body, status_code=412)
        except NotFoundError:
            return JSONResponse({"error": "Plan not found"}, status_code=404)

        if result.plan is None:
            return JSONResponse({"error": "Plan not found"}, status_code=404)
        payload = PlanWriteResponse(**result.plan.model_dump(), plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/plans/{plan_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_plan(request: Request) -> JSONResponse:
        """Delete a plan (cascades to tasks/criteria/deps)."""
        try:
            user = await get_user_from_request(request, mcp)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)

        try:
            plan_id = parse_path_int(request, "plan_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        try:
            expected_version = parse_int_param(request.query_params, "version")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.plan_service.delete_plan(
                user_id=user.id, plan_id=plan_id, expected_version=expected_version,
            )
        except PlanPluginRejectedError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except PlanPluginUnavailableError as e:
            return JSONResponse({"error": str(e)}, status_code=503)
        except PlanPluginStateChangedError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except ConflictError as e:
            body = {"error": str(e)}
            if getattr(e, "error_code", None):
                body["error_code"] = e.error_code
            return JSONResponse(body, status_code=409)
        except PreconditionFailedError as e:
            body = {"error": str(e)}
            if getattr(e, "error_code", None):
                body["error_code"] = e.error_code
            return JSONResponse(body, status_code=412)
        if not result.success:
            return JSONResponse({"error": "Plan not found"}, status_code=404)
        payload = PlanningDeleteResponse(success=True, plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

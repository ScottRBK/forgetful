"""REST API endpoints for Task, Criterion, and Dependency operations.
"""
import logging

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import (
    ConflictError,
    CyclicDependencyError,
    DependencyNotMetError,
    InvalidStateTransitionError,
    NotFoundError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_request
from app.models.plan_models import (
    CriterionCreate,
    CriterionUpdate,
    TaskClaimRequest,
    TaskCreate,
    TaskDependencyRequest,
    TaskPriority,
    TaskState,
    TaskTransitionRequest,
    TaskUpdate,
)
from app.routes.api.list_pagination import parse_list_pagination
from app.routes.api.params import parse_int_list_param, parse_int_param, parse_path_int
from app.routes.api.write_guard import writes_enabled_only
from app.routes.plan_plugin_responses import (
    CriterionWriteResponse,
    PlanningDeleteResponse,
    TaskDependencyWriteResponse,
    TaskTransitionResponse,
    TaskWriteResponse,
)
from app.utils.validation_errors import validation_errors

logger = logging.getLogger(__name__)


def register(mcp: FastMCP):
    """Register task REST routes with FastMCP"""
    # ---- Task endpoints ----

    @mcp.custom_route("/api/v1/tasks", methods=["GET"])
    async def list_tasks(request: Request) -> JSONResponse:
        """Query tasks. plan_id is required.

        Pagination: limit 1-100 (default 20), offset >= 0 (default 0).
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        params = request.query_params
        try:
            limit, offset = parse_list_pagination(params)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        plan_id_str = params.get("plan_id")
        if not plan_id_str:
            return JSONResponse({"error": "plan_id query param is required"}, status_code=400)

        try:
            plan_id = parse_int_param(params, "plan_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        state_str = params.get("state")
        priority_str = params.get("priority")
        assigned_agent = params.get("assigned_agent")

        try:
            state = TaskState(state_str) if state_str else None
        except ValueError:
            valid = ", ".join(item.value for item in TaskState)
            return JSONResponse(
                {"error": f"Invalid state: {state_str}. Valid: {valid}"},
                status_code=400,
            )
        try:
            priority = TaskPriority(priority_str) if priority_str else None
        except ValueError:
            valid = ", ".join(item.value for item in TaskPriority)
            return JSONResponse(
                {"error": f"Invalid priority: {priority_str}. Valid: {valid}"},
                status_code=400,
            )

        tasks, total = await mcp.task_service.list_tasks_page(
            user_id=user.id,
            limit=limit,
            offset=offset, plan_id=plan_id,
            state=state, priority=priority, assigned_agent=assigned_agent,
        )
        return JSONResponse({
            "tasks": [t.model_dump(mode="json") for t in tasks],
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @mcp.custom_route("/api/v1/tasks/resolve", methods=["GET"])
    async def resolve_tasks(request: Request) -> JSONResponse:
        """Resolve task IDs to titles.

        Registered before /api/v1/tasks/{task_id} so the literal path wins. No
        plan_id is required: the caller may resolve ids belonging to several of
        its own plans.
        """
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_ids = parse_int_list_param(request.query_params, "ids", 100)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        if task_ids is None:
            return JSONResponse({"error": "ids query param is required"}, status_code=400)

        entries = await mcp.task_service.list_titles_by_ids(
            user_id=user.id,
            task_ids=task_ids,
        )
        return JSONResponse({
            "tasks": [entry.model_dump(mode="json") for entry in entries],
        })

    @mcp.custom_route("/api/v1/tasks/{task_id}", methods=["GET"])
    async def get_task(request: Request) -> JSONResponse:
        """Get task with criteria and dependency_ids."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="read:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        try:
            task = await mcp.task_service.get_task(user_id=user.id, task_id=task_id)
        except NotFoundError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        return JSONResponse(task.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/tasks", methods=["POST"])
    @writes_enabled_only
    async def create_task(request: Request) -> JSONResponse:
        """Create task with inline criteria + dependency_ids."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            body = await request.json()
            task_data = TaskCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.task_service.create_task(
                user_id=user.id, task_data=task_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except InvalidStateTransitionError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except CyclicDependencyError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        response = TaskWriteResponse(
            **write_result.task.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/tasks/{task_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_task(request: Request) -> JSONResponse:
        """Update task metadata (not state)."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            update_data = TaskUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.task_service.update_task(
                user_id=user.id, task_id=task_id, task_data=update_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        if not write_result:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        response = TaskWriteResponse(
            **write_result.task.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(response.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/tasks/{task_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_task(request: Request) -> JSONResponse:
        """Delete task."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        try:
            result = await mcp.task_service.delete_task(user_id=user.id, task_id=task_id)
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        if not result.success:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        payload = PlanningDeleteResponse(success=True, plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/tasks/{task_id}/transition", methods=["POST"])
    @writes_enabled_only
    async def transition_task(request: Request) -> JSONResponse:
        """Transition task state. Body: {state, version}."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            transition = TaskTransitionRequest.model_validate_json(await request.body(), strict=True)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_errors(e, include_context=False, include_input=False)},
                status_code=400,
            )

        try:
            result = await mcp.task_service.transition_task(
                user_id=user.id, task_id=task_id,
                new_state=transition.state, expected_version=transition.version,
            )
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except ConflictError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except InvalidStateTransitionError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except DependencyNotMetError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        payload = TaskTransitionResponse(**result.task.model_dump(), plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/tasks/{task_id}/claim", methods=["POST"])
    @writes_enabled_only
    async def claim_task(request: Request) -> JSONResponse:
        """Claim task. Body: {agent_id, version}."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            claim = TaskClaimRequest.model_validate_json(await request.body(), strict=True)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_errors(e, include_context=False, include_input=False)},
                status_code=400,
            )

        try:
            claim_result = await mcp.task_service.claim_task(
                user_id=user.id, task_id=task_id,
                agent_id=claim.agent_id, expected_version=claim.version,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except ConflictError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except InvalidStateTransitionError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except DependencyNotMetError as e:
            return JSONResponse({"error": str(e)}, status_code=422)

        payload = TaskTransitionResponse(
            **claim_result.task.model_dump(), plugin_warnings=claim_result.plugin_warnings,
        )
        return JSONResponse(payload.model_dump(mode="json"))

    # ---- Criteria endpoints ----

    @mcp.custom_route("/api/v1/tasks/{task_id}/criteria", methods=["POST"])
    @writes_enabled_only
    async def add_criterion(request: Request) -> JSONResponse:
        """Add criterion to task."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            criterion_data = CriterionCreate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.task_service.add_criterion(
                user_id=user.id, task_id=task_id, criterion_data=criterion_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except InvalidStateTransitionError as e:
            return JSONResponse({"error": str(e)}, status_code=422)

        payload = CriterionWriteResponse(
            **write_result.criterion.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(payload.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/criteria/{criterion_id}", methods=["PUT"])
    @writes_enabled_only
    async def update_criterion(request: Request) -> JSONResponse:
        """Update criterion (set met)."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            criterion_id = parse_path_int(request, "criterion_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            body = await request.json()
            criterion_data = CriterionUpdate(**body)
        except ValidationError as e:
            return JSONResponse({"error": validation_errors(e)}, status_code=400)

        try:
            write_result = await mcp.task_service.update_criterion(
                user_id=user.id, criterion_id=criterion_id, criterion_data=criterion_data,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

        payload = CriterionWriteResponse(
            **write_result.criterion.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(payload.model_dump(mode="json"))

    @mcp.custom_route("/api/v1/criteria/{criterion_id}", methods=["DELETE"])
    @writes_enabled_only
    async def delete_criterion(request: Request) -> JSONResponse:
        """Delete criterion."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            criterion_id = parse_path_int(request, "criterion_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        try:
            result = await mcp.task_service.delete_criterion(
                user_id=user.id, criterion_id=criterion_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        if not result.success:
            return JSONResponse({"error": "Criterion not found"}, status_code=404)
        payload = PlanningDeleteResponse(success=True, plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

    # ---- Dependency endpoints ----

    @mcp.custom_route("/api/v1/tasks/{task_id}/dependencies", methods=["POST"])
    @writes_enabled_only
    async def add_dependency(request: Request) -> JSONResponse:
        """Add dependency. Body: {depends_on_task_id}."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            dependency = TaskDependencyRequest.model_validate_json(await request.body(), strict=True)
        except ValidationError as e:
            return JSONResponse(
                {"error": validation_errors(e, include_context=False, include_input=False)},
                status_code=400,
            )

        try:
            write_result = await mcp.task_service.add_dependency(
                user_id=user.id, task_id=task_id, depends_on_task_id=dependency.depends_on_task_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except NotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except CyclicDependencyError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        payload = TaskDependencyWriteResponse(
            **write_result.dependency.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )
        return JSONResponse(payload.model_dump(mode="json"), status_code=201)

    @mcp.custom_route("/api/v1/tasks/{task_id}/dependencies/{depends_on_task_id}", methods=["DELETE"])
    @writes_enabled_only
    async def remove_dependency(request: Request) -> JSONResponse:
        """Remove dependency."""
        try:
            user = await get_user_from_request(request, mcp, required_scope="write:tasks")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=401)
        except PermissionError as e:
            return JSONResponse({"error": str(e)}, status_code=403)

        try:
            task_id = parse_path_int(request, "task_id")
            depends_on_task_id = parse_path_int(request, "depends_on_task_id")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        try:
            result = await mcp.task_service.remove_dependency(
                user_id=user.id, task_id=task_id, depends_on_task_id=depends_on_task_id,
            )
        except WritePluginRejectedError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except WritePluginUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        if not result.success:
            return JSONResponse({"error": "Dependency not found"}, status_code=404)
        payload = PlanningDeleteResponse(success=True, plugin_warnings=result.plugin_warnings)
        return JSONResponse(payload.model_dump(mode="json"))

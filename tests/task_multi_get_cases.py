"""MCP get_task cases for several task IDs, shared by SQLite and PostgreSQL."""

import re

import pytest
from fastmcp.exceptions import ToolError

from app.models.plan_models import PlanCreate, PlanStatus, PlanUpdate, TaskCreate
from app.models.project_models import ProjectCreate
from app.models.user_models import UserCreate
from tests.list_pagination_cases import capture_sql
from tests.task_action_validation_cases import call, setup_tasks


async def create_other_users_task(app) -> int:
    user = await app.user_service.get_or_create_user(UserCreate(
        external_id="multi-get-other", name="Other", email="multi-get@example.test",
    ))
    project = await app.project_service.create_project(user.id, ProjectCreate(
        name="Other project", description="Owned by another user", project_type="development",
    ))
    plan = (await app.plan_service.create_plan(
        user.id, PlanCreate(title="Other plan", project_id=project.id),
    )).plan
    await app.plan_service.update_plan(
        user.id, plan.id, PlanUpdate(status=PlanStatus.ACTIVE),
    )
    result = await app.task_service.create_task(
        user.id, TaskCreate(title="Other task", plan_id=plan.id),
    )
    return result.task.id


class TaskMultiGetCases:
    async def test_returns_full_tasks_in_request_order(self, mcp_client):
        first, second = await setup_tasks(mcp_client)
        third = await call(
            mcp_client, "create_task", plan_id=first["plan_id"], title="Third task",
            description="Holds the marker", criteria=[{"description": "Checked"}],
            dependency_ids=[second["id"], first["id"]],
        )
        ids = [third["id"], first["id"], second["id"]]

        result = await call(mcp_client, "get_task", task_ids=ids)

        singles = [await call(mcp_client, "get_task", task_id=task_id) for task_id in ids]
        assert result == {"tasks": singles, "total_count": 3}
        assert result["tasks"][0]["description"] == "Holds the marker"
        assert len(result["tasks"][0]["criteria"]) == 1
        assert result["tasks"][0]["dependency_ids"] == [first["id"], second["id"]]

    async def test_id_forms_and_repeats_follow_the_request(self, mcp_client):
        first, second = await setup_tasks(mcp_client)
        ids = [str(second["id"]), float(first["id"]), second["id"]]

        result = await call(mcp_client, "get_task", task_ids=ids)

        assert [task["id"] for task in result["tasks"]] == [
            second["id"], first["id"], second["id"],
        ]
        assert result["total_count"] == 3

    async def test_missing_id_fails_the_whole_call_like_a_single_read(self, mcp_client):
        first, _ = await setup_tasks(mcp_client)

        with pytest.raises(ToolError) as single:
            await call(mcp_client, "get_task", task_id=999999)
        with pytest.raises(ToolError) as several:
            await call(mcp_client, "get_task", task_ids=[first["id"], 999999])

        assert "Task with id 999999 not found" in str(several.value)
        assert str(several.value) == str(single.value)

    @pytest.mark.parametrize("missing", [
        [999999, 2**63], [2**31, 999999], [2**63], [0], [-1],
    ])
    async def test_out_of_range_id_is_not_found(self, mcp_client, missing):
        first, _ = await setup_tasks(mcp_client)

        with pytest.raises(ToolError, match=f"Task with id {missing[0]} not found"):
            await call(mcp_client, "get_task", task_ids=[first["id"], *missing])

    async def test_other_users_task_is_not_found(self, mcp_client, multi_get_app):
        first, _ = await setup_tasks(mcp_client)
        other_id = await create_other_users_task(multi_get_app)

        with pytest.raises(ToolError, match=f"Task with id {other_id} not found"):
            await call(mcp_client, "get_task", task_ids=[first["id"], other_id])

    @pytest.mark.parametrize("arguments", [
        {},
        {"task_id": None, "task_ids": None},
        {"task_id": 1, "task_ids": [1]},
    ])
    async def test_requires_exactly_one_argument(self, mcp_client, arguments):
        with pytest.raises(
            ToolError, match="provide exactly one of task_id or task_ids",
        ):
            await call(mcp_client, "get_task", **arguments)

    @pytest.mark.parametrize("value", [
        [], "1", 1, {"1": 1}, [True], [None], [1.5], ["x"], [[1]],
    ])
    async def test_rejects_invalid_task_ids(self, mcp_client, value):
        with pytest.raises(
            ToolError, match=r"Failed to execute 'get_task': task_ids (?:cannot|must)",
        ):
            await call(mcp_client, "get_task", task_ids=value)

    async def test_caps_the_number_of_ids(self, mcp_client):
        first, _ = await setup_tasks(mcp_client)

        result = await call(mcp_client, "get_task", task_ids=[first["id"]] * 100)
        assert result["total_count"] == 100

        with pytest.raises(ToolError, match="task_ids accepts at most 100 IDs, got 101"):
            await call(mcp_client, "get_task", task_ids=[first["id"]] * 101)

    async def test_reads_tasks_with_one_query(self, mcp_client, multi_get_environment):
        first, second = await setup_tasks(mcp_client)

        with capture_sql(multi_get_environment) as statements:
            await call(mcp_client, "get_task", task_ids=[first["id"], second["id"]])

        reads = [
            row for row in statements
            if re.search(r"\bfrom\s+tasks\b", row["sql"], re.IGNORECASE)
        ]
        assert len(reads) == 1

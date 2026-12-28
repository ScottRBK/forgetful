"""MCP task ID validation cases shared by SQLite and PostgreSQL."""

import pytest
from fastmcp.exceptions import ToolError

from tests.task_action_validation_cases import call, setup_tasks


async def snapshot_plan_tasks(client, plan_id):
    result = await call(client, "query_tasks", plan_id=plan_id)
    return result["tasks"]


class TaskIdValidationCases:
    @pytest.mark.parametrize("value", [True, False, None, "", "1.5", 1.5, [], {}])
    async def test_invalid_delete_task_ids_never_delete(self, mcp_client, value):
        first, _ = await setup_tasks(mcp_client)
        before = await snapshot_plan_tasks(mcp_client, first["plan_id"])

        with pytest.raises(
            ToolError,
            match=r"Failed to execute 'delete_task': task_id (?:cannot|must)",
        ):
            await call(mcp_client, "delete_task", task_id=value)

        assert await snapshot_plan_tasks(mcp_client, first["plan_id"]) == before

    @pytest.mark.parametrize("representation", ["int", "float", "string", "spaced"])
    async def test_delete_task_id_compatibility(self, mcp_client, representation):
        first, second = await setup_tasks(mcp_client)
        task_id = {
            "int": second["id"],
            "float": float(second["id"]),
            "string": str(second["id"]),
            "spaced": f" {second['id']} ",
        }[representation]

        result = await call(mcp_client, "delete_task", task_id=task_id)

        assert result["success"] is True
        remaining = await snapshot_plan_tasks(mcp_client, first["plan_id"])
        assert [task["id"] for task in remaining] == [first["id"]]

"""SQLite coverage for reading several tasks with MCP get_task."""

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from tests.task_action_validation_cases import call, setup_tasks
from tests.task_multi_get_cases import TaskMultiGetCases as Cases

pytestmark = pytest.mark.asyncio


@pytest.fixture
def multi_get_app(sqlite_app):
    return sqlite_app


@pytest.fixture
def multi_get_environment(sqlite_app):
    return SimpleNamespace(adapter=sqlite_app.task_service.task_repo.db_adapter)


class TestMcpTaskMultiGetSqlite(Cases):
    async def test_reads_an_id_above_32_bits(self, mcp_client, multi_get_environment):
        first, second = await setup_tasks(mcp_client)
        async with multi_get_environment.adapter._engine.begin() as connection:
            await connection.execute(
                text("UPDATE tasks SET id = :new WHERE id = :old"),
                {"new": 2**31, "old": second["id"]},
            )

        result = await call(mcp_client, "get_task", task_ids=[2**31, first["id"]])

        assert [task["id"] for task in result["tasks"]] == [2**31, first["id"]]

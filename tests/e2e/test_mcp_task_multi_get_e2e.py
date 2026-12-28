"""PostgreSQL coverage for reading several tasks with MCP get_task."""

from types import SimpleNamespace

import pytest

from tests.task_multi_get_cases import TaskMultiGetCases as Cases

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture
def multi_get_app(postgres_app):
    return postgres_app


@pytest.fixture
def multi_get_environment(postgres_app):
    return SimpleNamespace(adapter=postgres_app.task_service.task_repo.db_adapter)


class TestMcpTaskMultiGetE2e(Cases):
    pass

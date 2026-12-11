"""E2E tests for TaskSummary.dependency_ids on PostgreSQL."""

import pytest

from tests.list_pagination_cases import FixedPaginationEmbeddings
from tests.task_summary_dependency_cases import (
    TaskSummaryDependencyCases,
    TaskSummaryEnvironment,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture(scope="module")
def embedding_adapter():
    return FixedPaginationEmbeddings()


@pytest.fixture(scope="module")
def reranker_adapter():
    return None


@pytest.fixture
def task_summary_env(http_client, mcp_client, postgres_app):
    return TaskSummaryEnvironment(http_client, mcp_client, postgres_app, "Postgres")


class TestPostgresTaskSummaryDependencies(TaskSummaryDependencyCases):
    pass

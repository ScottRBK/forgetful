"""SQLite coverage for MCP task ID argument validation."""

import pytest

from tests.task_id_validation_cases import TaskIdValidationCases as Cases

pytestmark = pytest.mark.asyncio


class TestMcpTaskIdValidationSqlite(Cases):
    pass

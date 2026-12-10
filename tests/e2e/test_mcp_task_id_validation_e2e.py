"""PostgreSQL coverage for MCP task ID argument validation."""

import pytest

from tests.task_id_validation_cases import TaskIdValidationCases as Cases

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


class TestMcpTaskIdValidationE2e(Cases):
    pass

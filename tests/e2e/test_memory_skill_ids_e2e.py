"""Memory ``skill_ids`` on the update path, on PostgreSQL."""

import pytest

from tests.memory_skill_ids_cases import (
    TestMemorySkillIdsMcpContract as TestMemorySkillIdsMcpContract,
)
from tests.memory_skill_ids_cases import (
    TestMemorySkillIdsUpdateContract as TestMemorySkillIdsUpdateContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

"""Id to title resolution for memories and tasks, on PostgreSQL."""

import pytest

from tests.title_lookup_cases import (
    TestMemoryTitleLookupContract as TestMemoryTitleLookupContract,
)
from tests.title_lookup_cases import (
    TestTaskTitleLookupContract as TestTaskTitleLookupContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

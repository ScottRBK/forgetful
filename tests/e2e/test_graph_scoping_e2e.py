"""Graph project scoping on PostgreSQL."""

import pytest

from tests.graph_scoping_cases import (
    TestGraphCollectionBoundsContract as TestGraphCollectionBoundsContract,
)
from tests.graph_scoping_cases import (
    TestGraphProjectScopingContract as TestGraphProjectScopingContract,
)
from tests.graph_scoping_cases import (
    TestMarkObsoleteReasonContract as TestMarkObsoleteReasonContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

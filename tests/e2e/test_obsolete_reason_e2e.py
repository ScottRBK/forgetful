"""Obsolete-reason validation on PostgreSQL."""

import pytest

from tests.obsolete_reason_cases import (
    TestMarkObsoleteReasonContract as TestMarkObsoleteReasonContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

"""Explicit id filtering for the memory and task REST lists, on PostgreSQL."""

import pytest

from tests.id_filter_cases import (
    TestMemoryIdFilterContract as TestMemoryIdFilterContract,
)
from tests.id_filter_cases import TestTaskIdFilterContract as TestTaskIdFilterContract

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

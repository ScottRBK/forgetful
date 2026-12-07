"""The REST write gate, on PostgreSQL."""

import pytest

from tests.write_gate_cases import TestWriteGate as TestWriteGate
from tests.write_gate_cases import (
    test_representative_routes_refuse as test_representative_routes_refuse,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

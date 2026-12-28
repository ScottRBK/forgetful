"""The REST write gate, on PostgreSQL."""

import pytest

from tests.write_gate_cases import TestWriteGate as TestWriteGate
from tests.write_gate_cases import (
    test_representative_routes_refuse as test_representative_routes_refuse,
)
from tests.write_gate_cases import (
    test_session_writes_refused_and_reads_available as test_session_writes_refused_and_reads_available,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]
SETTINGS_OVERRIDE = {"SESSIONS_ENABLED": True}

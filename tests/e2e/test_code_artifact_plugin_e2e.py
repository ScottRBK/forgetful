"""Identical Code Artifact Plugin contracts on native PostgreSQL."""

import pytest

from tests.code_artifact_plugin_cases import (
    TestCodeArtifactPluginPersistence as TestCodeArtifactPluginPersistence,
)
from tests.code_artifact_plugin_cases import (
    artifact_store as artifact_store,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture
def reference_db(db_adapter):
    return db_adapter

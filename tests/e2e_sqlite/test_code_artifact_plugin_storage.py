"""Code Artifact Plugin contracts on file-backed SQLite."""

import pytest

from app.config.settings import settings
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from tests.code_artifact_plugin_cases import (
    TestCodeArtifactPluginPersistence as TestCodeArtifactPluginPersistence,
)
from tests.code_artifact_plugin_cases import (
    artifact_store as artifact_store,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def reference_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE", "SQLite")
    monkeypatch.setattr(settings, "SQLITE_MEMORY", False)
    monkeypatch.setattr(settings, "SQLITE_PATH", str(tmp_path / "code-artifact-policy.db"))
    adapter = SqliteDatabaseAdapter()
    await adapter.init_db()
    try:
        yield adapter
    finally:
        await adapter.dispose()

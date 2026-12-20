"""File Plugin contracts on file-backed SQLite."""

import pytest

from app.config.settings import settings
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from tests.file_plugin_cases import (
    TestFilePluginPersistence as TestFilePluginPersistence,
)
from tests.file_plugin_cases import (
    file_store as file_store,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def reference_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE", "SQLite")
    monkeypatch.setattr(settings, "SQLITE_MEMORY", False)
    monkeypatch.setattr(settings, "SQLITE_PATH", str(tmp_path / "file-policy.db"))
    monkeypatch.setattr(settings, "FILES_ENABLED", True)
    adapter = SqliteDatabaseAdapter()
    await adapter.init_db()
    try:
        yield adapter
    finally:
        await adapter.dispose()

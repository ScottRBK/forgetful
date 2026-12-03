"""Identical File Plugin contracts on native PostgreSQL."""

import pytest

from tests.file_plugin_cases import (
    TestFilePluginPersistence as TestFilePluginPersistence,
)
from tests.file_plugin_cases import (
    file_store as file_store,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture
def reference_db(db_adapter, monkeypatch):
    from app.config.settings import settings

    monkeypatch.setattr(settings, "FILES_ENABLED", True)
    return db_adapter

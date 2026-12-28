"""Identical Skill Plugin contracts on native PostgreSQL."""

import pytest

from tests.skill_plugin_cases import (
    TestSkillPluginPersistence as TestSkillPluginPersistence,
)
from tests.skill_plugin_cases import (
    skill_store as skill_store,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture
def reference_db(db_adapter):
    return db_adapter

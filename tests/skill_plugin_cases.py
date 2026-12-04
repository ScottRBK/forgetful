"""The same Skill Plugin persistence contracts run on file-backed SQLite and PostgreSQL.

The SQLite integration tier proves the plugin contract. This tier proves the same
behaviour on the Postgres repository, where skills carry an embedding and stored
columns differ, so change detection and rejection round-trip through different code.

The e2e HTTP app builds services without write plugins, so these tests wire the
plugin onto the repository directly rather than assuming transport coverage implies
backend coverage.
"""

import uuid

import pytest

from app.exceptions import WritePluginRejectedError, WritePluginUnavailableError
from app.models.skill_models import SkillCreate, SkillUpdate
from app.models.user_models import UserCreate
from app.models.write_plugin_models import PluginWarning, WriteDecision
from app.protocols.write_plugin_protocol import SkillPlugin
from app.repositories.sqlite.skill_repository import SqliteSkillRepository
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.user_repository import SqliteUserRepository
from app.services.skill_service import SkillService
from app.services.skill_write_plugin_service import SkillWritePluginService
from app.services.user_service import UserService

pytestmark = pytest.mark.asyncio


def candidate(**changes) -> SkillCreate:
    base = {
        "name": "storage-skill",
        "description": "Skill under a plugin",
        "content": "# Skill\n\n1. Do the thing.\n",
        "tags": [],
        "importance": 7,
    }
    base.update(changes)
    return SkillCreate(**base)


class Recorder:
    """Records operations and returns a scripted decision."""

    def __init__(self, decision: WriteDecision | None = None, *, raises: bool = False):
        self.decision = decision or WriteDecision(outcome="allow")
        self.raises = raises
        self.calls: list[str] = []

    async def before(self, request):
        self.calls.append(request.operation)
        if self.raises:
            raise RuntimeError("SECRET")
        return self.decision

    async def after(self, request):
        self.calls.append(f"after:{request.operation}")
        return (
            PluginWarning(message="Catalogue notified.", code="catalogue")
            if ("after_warn" in getattr(request.saved, "tags", []))
            else None
        )


@pytest.fixture
async def skill_store(reference_db, embedding_adapter, monkeypatch):
    from types import SimpleNamespace

    from app.config.settings import settings

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    if isinstance(reference_db, SqliteDatabaseAdapter):
        from app.repositories.postgres.skill_repository import (
            PostgresSkillRepository as _PgSkillRepository,
        )
        from app.repositories.postgres.user_repository import (
            PostgresUserRepository as _PgUserRepository,
        )

        _ = (_PgSkillRepository, _PgUserRepository)
        skill_repo = SqliteSkillRepository(
            reference_db, embedding_adapter=embedding_adapter,
        )
        user_repo = SqliteUserRepository(reference_db)
    else:
        from app.repositories.postgres.skill_repository import PostgresSkillRepository
        from app.repositories.postgres.user_repository import PostgresUserRepository

        skill_repo = PostgresSkillRepository(
            reference_db, embedding_adapter=embedding_adapter,
        )
        user_repo = PostgresUserRepository(reference_db)
    user = await UserService(user_repo).get_or_create_user(
        UserCreate(
            external_id=f"skill-plugin-{uuid.uuid4()}",
            name="Skill plugin",
            email=f"sp-{uuid.uuid4()}@example.com",
        ),
    )

    def service(recorder: Recorder | None = None, mode: str = "enforce"):
        plugin = None
        if recorder is not None:
            plugin = SkillWritePluginService(
                SkillPlugin(
                    before_save={
                        "create": recorder.before,
                        "update": recorder.before,
                        "delete": recorder.before,
                    },
                    after_save={"create": recorder.after, "update": recorder.after},
                ),
                mode=mode,
            )
        return SkillService(skill_repo, write_plugin=plugin)

    yield SimpleNamespace(service=service, user_id=user.id)


class TestSkillPluginPersistence:
    async def test_allow_creates_without_warnings(self, skill_store):
        store = skill_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_skill(store.user_id, candidate())

        assert result.plugin_warnings == []
        assert result.skill.id is not None
        assert recorder.calls == ["create", "after:create"]

    async def test_reject_blocks_the_write(self, skill_store):
        store = skill_store
        recorder = Recorder(
            WriteDecision(outcome="reject", message="Remove the blocked tag."),
        )
        service = store.service(recorder)

        with pytest.raises(WritePluginRejectedError, match="Remove the blocked tag"):
            await service.create_skill(store.user_id, candidate(tags=["blocked"]))

        assert await service.list_skills(user_id=store.user_id) == []

    async def test_noop_update_skips_the_plugin(self, skill_store):
        """Resending the stored values must read as unchanged on both backends."""
        store = skill_store
        recorder = Recorder()
        service = store.service(recorder)
        created = await service.create_skill(store.user_id, candidate(tags=["keep"]))

        recorder.calls.clear()
        result = await service.update_skill(
            store.user_id,
            created.skill.id,
            SkillUpdate(description="Skill under a plugin", tags=["keep"]),
        )

        assert recorder.calls == []
        assert result.plugin_warnings == []
        assert result.skill.description == "Skill under a plugin"

    async def test_warn_mode_downgrades_rejection(self, skill_store):
        store = skill_store
        recorder = Recorder(
            WriteDecision(outcome="reject", message="Blocked, but warned."),
        )
        service = store.service(recorder, mode="warn")

        result = await service.create_skill(store.user_id, candidate(tags=["blocked"]))

        assert result.plugin_warnings[0].outcome == "warn"
        assert result.skill.id is not None

    async def test_unavailable_before_save_blocks_in_enforce_mode(self, skill_store):
        store = skill_store
        recorder = Recorder(raises=True)
        service = store.service(recorder)

        with pytest.raises(WritePluginUnavailableError):
            await service.create_skill(store.user_id, candidate())

        assert await service.list_skills(user_id=store.user_id) == []

    async def test_delete_reject_leaves_the_skill(self, skill_store):
        store = skill_store
        created_service = store.service(None)
        created = await created_service.create_skill(store.user_id, candidate())

        recorder = Recorder(WriteDecision(outcome="reject", message="Keep it"))
        service = store.service(recorder)
        with pytest.raises(WritePluginRejectedError):
            await service.delete_skill(store.user_id, created.skill.id)

        still_there = await created_service.get_skill(store.user_id, created.skill.id)
        assert still_there.id == created.skill.id

    async def test_after_save_warning_survives(self, skill_store):
        store = skill_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_skill(
            store.user_id, candidate(tags=["after_warn"]),
        )

        assert result.plugin_warnings[0].code == "catalogue"
        assert result.skill.id is not None

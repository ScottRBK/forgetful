"""The same Code Artifact Plugin persistence contracts run on file-backed SQLite and PostgreSQL.

The SQLite integration tier proves the plugin contract. These tests prove the same
behaviour on the Postgres repository, where column types and array handling differ
from SQLite, so no-op detection and rejection round-trip through different code.

The e2e HTTP app builds services without write plugins, so these tests wire the
plugin onto the repository directly rather than assuming transport coverage implies
backend parity.
"""

import uuid

import pytest

from app.bootstrap import create_repositories
from app.exceptions import WritePluginRejectedError, WritePluginUnavailableError
from app.models.code_artifact_models import CodeArtifactCreate, CodeArtifactUpdate
from app.models.user_models import UserCreate
from app.models.write_plugin_models import PluginWarning, WriteDecision
from app.protocols.write_plugin_protocol import CodeArtifactPlugin
from app.services.code_artifact_service import CodeArtifactService
from app.services.code_artifact_write_plugin_service import (
    CodeArtifactWritePluginService,
)
from app.services.user_service import UserService

pytestmark = pytest.mark.asyncio


def candidate(**changes) -> CodeArtifactCreate:
    base = {
        "title": "Storage artifact",
        "description": "Artifact under a plugin",
        "code": "def pg_helper():\n    return 1\n",
        "language": "python",
        "tags": [],
    }
    base.update(changes)
    return CodeArtifactCreate(**base)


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
        return PluginWarning(message="Indexer notified.", code="indexer") if (
            "after_warn" in getattr(request.saved, "tags", [])
        ) else None


@pytest.fixture
async def artifact_store(reference_db):
    repos = create_repositories(reference_db, None, None)
    user = await UserService(repos["user"]).get_or_create_user(UserCreate(
        external_id=f"artifact-plugin-{uuid.uuid4()}", name="Artifact plugin",
        email=f"ap-{uuid.uuid4()}@example.com",
    ))

    def service(recorder: Recorder | None = None, mode: str = "enforce"):
        plugin = None
        if recorder is not None:
            plugin = CodeArtifactWritePluginService(
                CodeArtifactPlugin(
                    before_save={
                        "create": recorder.before, "update": recorder.before,
                        "delete": recorder.before,
                    },
                    after_save={"create": recorder.after, "update": recorder.after},
                ),
                mode=mode,
            )
        return CodeArtifactService(repos["code_artifact"], write_plugin=plugin)

    from types import SimpleNamespace
    yield SimpleNamespace(repo=repos["code_artifact"], user_id=user.id, service=service)


class TestCodeArtifactPluginPersistence:
    async def test_allow_creates_without_warnings(self, artifact_store):
        store = artifact_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_code_artifact(store.user_id, candidate())

        assert result.plugin_warnings == []
        assert result.artifact.id is not None
        assert recorder.calls == ["create", "after:create"]

    async def test_reject_blocks_the_write(self, artifact_store):
        store = artifact_store
        recorder = Recorder(WriteDecision(outcome="reject", message="Remove the blocked tag."))
        service = store.service(recorder)

        with pytest.raises(WritePluginRejectedError, match="Remove the blocked tag"):
            await service.create_code_artifact(store.user_id, candidate(tags=["blocked"]))

        assert await service.list_code_artifacts(user_id=store.user_id) == []

    async def test_noop_update_skips_the_plugin(self, artifact_store):
        """Array tags round-trip; resending them must read as unchanged."""
        store = artifact_store
        recorder = Recorder()
        service = store.service(recorder)
        created = await service.create_code_artifact(store.user_id, candidate(tags=["keep"]))

        recorder.calls.clear()
        result = await service.update_code_artifact(
            store.user_id, created.artifact.id,
            CodeArtifactUpdate(description="Artifact under a plugin", tags=["keep"]),
        )

        assert recorder.calls == []
        assert result.plugin_warnings == []
        assert result.artifact.description == "Artifact under a plugin"

    async def test_warn_mode_downgrades_rejection(self, artifact_store):
        store = artifact_store
        recorder = Recorder(WriteDecision(outcome="reject", message="Blocked, but warned."))
        service = store.service(recorder, mode="warn")

        result = await service.create_code_artifact(store.user_id, candidate(tags=["blocked"]))

        assert result.plugin_warnings[0].outcome == "warn"
        assert result.artifact.id is not None

    async def test_unavailable_before_save_blocks_in_enforce_mode(self, artifact_store):
        store = artifact_store
        recorder = Recorder(raises=True)
        service = store.service(recorder)

        with pytest.raises(WritePluginUnavailableError):
            await service.create_code_artifact(store.user_id, candidate())

        assert await service.list_code_artifacts(user_id=store.user_id) == []

    async def test_delete_reject_leaves_the_artifact(self, artifact_store):
        store = artifact_store
        created_service = store.service(None)
        created = await created_service.create_code_artifact(store.user_id, candidate())

        recorder = Recorder(WriteDecision(outcome="reject", message="Keep it"))
        service = store.service(recorder)
        with pytest.raises(WritePluginRejectedError):
            await service.delete_code_artifact(store.user_id, created.artifact.id)

        still_there = await created_service.get_code_artifact(store.user_id, created.artifact.id)
        assert still_there.id == created.artifact.id

    async def test_after_save_warning_survives(self, artifact_store):
        store = artifact_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_code_artifact(store.user_id, candidate(tags=["after_warn"]))

        assert result.plugin_warnings[0].code == "indexer"
        assert result.artifact.id is not None

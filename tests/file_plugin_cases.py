"""The same File Plugin persistence contracts run on file-backed SQLite and PostgreSQL.

The SQLite integration tier proves the plugin contract. These tests prove the same
behaviour on the Postgres repository, where binary content and tags round-trip
through different column types than SQLite, so no-op detection and rejection
round-trip through different code.

The e2e HTTP app builds FileService without a write plugin, so these tests wire the
plugin onto the repository directly rather than assuming transport coverage implies
backend parity.
"""

import uuid

import pytest

from app.bootstrap import create_repositories
from app.exceptions import WritePluginRejectedError, WritePluginUnavailableError
from app.models.file_models import FileCreate, FileUpdate
from app.models.user_models import UserCreate
from app.models.write_plugin_models import PluginWarning, WriteDecision
from app.protocols.write_plugin_protocol import FilePlugin
from app.services.file_service import FileService
from app.services.file_write_plugin_service import FileWritePluginService
from app.services.user_service import UserService

pytestmark = pytest.mark.asyncio

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


def candidate(**changes) -> FileCreate:
    base = {
        "filename": "logo.png",
        "description": "Logo under a plugin",
        "data": PNG,
        "mime_type": "image/png",
        "tags": [],
    }
    base.update(changes)
    return FileCreate(**base)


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
        return PluginWarning(message="Post-save check.", code="post") if (
            "after_warn" in getattr(request.saved, "tags", [])
        ) else None


@pytest.fixture
async def file_store(reference_db):
    repos = create_repositories(reference_db, None, None)
    user = await UserService(repos["user"]).get_or_create_user(UserCreate(
        external_id=f"file-plugin-{uuid.uuid4()}", name="File plugin",
        email=f"fp-{uuid.uuid4()}@example.com",
    ))

    def service(recorder: Recorder | None = None, mode: str = "enforce"):
        plugin = None
        if recorder is not None:
            plugin = FileWritePluginService(
                FilePlugin(
                    before_save={
                        "create": recorder.before, "update": recorder.before,
                        "delete": recorder.before,
                    },
                    after_save={"create": recorder.after, "update": recorder.after},
                ),
                mode=mode,
            )
        return FileService(repos["file"], write_plugin=plugin)

    from types import SimpleNamespace
    yield SimpleNamespace(repo=repos["file"], user_id=user.id, service=service)


class TestFilePluginPersistence:
    async def test_allow_creates_without_warnings(self, file_store):
        store = file_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_file(store.user_id, candidate())

        assert result.plugin_warnings == []
        assert result.file.id is not None
        assert recorder.calls == ["create", "after:create"]

    async def test_reject_blocks_the_write(self, file_store):
        store = file_store
        recorder = Recorder(WriteDecision(outcome="reject", message="Remove the blocked tag."))
        service = store.service(recorder)

        with pytest.raises(WritePluginRejectedError, match="Remove the blocked tag"):
            await service.create_file(store.user_id, candidate(tags=["blocked"]))

        assert await service.list_files(user_id=store.user_id) == []

    async def test_noop_update_skips_the_plugin(self, file_store):
        """Tags round-trip; resending them must read as unchanged."""
        store = file_store
        recorder = Recorder()
        service = store.service(recorder)
        created = await service.create_file(store.user_id, candidate(tags=["keep"]))

        recorder.calls.clear()
        result = await service.update_file(
            store.user_id, created.file.id,
            FileUpdate(description="Logo under a plugin", tags=["keep"]),
        )

        assert recorder.calls == []
        assert result.plugin_warnings == []
        assert result.file.description == "Logo under a plugin"

    async def test_warn_mode_downgrades_rejection(self, file_store):
        store = file_store
        recorder = Recorder(WriteDecision(outcome="reject", message="Blocked, but warned."))
        service = store.service(recorder, mode="warn")

        result = await service.create_file(store.user_id, candidate(tags=["blocked"]))

        assert result.plugin_warnings[0].outcome == "warn"
        assert result.file.id is not None

    async def test_unavailable_before_save_blocks_in_enforce_mode(self, file_store):
        store = file_store
        recorder = Recorder(raises=True)
        service = store.service(recorder)

        with pytest.raises(WritePluginUnavailableError):
            await service.create_file(store.user_id, candidate())

        assert await service.list_files(user_id=store.user_id) == []

    async def test_delete_reject_leaves_the_file(self, file_store):
        store = file_store
        created_service = store.service(None)
        created = await created_service.create_file(store.user_id, candidate())

        recorder = Recorder(WriteDecision(outcome="reject", message="Keep it"))
        service = store.service(recorder)
        with pytest.raises(WritePluginRejectedError):
            await service.delete_file(store.user_id, created.file.id)

        still_there = await created_service.get_file(store.user_id, created.file.id)
        assert still_there.id == created.file.id

    async def test_after_save_warning_survives(self, file_store):
        store = file_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_file(store.user_id, candidate(tags=["after_warn"]))

        assert result.plugin_warnings[0].code == "post"
        assert result.file.id is not None

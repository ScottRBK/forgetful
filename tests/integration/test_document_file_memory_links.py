"""Integration tests for the document and file memory-link queries.

Both queries run against the real SQLite repository rather than a stub, because
the ownership filter is the part that matters and a stub would not exercise it.
"""
import pytest

from app.config.settings import settings
from app.exceptions import NotFoundError
from app.models.document_models import DocumentCreate
from app.models.file_models import FileCreate
from app.models.memory_models import MemoryCreate
from app.models.user_models import UserCreate
from app.repositories.sqlite.document_repository import SqliteDocumentRepository
from app.repositories.sqlite.file_repository import SqliteFileRepository
from app.repositories.sqlite.memory_repository import SqliteMemoryRepository
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.user_repository import SqliteUserRepository
from app.services.document_service import DocumentService
from app.services.file_service import FileService
from app.services.memory_service import MemoryService
from app.services.user_service import UserService


class RecordingEmbeddings:
    async def generate_embedding(self, text):
        return [1.0] + [0.0] * (settings.EMBEDDING_DIMENSIONS - 1)


def memory(title, **changes):
    return MemoryCreate(**({
        "title": title,
        "content": f"Content for {title}",
        "context": "Testing link queries",
        "keywords": [],
        "tags": [],
    } | changes))


@pytest.fixture
async def link_store(sqlite_runtime_settings, monkeypatch):
    from app.config.settings import settings as live_settings

    monkeypatch.setattr(live_settings, "ACTIVITY_TRACK_READS", False)
    db = SqliteDatabaseAdapter()
    await db.init_db()
    users = UserService(SqliteUserRepository(db))
    try:
        owner = await users.get_or_create_user(
            UserCreate(external_id="link-owner", name="Owner", email="owner@example.com"),
        )
        other = await users.get_or_create_user(
            UserCreate(external_id="link-other", name="Other", email="other@example.com"),
        )
        yield (
            DocumentService(SqliteDocumentRepository(db)),
            FileService(SqliteFileRepository(db)),
            MemoryService(SqliteMemoryRepository(db, RecordingEmbeddings())),
            owner.id,
            other.id,
        )
    finally:
        await db.dispose()


async def _document(document_service, user_id, title="A document"):
    return (await document_service.create_document(user_id, DocumentCreate(
        title=title, description="For link tests", content="# Body\n", tags=[],
    ))).document


async def _file(file_service, user_id, filename="notes.txt"):
    return await file_service.create_file(user_id, FileCreate(
        filename=filename,
        description="For link tests",
        data="aGVsbG8=",
        mime_type="text/plain",
        tags=[],
    ))


async def test_document_memories_returns_linked_memories(link_store):
    document_service, _, memory_service, user_id, _ = link_store
    document = await _document(document_service, user_id)
    first = (await memory_service.create_memory(
        user_id, memory("First note", document_ids=[document.id]),
    )).memory
    second = (await memory_service.create_memory(
        user_id, memory("Second note", document_ids=[document.id]),
    )).memory
    await memory_service.create_memory(user_id, memory("Unrelated note"))

    memory_ids, count, memories = await document_service.get_document_memories(
        user_id, document.id,
    )

    assert count == 2
    assert memory_ids == sorted([first.id, second.id])
    assert memories == [
        (first.id, "First note"),
        (second.id, "Second note"),
    ]


async def test_file_memories_returns_linked_memories(link_store):
    _, file_service, memory_service, user_id, _ = link_store
    stored = await _file(file_service, user_id)
    linked = (await memory_service.create_memory(
        user_id, memory("Note about the file", file_ids=[stored.id]),
    )).memory
    await memory_service.create_memory(user_id, memory("Unrelated note"))

    memory_ids, count, memories = await file_service.get_file_memories(
        user_id, stored.id,
    )

    assert count == 1
    assert memory_ids == [linked.id]
    assert memories == [(linked.id, "Note about the file")]


async def test_document_with_no_linked_memories_returns_empty(link_store):
    document_service, _, _, user_id, _ = link_store
    document = await _document(document_service, user_id)

    memory_ids, count, memories = await document_service.get_document_memories(
        user_id, document.id,
    )

    assert memory_ids == []
    assert count == 0
    assert memories == []


async def test_file_with_no_linked_memories_returns_empty(link_store):
    _, file_service, _, user_id, _ = link_store
    stored = await _file(file_service, user_id)

    memory_ids, count, memories = await file_service.get_file_memories(
        user_id, stored.id,
    )

    assert memory_ids == []
    assert count == 0
    assert memories == []


async def test_nonexistent_document_raises_not_found(link_store):
    document_service, _, _, user_id, _ = link_store

    with pytest.raises(NotFoundError):
        await document_service.get_document_memories(user_id, 999999)


async def test_nonexistent_file_raises_not_found(link_store):
    _, file_service, _, user_id, _ = link_store

    with pytest.raises(NotFoundError):
        await file_service.get_file_memories(user_id, 999999)


async def test_another_users_document_memories_are_not_reachable(link_store):
    document_service, _, memory_service, owner_id, other_id = link_store
    document = await _document(document_service, owner_id, title="Owner document")
    await memory_service.create_memory(
        owner_id, memory("Owner secret", document_ids=[document.id]),
    )

    with pytest.raises(NotFoundError):
        await document_service.get_document_memories(other_id, document.id)


async def test_another_users_file_memories_are_not_reachable(link_store):
    _, file_service, memory_service, owner_id, other_id = link_store
    stored = await _file(file_service, owner_id, filename="owner.txt")
    await memory_service.create_memory(
        owner_id, memory("Owner secret", file_ids=[stored.id]),
    )

    with pytest.raises(NotFoundError):
        await file_service.get_file_memories(other_id, stored.id)

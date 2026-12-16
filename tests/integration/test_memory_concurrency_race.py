"""The repository compare-and-swap race on memory update.

The service check and the repository CAS are two different guards. The service
check compares the caller's token with the version it reads; the CAS compares
the version the service read with the version still stored when the UPDATE
runs. A concurrent write that lands between those two moments passes the first
guard and must be stopped by the second.

The concurrent writer is simulated at the repository boundary in the test
only: the wrapper performs its own update first, then delegates the service's
call with the now-stale snapshot. No production code is restructured to make
this reachable.
"""

import hashlib
import random
from uuid import uuid4

import pytest

from app.exceptions import ConflictError
from app.models.memory_models import MemoryCreate, MemoryUpdate
from app.models.user_models import UserCreate
from app.repositories.sqlite.memory_repository import SqliteMemoryRepository
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.user_repository import SqliteUserRepository
from app.services.memory_service import MemoryService
from app.services.user_service import UserService


class FakeEmbeddings:
    def __init__(self, dimensions: int = 384):
        self.dimensions = dimensions

    async def generate_embedding(self, text: str) -> list[float]:
        seed = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        vector = [rng.random() for _ in range(self.dimensions)]
        magnitude = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / magnitude for value in vector]


@pytest.fixture
async def memory_stack(sqlite_runtime_settings):
    db = SqliteDatabaseAdapter()
    await db.init_db()
    repo = SqliteMemoryRepository(db, embedding_adapter=FakeEmbeddings())
    user = await UserService(SqliteUserRepository(db)).get_or_create_user(
        UserCreate(
            external_id=f"race-{uuid4()}",
            name="Race Tester",
            email="race@example.com",
        ),
    )
    service = MemoryService(repo)
    created = await service.create_memory(
        user_id=user.id,
        memory_data=MemoryCreate(
            title="Race target",
            content="Original content for the race test.",
            context="Concurrency race test",
            keywords=["race"],
            tags=["race"],
            importance=7,
        ),
    )
    try:
        yield repo, service, user.id, created.memory
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_cas_rejects_write_that_raced_past_the_service_check(memory_stack):
    """Service check passes, concurrent write lands, repository CAS refuses."""
    repo, service, user_id, memory = memory_stack
    read_version = memory.version
    original_update = repo.update_memory

    async def racing_update(user_id, memory_id, updated_memory, existing_memory, search_fields_changed):
        # The concurrent writer: reads the current row and wins the race.
        fresh = await repo.get_memory_by_id(user_id=user_id, memory_id=memory_id)
        await original_update(
            user_id,
            memory_id,
            MemoryUpdate(title="Concurrent writer wins"),
            fresh,
            False,
        )
        # The service's own write now arrives holding the stale snapshot.
        return await original_update(
            user_id,
            memory_id,
            updated_memory,
            existing_memory,
            search_fields_changed,
        )

    repo.update_memory = racing_update
    try:
        with pytest.raises(ConflictError, match="version conflict"):
            await service.update_memory(
                user_id=user_id,
                memory_id=memory.id,
                updated_memory=MemoryUpdate(title="Losing writer", version=read_version),
            )
    finally:
        repo.update_memory = original_update

    stored = await repo.get_memory_by_id(user_id=user_id, memory_id=memory.id)
    assert stored.title == "Concurrent writer wins"
    assert stored.version == read_version + 1

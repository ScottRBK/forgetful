"""The repository compare-and-swap race on memory update, on PostgreSQL.

Same shape as the SQLite integration race test: a concurrent writer simulated
at the repository boundary lands between the service read and the service
write, and the CAS must refuse the stale snapshot.
"""

from uuid import uuid4

import pytest

from app.exceptions import ConflictError
from app.models.memory_models import MemoryCreate, MemoryUpdate
from app.models.user_models import UserCreate
from app.repositories.postgres.memory_repository import PostgresMemoryRepository
from app.repositories.postgres.user_repository import PostgresUserRepository
from app.services.memory_service import MemoryService
from app.services.user_service import UserService

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.mark.e2e
async def test_cas_rejects_write_that_raced_past_the_service_check(
    db_adapter, embedding_adapter, clean_database,
):
    repo = PostgresMemoryRepository(
        db_adapter=db_adapter,
        embedding_adapter=embedding_adapter,
        rerank_adapter=None,
    )
    user = await UserService(PostgresUserRepository(db_adapter)).get_or_create_user(
        UserCreate(
            external_id=f"race-pg-{uuid4()}",
            name="Race Tester",
            email="race-pg@example.com",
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
    read_version = created.memory.version
    original_update = repo.update_memory

    async def racing_update(user_id, memory_id, updated_memory, existing_memory, search_fields_changed):
        fresh = await repo.get_memory_by_id(user_id=user_id, memory_id=memory_id)
        await original_update(
            user_id,
            memory_id,
            MemoryUpdate(title="Concurrent writer wins"),
            fresh,
            False,
        )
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
                user_id=user.id,
                memory_id=created.memory.id,
                updated_memory=MemoryUpdate(title="Losing writer", version=read_version),
            )
    finally:
        repo.update_memory = original_update

    stored = await repo.get_memory_by_id(user_id=user.id, memory_id=created.memory.id)
    assert stored.title == "Concurrent writer wins"
    assert stored.version == read_version + 1

"""The in-memory fakes implement the batched id-to-title lookup like the real backends.

Before this, ``InMemoryMemoryRepository`` and ``InMemoryTaskRepository`` inherited the
protocol ellipsis and returned ``None`` where the real repositories return entries or
an empty list.
"""

from uuid import uuid4

import pytest

from app.models.memory_models import MemoryCreate
from app.models.plan_models import TaskCreate
from tests.integration.conftest import InMemoryMemoryRepository, InMemoryTaskRepository


@pytest.mark.asyncio
async def test_in_memory_memory_lookup_mirrors_the_real_repository():
    repo = InMemoryMemoryRepository()
    user_id = uuid4()
    other_id = uuid4()
    first = await repo.create_memory(
        user_id=user_id,
        memory=MemoryCreate(
            title="Fake one", content="c", context="ctx",
            keywords=["k"], tags=["t"], importance=5,
        ),
    )
    second = await repo.create_memory(
        user_id=user_id,
        memory=MemoryCreate(
            title="Fake two", content="c", context="ctx",
            keywords=["k"], tags=["t"], importance=5,
        ),
    )
    foreign = await repo.create_memory(
        user_id=other_id,
        memory=MemoryCreate(
            title="Foreign", content="c", context="ctx",
            keywords=["k"], tags=["t"], importance=5,
        ),
    )

    assert await repo.list_titles_by_ids(user_id, []) == []
    entries = await repo.list_titles_by_ids(
        user_id, [second.id, first.id, foreign.id, second.id],
    )
    assert [(entry.id, entry.title) for entry in entries] == [
        (second.id, "Fake two"),
        (first.id, "Fake one"),
        (second.id, "Fake two"),
    ]


@pytest.mark.asyncio
async def test_in_memory_task_lookup_mirrors_the_real_repository():
    repo = InMemoryTaskRepository()
    user_id = uuid4()
    other_id = uuid4()
    first = await repo.create_task(
        user_id=user_id,
        task_data=TaskCreate(plan_id=1, title="Fake task one"),
    )
    second = await repo.create_task(
        user_id=user_id,
        task_data=TaskCreate(plan_id=2, title="Fake task two"),
    )
    foreign = await repo.create_task(
        user_id=other_id,
        task_data=TaskCreate(plan_id=1, title="Foreign task"),
    )

    assert await repo.list_titles_by_ids(user_id, []) == []
    entries = await repo.list_titles_by_ids(
        user_id, [second.id, first.id, foreign.id, second.id],
    )
    assert [(entry.id, entry.title) for entry in entries] == [
        (second.id, "Fake task two"),
        (first.id, "Fake task one"),
        (second.id, "Fake task two"),
    ]

"""SQLite: batched blocked-state lookup in list_tasks and list_tasks_for_user.

Inspired by ScottRBK/forgetful#291 (twstagg): prove SELECT count stays O(1) in edges.
"""

import re
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.config.settings import settings
from app.models.plan_models import TaskCreate, TaskState
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import (
    PlansTable,
    ProjectsTable,
    TaskDependenciesTable,
    UsersTable,
)
from app.repositories.sqlite.task_repository import SqliteTaskRepository

BLOCKED_STATE_BATCH_SQL = re.compile(
    r"\s*select\s+tasks\.id\s*,\s*tasks\.state\s+from\s+tasks\s+where\s+tasks\.user_id\b",
    re.IGNORECASE,
)


@contextmanager
def capture_statements(db_adapter):
    captured = []

    def listener(connection, cursor, statement, parameters, context, executemany):
        captured.append(statement)

    engine = db_adapter._engine.sync_engine
    event.listen(engine, "before_cursor_execute", listener)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", listener)


def select_statements(captured):
    return [s for s in captured if s.lstrip().upper().startswith("SELECT")]


def blocked_state_batch_selects(captured):
    return [s for s in select_statements(captured) if BLOCKED_STATE_BATCH_SQL.match(s)]


@pytest.fixture
async def repo_and_db():
    original = (settings.DATABASE, settings.SQLITE_MEMORY)
    settings.DATABASE = "SQLite"
    settings.SQLITE_MEMORY = True
    db_adapter = SqliteDatabaseAdapter()
    await db_adapter.init_db()
    repo = SqliteTaskRepository(db_adapter=db_adapter)
    try:
        yield repo, db_adapter
    finally:
        await db_adapter.dispose()
        settings.DATABASE, settings.SQLITE_MEMORY = original


async def _seed_plan(repo, db_adapter, user_id, task_count: int, label: str):
    """Create one plan whose tasks[1:] each depend on tasks[0]."""
    async with db_adapter.system_session() as session:
        project = ProjectsTable(
            user_id=str(user_id), name=f"Project {label}",
            description="blocked batch test",
        )
        session.add(project)
        await session.flush()
        plan = PlansTable(
            user_id=str(user_id), project_id=project.id, title=f"Plan {label}",
        )
        session.add(plan)
        await session.flush()
        plan_id = plan.id

    tasks = [
        await repo.create_task(user_id, TaskCreate(title=f"{label} task {i}", plan_id=plan_id))
        for i in range(task_count)
    ]
    for dependent in tasks[1:]:
        await repo.add_dependency(user_id, dependent.id, tasks[0].id)
    return plan_id, tasks


async def _seed_user_and_two_plans(repo, db_adapter, user_id):
    async with db_adapter.system_session() as session:
        session.add(UsersTable(
            id=str(user_id), external_id=f"ext-{user_id}",
            name="User", email=f"{user_id}@example.test",
        ))
    small_plan, small_tasks = await _seed_plan(repo, db_adapter, user_id, 2, "small")
    big_plan, big_tasks = await _seed_plan(repo, db_adapter, user_id, 6, "big")
    return (small_plan, small_tasks), (big_plan, big_tasks)


def _expected_dependency_ids(tasks):
    return {tasks[0].id: [], **{t.id: [tasks[0].id] for t in tasks[1:]}}


@pytest.mark.asyncio
async def test_list_blocked_lookup_count_does_not_grow_with_tasks(repo_and_db):
    """list_tasks and list_tasks_for_user batch blocked-state lookups."""
    repo, db = repo_and_db
    user_id = uuid4()
    (small_plan, small_tasks), (big_plan, big_tasks) = await _seed_user_and_two_plans(
        repo, db, user_id,
    )

    with capture_statements(db) as captured_small:
        small = await repo.list_tasks(user_id, small_plan)
    with capture_statements(db) as captured_big:
        big = await repo.list_tasks(user_id, big_plan)

    assert {s.id: s.dependency_ids for s in small} == _expected_dependency_ids(small_tasks)
    assert {s.id: s.dependency_ids for s in big} == _expected_dependency_ids(big_tasks)
    for dep_ids in (s.dependency_ids for s in small + big):
        assert dep_ids == sorted(dep_ids)

    by_id = {s.id: s for s in big}
    assert by_id[big_tasks[0].id].blocked is False
    assert all(by_id[t.id].blocked for t in big_tasks[1:])

    small_selects = select_statements(captured_small)
    big_selects = select_statements(captured_big)
    assert len(blocked_state_batch_selects(captured_small)) == 1, small_selects
    assert len(blocked_state_batch_selects(captured_big)) == 1, big_selects
    assert len(big_selects) == len(small_selects), (
        f"list_tasks SELECT count grew with tasks: 2 tasks -> {len(small_selects)}, "
        f"6 tasks -> {len(big_selects)}; big statements:\n" + "\n---\n".join(big_selects)
    )

    with capture_statements(db) as captured_small_user:
        small_for_user = await repo.list_tasks_for_user(user_id, plan_ids=[small_plan])
    with capture_statements(db) as captured_big_user:
        big_for_user = await repo.list_tasks_for_user(user_id, plan_ids=[big_plan])

    assert {s.id: s.dependency_ids for s in small_for_user} == _expected_dependency_ids(
        small_tasks,
    )
    assert {s.id: s.dependency_ids for s in big_for_user} == _expected_dependency_ids(
        big_tasks,
    )
    assert len(blocked_state_batch_selects(captured_small_user)) == 1
    assert len(blocked_state_batch_selects(captured_big_user)) == 1
    assert len(select_statements(captured_big_user)) == len(
        select_statements(captured_small_user),
    ), (
        "list_tasks_for_user SELECT count grew with tasks: "
        f"2 tasks -> {len(select_statements(captured_small_user))}, "
        f"6 tasks -> {len(select_statements(captured_big_user))}"
    )


async def _ensure_user(db_adapter, user_id):
    async with db_adapter.system_session() as session:
        session.add(UsersTable(
            id=str(user_id), external_id=f"ext-{user_id}",
            name="User", email=f"{user_id}@example.test",
        ))


@pytest.mark.asyncio
async def test_list_blocked_reflects_dependency_state_and_inaccessible_target(repo_and_db):
    repo, db = repo_and_db
    user_id = uuid4()
    await _ensure_user(db, user_id)
    plan_id, tasks = await _seed_plan(repo, db, user_id, 3, "states")
    root, blocked_a, blocked_b = tasks

    summaries = await repo.list_tasks(user_id, plan_id)
    by_id = {s.id: s for s in summaries}
    assert not by_id[root.id].blocked
    assert by_id[blocked_a.id].blocked and by_id[blocked_b.id].blocked

    await repo.transition_task_state(
        user_id, root.id, TaskState.DOING, root.version,
    )
    summaries = await repo.list_tasks(user_id, plan_id)
    by_id = {s.id: s for s in summaries}
    assert by_id[blocked_a.id].blocked and by_id[blocked_b.id].blocked

    root_refreshed = await repo.get_task_by_id(user_id, root.id)
    await repo.transition_task_state(
        user_id, root.id, TaskState.DONE, root_refreshed.version,
    )
    summaries = await repo.list_tasks(user_id, plan_id)
    by_id = {s.id: s for s in summaries}
    assert not by_id[blocked_a.id].blocked and not by_id[blocked_b.id].blocked

    # Prerequisite owned by another user: batched lookup scopes user_id, so target is absent => blocked.
    other_user = uuid4()
    await _ensure_user(db, other_user)
    other_plan, other_tasks = await _seed_plan(repo, db, other_user, 1, "other")
    isolated = await repo.create_task(
        user_id, TaskCreate(title="waits on foreign", plan_id=plan_id),
    )
    async with db.system_session() as session:
        session.add(TaskDependenciesTable(
            user_id=str(user_id),
            task_id=isolated.id,
            depends_on_task_id=other_tasks[0].id,
        ))

    summaries = await repo.list_tasks(user_id, plan_id)
    row = next(s for s in summaries if s.id == isolated.id)
    assert row.dependency_ids == [other_tasks[0].id]
    assert row.blocked
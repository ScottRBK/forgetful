"""SQLite tests: task summaries carry dependency_ids without per-task queries.

`GET /api/v1/tasks?plan_id=` pages through `list_tasks_page`, and the MCP
`query_tasks` tool lists through `list_tasks`. Both must return each task's
dependency_ids from one batched lookup for the whole list. These tests count
the SELECT statements each list emits for a two-task plan and for a six-task
plan (every non-root task depending on the root) and assert the count does
not grow with the number of tasks or edges. The counts are printed on
failure via the assertion messages, and observed counts are in the PR notes.
"""
from contextlib import contextmanager
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event

from app.config.settings import settings
from app.models.plan_models import TaskCreate
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import PlansTable, ProjectsTable, UsersTable
from app.repositories.sqlite.task_repository import SqliteTaskRepository


@contextmanager
def capture_statements(db_adapter):
    """Collect every statement the engine emits, as in the pagination tests."""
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


def dependency_batch_selects(captured):
    """Standalone selects over task_dependencies (not the page's EXISTS subquery)."""
    return [
        s for s in select_statements(captured)
        if s.lstrip().upper().startswith("SELECT TASK_DEPENDENCIES.TASK_ID")
    ]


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


async def _seed_plan(repo, db_adapter, user_id: UUID, task_count: int, label: str):
    """Create one plan whose tasks[1:] each depend on tasks[0]."""
    async with db_adapter.system_session() as session:
        project = ProjectsTable(
            user_id=str(user_id), name=f"Project {label}",
            description="dependency ids test",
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


async def _seed_two_plans(repo, db_adapter, user_id: UUID):
    async with db_adapter.system_session() as session:
        session.add(UsersTable(
            id=str(user_id), external_id=f"ext-{user_id}",
            name="User", email=f"{user_id}@example.test",
        ))
    small_plan, small_tasks = await _seed_plan(repo, db_adapter, user_id, 2, "small")
    big_plan, big_tasks = await _seed_plan(repo, db_adapter, user_id, 6, "big")
    return (small_plan, small_tasks), (big_plan, big_tasks)


def _expected(tasks):
    return {tasks[0].id: [], **{t.id: [tasks[0].id] for t in tasks[1:]}}


@pytest.mark.asyncio
async def test_page_dependency_lookup_count_does_not_grow_with_tasks(repo_and_db):
    """list_tasks_page (the GET /api/v1/tasks path) batches dependency_ids."""
    repo, db = repo_and_db
    user_id = uuid4()
    (small_plan, small_tasks), (big_plan, big_tasks) = await _seed_two_plans(repo, db, user_id)

    with capture_statements(db) as captured_small:
        small_page, small_total = await repo.list_tasks_page(
            user_id, small_plan, limit=100, offset=0,
        )
    with capture_statements(db) as captured_big:
        big_page, big_total = await repo.list_tasks_page(
            user_id, big_plan, limit=100, offset=0,
        )

    assert (small_total, big_total) == (2, 6)
    assert {s.id: s.dependency_ids for s in small_page} == _expected(small_tasks)
    assert {s.id: s.dependency_ids for s in big_page} == _expected(big_tasks)
    assert small_page[0].dependency_ids == []

    small_selects = select_statements(captured_small)
    big_selects = select_statements(captured_big)
    assert len(dependency_batch_selects(captured_small)) == 1, small_selects
    assert len(dependency_batch_selects(captured_big)) == 1, big_selects
    assert len(big_selects) == len(small_selects), (
        f"page SELECT count grew with tasks: 2 tasks -> {len(small_selects)}, "
        f"6 tasks -> {len(big_selects)}; big statements:\n" + "\n---\n".join(big_selects)
    )


@pytest.mark.asyncio
async def test_list_dependency_lookup_count_does_not_grow_with_tasks(repo_and_db):
    """list_tasks and list_tasks_for_user also batch their dependency lookups."""
    repo, db = repo_and_db
    user_id = uuid4()
    (small_plan, small_tasks), (big_plan, big_tasks) = await _seed_two_plans(repo, db, user_id)

    with capture_statements(db) as captured_small:
        small = await repo.list_tasks(user_id, small_plan)
    with capture_statements(db) as captured_big:
        big = await repo.list_tasks(user_id, big_plan)

    assert {s.id: s.dependency_ids for s in small} == _expected(small_tasks)
    assert {s.id: s.dependency_ids for s in big} == _expected(big_tasks)
    by_id = {s.id: s for s in big}
    assert by_id[big_tasks[0].id].blocked is False
    assert all(by_id[t.id].blocked for t in big_tasks[1:])

    small_selects = select_statements(captured_small)
    big_selects = select_statements(captured_big)
    assert len(big_selects) == len(small_selects), (
        f"list_tasks SELECT count grew with tasks: 2 tasks -> {len(small_selects)}, "
        f"6 tasks -> {len(big_selects)}; big statements:\n" + "\n---\n".join(big_selects)
    )

    with capture_statements(db) as captured_small_user:
        small_for_user = await repo.list_tasks_for_user(user_id, plan_ids=[small_plan])
    with capture_statements(db) as captured_big_user:
        big_for_user = await repo.list_tasks_for_user(user_id, plan_ids=[big_plan])

    assert {s.id: s.dependency_ids for s in small_for_user} == _expected(small_tasks)
    assert {s.id: s.dependency_ids for s in big_for_user} == _expected(big_tasks)
    assert len(select_statements(captured_big_user)) == len(
        select_statements(captured_small_user),
    ), (
        "list_tasks_for_user SELECT count grew with tasks: "
        f"2 tasks -> {len(select_statements(captured_small_user))}, "
        f"6 tasks -> {len(select_statements(captured_big_user))}"
    )

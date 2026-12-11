"""TaskSummary.dependency_ids on list operations (mock + SQLite repository)."""

from uuid import uuid4

import pytest

from app.models.plan_models import (
    PlanCreate,
    PlanStatus,
    PlanUpdate,
    TaskCreate,
)


async def _active_plan(plan_service, user_id, project_id=None):
    plan = (
        await plan_service.create_plan(
            user_id=user_id,
            plan_data=PlanCreate(title="Deps plan", project_id=project_id, goal="test"),
        )
    ).plan
    return (
        await plan_service.update_plan(
            user_id=user_id,
            plan_id=plan.id,
            plan_data=PlanUpdate(status=PlanStatus.ACTIVE),
        )
    ).plan


def _summary_by_title(summaries, title: str):
    return next(s for s in summaries if s.title == title)


@pytest.mark.asyncio
async def test_list_tasks_includes_dependency_ids_mock_repo(test_task_service):
    """In-memory mock repository: none, one, and multiple prerequisites."""
    task_service, plan_service = test_task_service
    user_id = uuid4()
    plan = await _active_plan(plan_service, user_id, project_id=1)

    await task_service.create_task(
        user_id=user_id,
        task_data=TaskCreate(title="No deps", plan_id=plan.id),
    )
    first = (
        await task_service.create_task(
            user_id=user_id,
            task_data=TaskCreate(title="First prereq", plan_id=plan.id),
        )
    ).task
    second = (
        await task_service.create_task(
            user_id=user_id,
            task_data=TaskCreate(title="Second prereq", plan_id=plan.id),
        )
    ).task
    await task_service.create_task(
        user_id=user_id,
        task_data=TaskCreate(
            title="Single dep",
            plan_id=plan.id,
            dependency_ids=[second.id],
        ),
    )
    chain = (
        await task_service.create_task(
            user_id=user_id,
            task_data=TaskCreate(
                title="Multi deps",
                plan_id=plan.id,
                dependency_ids=[first.id, second.id],
            ),
        )
    ).task

    summaries = await task_service.list_tasks(user_id=user_id, plan_id=plan.id)
    assert _summary_by_title(summaries, "No deps").dependency_ids == []
    assert _summary_by_title(summaries, "Single dep").dependency_ids == [second.id]
    assert _summary_by_title(summaries, "Multi deps").dependency_ids == [first.id, second.id]
    assert _summary_by_title(summaries, "Multi deps").id == chain.id


@pytest.mark.asyncio
async def test_list_tasks_page_includes_dependency_ids_sqlite(task_store):
    """SQLite repository: paginated list includes batched dependency_ids."""
    store, user_id, _db = task_store
    plan = await _active_plan(store["plan_service"], user_id, store["project_id"])
    task_service = store["task_service"]

    root = (
        await task_service.create_task(
            user_id=user_id,
            task_data=TaskCreate(title="Root", plan_id=plan.id),
        )
    ).task
    mid = (
        await task_service.create_task(
            user_id=user_id,
            task_data=TaskCreate(title="Mid", plan_id=plan.id, dependency_ids=[root.id]),
        )
    ).task
    await task_service.create_task(
        user_id=user_id,
        task_data=TaskCreate(title="Leaf", plan_id=plan.id, dependency_ids=[root.id, mid.id]),
    )

    page, total = await task_service.list_tasks_page(
        user_id=user_id,
        plan_id=plan.id,
        limit=20,
        offset=0,
    )
    assert total == 3
    by_title = {row.title: row for row in page}
    assert by_title["Root"].dependency_ids == []
    assert by_title["Mid"].dependency_ids == [root.id]
    assert by_title["Leaf"].dependency_ids == [root.id, mid.id]

    full = await task_service.get_task(user_id, by_title["Leaf"].id)
    assert full.dependency_ids == by_title["Leaf"].dependency_ids
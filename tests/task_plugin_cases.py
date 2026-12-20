"""The same Task Plugin persistence contracts run on file-backed SQLite and PostgreSQL.

The SQLite integration tier proves the plugin contract. This tier proves the same
behaviour on the Postgres repositories, where optimistic locking, state
transitions and dependency rows go through different code.

The e2e HTTP app builds services without write plugins, so these tests wire the
plugin onto the repository directly rather than assuming transport coverage
implies backend coverage.
"""

import uuid

import pytest

from app.bootstrap import create_repositories
from app.config.settings import settings
from app.exceptions import WritePluginRejectedError, WritePluginUnavailableError
from app.models.plan_models import (
    CriterionCreate,
    PlanCreate,
    PlanStatus,
    PlanUpdate,
    TaskCreate,
    TaskState,
)
from app.models.project_models import ProjectCreate
from app.models.user_models import UserCreate
from app.models.write_plugin_models import PluginWarning, WriteDecision
from app.protocols.write_plugin_protocol import TaskPlugin
from app.services.plan_service import PlanService
from app.services.project_service import ProjectService
from app.services.task_service import TaskService
from app.services.task_write_plugin_service import TaskWritePluginService
from app.services.user_service import UserService

pytestmark = pytest.mark.asyncio


def candidate(plan_id: int, **changes) -> TaskCreate:
    base = {"title": "Storage plugin task", "plan_id": plan_id}
    base.update(changes)
    return TaskCreate(**base)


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
            getattr(request.saved, "title", "").startswith("after-warn")
        ) else None


@pytest.fixture
async def task_store(reference_db, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(settings, "PLANNING_ENABLED", True)
    repos = create_repositories(reference_db, None, None)
    user = await UserService(repos["user"]).get_or_create_user(UserCreate(
        external_id=f"task-plugin-{uuid.uuid4()}",
        name="Task plugin",
        email=f"tp-{uuid.uuid4()}@example.com",
    ))
    project = await ProjectService(repos["project"]).create_project(user.id, ProjectCreate(
        name="Storage task plugin project",
        description="Scoped to the plugin tests",
        project_type="development",
    ))
    plan_service = PlanService(repos["plan"])
    plan = (await plan_service.create_plan(
        user.id, PlanCreate(title="Plugin plan", project_id=project.id, goal="Ship"),
    )).plan
    plan = (await plan_service.update_plan(
        user.id, plan.id, PlanUpdate(status=PlanStatus.ACTIVE),
    )).plan

    def service(recorder: Recorder | None = None, mode="enforce"):
        plugin = None
        if recorder is not None:
            plugin = TaskWritePluginService(
                TaskPlugin(
                    before_save={
                        "create": recorder.before, "update": recorder.before,
                        "transition": recorder.before, "claim": recorder.before,
                        "delete": recorder.before,
                    },
                    after_save={
                        "create": recorder.after, "update": recorder.after,
                        "transition": recorder.after, "claim": recorder.after,
                    },
                ),
                mode=mode,
            )
        return TaskService(repos["task"], plan_service=plan_service, write_plugin=plugin)

    yield SimpleNamespace(
        service=service, plan_service=plan_service, user_id=user.id, plan=plan,
        task_repo=repos["task"],
    )


def _service_with_ops(store, recorder, operations, mode="enforce"):
    return TaskService(
        store.task_repo, plan_service=store.plan_service,
        write_plugin=TaskWritePluginService(TaskPlugin(
            before_save=dict.fromkeys(operations, recorder.before),
            after_save=dict.fromkeys(operations, recorder.after),
        ), mode=mode),
    )


class TestTaskPluginPersistence:
    async def test_allow_creates_without_warnings(self, task_store):
        store = task_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_task(store.user_id, candidate(store.plan.id))

        assert result.plugin_warnings == []
        assert result.task.id is not None
        assert recorder.calls == ["create", "after:create"]

    async def test_reject_blocks_the_write(self, task_store):
        store = task_store
        recorder = Recorder(WriteDecision(outcome="reject", message="Blocked by policy."))
        service = store.service(recorder)

        with pytest.raises(WritePluginRejectedError, match="Blocked by policy"):
            await service.create_task(store.user_id, candidate(store.plan.id))

        assert await service.list_tasks(user_id=store.user_id, plan_id=store.plan.id) == []

    async def test_noop_update_skips_the_plugin(self, task_store):
        from app.models.plan_models import TaskUpdate

        store = task_store
        recorder = Recorder()
        service = store.service(recorder)
        created = await service.create_task(store.user_id, candidate(store.plan.id, title="Stable"))

        recorder.calls.clear()
        result = await service.update_task(
            store.user_id, created.task.id, TaskUpdate(title="Stable", description=None),
        )

        assert recorder.calls == []
        assert result.plugin_warnings == []

    async def test_transition_carries_the_new_state(self, task_store):
        store = task_store
        seen = {}

        async def capture(request):
            seen["operation"] = request.operation
            seen["proposed"] = request.proposed
            return WriteDecision(outcome="allow")

        service = store.service(None)
        created = await service.create_task(store.user_id, candidate(store.plan.id))
        service._write_plugin = TaskWritePluginService(
            TaskPlugin(before_save={"transition": capture}),
        )

        await service.transition_task(
            store.user_id, created.task.id, TaskState.DOING, created.task.version,
        )

        assert seen["operation"] == "transition"
        proposed = seen["proposed"]
        assert proposed.state is TaskState.DOING
        assert proposed.version == created.task.version + 1

    async def test_transition_can_be_rejected(self, task_store):
        store = task_store
        service = store.service(None)
        created = await service.create_task(store.user_id, candidate(store.plan.id))
        service._write_plugin = TaskWritePluginService(TaskPlugin(before_save={
            "transition": Recorder(WriteDecision(outcome="reject", message="Not yet.")).before,
        }))

        with pytest.raises(WritePluginRejectedError):
            await service.transition_task(
                store.user_id, created.task.id, TaskState.DOING, created.task.version,
            )
        unchanged = await service.get_task(store.user_id, created.task.id)
        assert unchanged.state is TaskState.TODO

    async def test_unavailable_before_save_blocks_in_enforce_mode(self, task_store):
        store = task_store
        recorder = Recorder(raises=True)
        service = store.service(recorder)

        with pytest.raises(WritePluginUnavailableError):
            await service.create_task(store.user_id, candidate(store.plan.id))

        assert await service.list_tasks(user_id=store.user_id, plan_id=store.plan.id) == []

    async def test_delete_reject_leaves_the_task(self, task_store):
        store = task_store
        created_service = store.service(None)
        created = await created_service.create_task(store.user_id, candidate(store.plan.id))

        recorder = Recorder(WriteDecision(outcome="reject", message="Keep it"))
        service = store.service(recorder)
        with pytest.raises(WritePluginRejectedError):
            await service.delete_task(store.user_id, created.task.id)

        still_there = await created_service.get_task(store.user_id, created.task.id)
        assert still_there.id == created.task.id

    async def test_after_save_warning_survives(self, task_store):
        store = task_store
        recorder = Recorder()
        service = store.service(recorder)

        result = await service.create_task(
            store.user_id, candidate(store.plan.id, title="after-warn task"),
        )

        assert result.plugin_warnings[0].code == "indexer"
        assert result.task.id is not None

    async def test_criterion_add_dispatches_before_and_after(self, task_store):

        store = task_store
        created_service = store.service(None)
        created = await created_service.create_task(store.user_id, candidate(store.plan.id))
        recorder = Recorder()
        service = _service_with_ops(
            store, recorder,
            ["criterion_add", "criterion_update", "criterion_delete"],
        )

        result = await service.add_criterion(
            store.user_id, created.task.id, CriterionCreate(description="Must pass review"),
        )

        assert recorder.calls == ["criterion_add", "after:criterion_add"]
        assert result.criterion.id is not None
        reloaded = await service.get_task(store.user_id, created.task.id)
        assert [c.description for c in reloaded.criteria] == ["Must pass review"]

    async def test_criterion_reject_leaves_no_row(self, task_store):

        store = task_store
        created_service = store.service(None)
        created = await created_service.create_task(store.user_id, candidate(store.plan.id))
        service = _service_with_ops(
            store, Recorder(WriteDecision(outcome="reject", message="Criterion blocked")),
            ["criterion_add"],
        )

        with pytest.raises(WritePluginRejectedError, match="Criterion blocked"):
            await service.add_criterion(
                store.user_id, created.task.id, CriterionCreate(description="Nope"),
            )

        reloaded = await service.get_task(store.user_id, created.task.id)
        assert reloaded.criteria == []

    async def test_criterion_delete_sees_the_prior_row(self, task_store):

        store = task_store
        created_service = store.service(None)
        created = await created_service.create_task(
            store.user_id, candidate(store.plan.id, criteria=[CriterionCreate(description="Doomed")]),
        )
        criterion_id = created.task.criteria[0].id
        seen = {}

        async def before(request):
            seen["previous"] = request.previous
            return WriteDecision(outcome="allow")

        service = _service_with_ops(store, Recorder(), ["criterion_delete"])
        service._write_plugin = TaskWritePluginService(
            TaskPlugin(before_save={"criterion_delete": before}),
        )

        result = await service.delete_criterion(store.user_id, criterion_id)

        assert result.success is True
        assert seen["previous"].description == "Doomed"
        assert (await service.get_task(store.user_id, created.task.id)).criteria == []

    async def test_dependency_round_trip_dispatches_both_operations(self, task_store):
        store = task_store
        created_service = store.service(None)
        blocker = await created_service.create_task(
            store.user_id, candidate(store.plan.id, title="Blocker"),
        )
        dependent = await created_service.create_task(
            store.user_id, candidate(store.plan.id, title="Dependent"),
        )
        recorder = Recorder()
        service = _service_with_ops(
            store, recorder, ["dependency_add", "dependency_remove"],
        )

        added = await service.add_dependency(store.user_id, dependent.task.id, blocker.task.id)
        assert added.dependency.depends_on_task_id == blocker.task.id
        assert (await service.get_task(store.user_id, dependent.task.id)).dependency_ids == [
            blocker.task.id,
        ]

        removed = await service.remove_dependency(store.user_id, dependent.task.id, blocker.task.id)
        assert removed.success is True

        assert recorder.calls == [
            "dependency_add", "after:dependency_add",
            "dependency_remove", "after:dependency_remove",
        ]
        assert (await service.get_task(store.user_id, dependent.task.id)).dependency_ids == []

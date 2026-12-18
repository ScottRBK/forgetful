from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID

from app.config.logging_config import logging
from app.exceptions import (
    ConflictError,
    CyclicDependencyError,
    DependencyNotMetError,
    InvalidStateTransitionError,
    NotFoundError,
    PlanPluginRejectedError,
    PlanPluginStateChangedError,
    PlanPluginUnavailableError,
    PreconditionFailedError,
)
from app.models.activity_models import (
    ActionType,
    ActivityEvent,
    ActorType,
    EntityType,
)
from app.models.plan_models import (
    VALID_TASK_TRANSITIONS,
    Criterion,
    CriterionCreate,
    CriterionUpdate,
    PlanStatus,
    PlanUpdate,
    Task,
    TaskCreate,
    TaskDependency,
    TaskDependencyCreate,
    TaskPriority,
    TaskState,
    TaskSummary,
    TaskTitleEntry,
    TaskUpdate,
)
from app.models.plan_plugin_models import TaskDeleteResult, TaskTransitionResult
from app.models.write_plugin_models import (
    CriterionAddSubmission,
    CriterionDeletedRequest,
    CriterionDeleteResult,
    CriterionDeleteSubmission,
    CriterionSavedRequest,
    CriterionUpdateSubmission,
    CriterionWriteResult,
    DependencyAddedRequest,
    DependencyDeleteResult,
    DependencyRemovedRequest,
    DependencyRemoveSubmission,
    DependencyWriteResult,
    PluginWarning,
    TaskClaimSubmission,
    TaskDeletedRequest,
    TaskDeleteSubmission,
    TaskSavedRequest,
    TaskTransitionSubmission,
    TaskWriteRequest,
    TaskWriteResult,
)
from app.protocols.task_protocol import TaskRepository
from app.services.plan_service import PlanService
from app.utils.provenance import (
    apply_provenance_defaults,
    apply_provenance_defaults_for_update,
)
from app.utils.pydantic_helper import get_changed_fields

if TYPE_CHECKING:
    from app.events import EventBus
    from app.services.task_write_plugin_service import TaskWritePluginService

logger = logging.getLogger(__name__)


class TaskService:
    """Service layer for task operations with state machine enforcement."""

    def __init__(
        self,
        task_repo: TaskRepository,
        plan_service: PlanService,
        event_bus: "EventBus | None" = None,
        write_plugin: "TaskWritePluginService | None" = None,
    ):
        self.task_repo = task_repo
        self.plan_service = plan_service
        self._event_bus = event_bus
        self._write_plugin = write_plugin
        logger.info("Task service initialised")

    async def _emit_event(
        self,
        user_id: UUID,
        entity_type: EntityType,
        entity_id: int,
        action: ActionType,
        snapshot: dict,
        changes: dict | None = None,
        metadata: dict | None = None,
    ) -> None:
        if self._event_bus is None:
            return
        event = ActivityEvent(
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            changes=changes,
            snapshot=snapshot,
            actor=ActorType.USER,
            metadata=metadata,
            user_id=str(user_id),
        )
        await self._event_bus.emit(event)

    async def create_task(self, user_id: UUID, task_data: TaskCreate) -> TaskWriteResult:
        """Create task with optional inline criteria and dependencies."""
        logger.info("creating task", extra={"user_id": str(user_id), "plan_id": task_data.plan_id, "title": task_data.title})

        # Validate plan exists and is not COMPLETED/ARCHIVED
        plan = await self.plan_service.get_plan(user_id=user_id, plan_id=task_data.plan_id)

        plan_status = PlanStatus(plan.status)
        if plan_status in (PlanStatus.COMPLETED, PlanStatus.ARCHIVED):
            raise InvalidStateTransitionError(
                f"Cannot add tasks to plan in {plan_status.value} status",
            )

        # Create the task (without criteria/deps - repo handles basic creation)
        submitted = task_data.model_copy(deep=True)
        task_data = apply_provenance_defaults(task_data)
        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("create"):
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="create", user_id=user_id, submitted=submitted, previous=None,
                proposed=TaskCreate.model_validate(
                    task_data.model_dump(include=set(TaskCreate.model_fields)),
                ),
            ))
            # Re-check after the await: the plan may have completed while the handler waited.
            plan = await self.plan_service.get_plan(user_id=user_id, plan_id=task_data.plan_id)
            plan_status = PlanStatus(plan.status)
            if plan_status in (PlanStatus.COMPLETED, PlanStatus.ARCHIVED):
                raise InvalidStateTransitionError(
                    f"Cannot add tasks to plan in {plan_status.value} status",
                )
        task = await self.task_repo.create_task(user_id=user_id, task_data=task_data)

        # Create inline criteria
        if task_data.criteria:
            for criterion_data in task_data.criteria:
                await self.task_repo.create_criterion(
                    user_id=user_id, task_id=task.id, criterion_data=criterion_data,
                )

        # Add dependencies with cycle detection
        if task_data.dependency_ids:
            for dep_id in task_data.dependency_ids:
                await self._validate_same_plan(user_id, task.id, dep_id, task.plan_id)
                await self._validate_no_cycle(user_id, task.id, dep_id)
                await self.task_repo.add_dependency(
                    user_id=user_id, task_id=task.id, depends_on_task_id=dep_id,
                )

        # Re-fetch to get full task with criteria and deps
        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task.id)

        logger.info("task created", extra={"task_id": task.id, "plan_id": task.plan_id})
        await self._emit_event(
            user_id=user_id,
            entity_type=EntityType.TASK,
            entity_id=task.id,
            action=ActionType.CREATED,
            snapshot=task.model_dump(mode="json"),
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(TaskSavedRequest(
                operation="create", user_id=user_id, previous=None, saved=task,
            ))

        return TaskWriteResult(task=task, plugin_warnings=plugin_warnings)

    async def get_task(self, user_id: UUID, task_id: int) -> Task:
        logger.info("getting task", extra={"user_id": str(user_id), "task_id": task_id})
        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if task:
            logger.info("task retrieved", extra={"task_id": task_id})
            return task
        logger.info("task not found", extra={"task_id": task_id})
        raise NotFoundError(f"Task with id {task_id} not found")

    async def list_tasks(
        self,
        user_id: UUID,
        plan_id: int,
        state: TaskState | None = None,
        priority: TaskPriority | None = None,
        assigned_agent: str | None = None,
    ) -> list[TaskSummary]:
        logger.info("listing tasks", extra={"plan_id": plan_id})
        tasks = await self.task_repo.list_tasks(
            user_id=user_id, plan_id=plan_id,
            state=state, priority=priority, assigned_agent=assigned_agent,
        )
        logger.info("tasks retrieved", extra={"count": len(tasks)})
        return tasks

    async def list_tasks_page(
        self,
        user_id: UUID,
        plan_id: int,
        state: TaskState | None = None,
        priority: TaskPriority | None = None,
        assigned_agent: str | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[TaskSummary], int]:
        """Return one bounded page and its full filtered total for REST callers."""
        items, total = await self.task_repo.list_tasks_page(
            user_id=user_id,
            plan_id=plan_id,
            state=state,
            priority=priority,
            assigned_agent=assigned_agent,
            limit=limit,
            offset=offset,
        )
        return items, total

    async def list_titles_by_ids(
        self,
        user_id: UUID,
        task_ids: list[int],
    ) -> list[TaskTitleEntry]:
        """Resolve task ids to titles, omitting ids the caller cannot read."""
        logger.info("resolving task titles", extra={"ids": len(task_ids)})
        return await self.task_repo.list_titles_by_ids(
            user_id=user_id,
            task_ids=task_ids,
        )

    async def list_tasks_for_user(
        self,
        user_id: UUID,
        plan_ids: list[int] | None = None,
    ) -> list[TaskSummary]:
        logger.info(
            "listing tasks for user",
            extra={"user_id": str(user_id), "plan_ids_count": len(plan_ids) if plan_ids is not None else None},
        )
        tasks = await self.task_repo.list_tasks_for_user(user_id=user_id, plan_ids=plan_ids)
        logger.info("tasks retrieved", extra={"count": len(tasks)})
        return tasks

    @staticmethod
    def _validate_expected_version(
            expected_version: int | None,
            existing: Task,
    ) -> None:
        """Reject a stale plain update against the record's current version.

        Ownership must already have been established by the caller (the
        user-scoped fetch), because the messages below name the current
        revision. A token below the current version was issued for an
        earlier revision: ``ConflictError`` (HTTP 409,
        ``error_code="version_conflict"``). A token above the current
        version was never issued: ``PreconditionFailedError`` (412). No
        token means no check, preserving pre-token callers; the
        repository compare-and-swap still closes the in-request race.
        Transitions and claims keep their own required-version checks.
        """
        if expected_version is None or expected_version == existing.version:
            return
        if expected_version < existing.version:
            raise ConflictError(
                f"Task {existing.id} version conflict: expected "
                f"{expected_version}, current version is {existing.version}. "
                f"The task was modified since it was read; re-read and retry.",
                error_code="version_conflict",
            )
        raise PreconditionFailedError(
            f"Task {existing.id} precondition failed: supplied version "
            f"{expected_version} does not match current version "
            f"{existing.version}.",
            error_code="precondition_failed",
        )

    async def update_task(
        self, user_id: UUID, task_id: int, task_data: TaskUpdate,
    ) -> TaskWriteResult | None:
        """PATCH for metadata only (title, description, priority). NOT for state changes."""
        logger.info("updating task", extra={"user_id": str(user_id), "task_id": task_id})

        submitted = task_data.model_copy(deep=True)
        # An explicit null stays in `submitted`; with a plugin, `proposed` validation
        # rejects a null on a required field before the repository runs.
        task_data = apply_provenance_defaults_for_update(task_data)

        existing = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not existing:
            return None

        expected_version = task_data.version
        self._validate_expected_version(expected_version, existing)

        changed_fields = get_changed_fields(input_model=task_data, existing_model=existing)
        changed_fields.pop("version", None)
        if not changed_fields:
            # Nothing to write, so nothing to ask the plugin about.
            return TaskWriteResult(task=existing, plugin_warnings=[])

        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("update"):
            # Merged view of the task metadata as it will be after the write.
            proposed_data = existing.model_dump(include=set(TaskCreate.model_fields))
            proposed_data.update(task_data.model_dump(exclude_unset=True, exclude={"version"}))
            proposed = TaskCreate.model_validate(proposed_data)
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="update", user_id=user_id, submitted=submitted,
                previous=existing.model_copy(deep=True), proposed=proposed,
            ))
            existing = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
            if not existing:
                return None
            self._validate_expected_version(expected_version, existing)
            changed_fields = get_changed_fields(input_model=task_data, existing_model=existing)
            changed_fields.pop("version", None)
            if not changed_fields:
                return TaskWriteResult(task=existing, plugin_warnings=plugin_warnings)

        updated = await self.task_repo.update_task(user_id=user_id, task_id=task_id, task_data=task_data)
        logger.info("task updated", extra={"task_id": task_id})

        changes_dict = {
            field: {"old": old, "new": new}
            for field, (old, new) in changed_fields.items()
        }
        await self._emit_event(
            user_id=user_id,
            entity_type=EntityType.TASK,
            entity_id=task_id,
            action=ActionType.UPDATED,
            snapshot=updated.model_dump(mode="json"),
            changes=changes_dict,
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(TaskSavedRequest(
                operation="update", user_id=user_id, saved=updated,
                previous=existing.model_copy(deep=True),
            ))

        return TaskWriteResult(task=updated, plugin_warnings=plugin_warnings)

    async def delete_task(
        self, user_id: UUID, task_id: int, expected_version: int | None = None,
    ) -> TaskDeleteResult:
        logger.info("deleting task", extra={"user_id": str(user_id), "task_id": task_id})

        existing = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not existing:
            return TaskDeleteResult(success=False)

        self._validate_expected_version(expected_version, existing)
        plan_id = existing.plan_id
        task_warnings: list[PluginWarning] = []
        if self._write_plugin and self._write_plugin.has_before("delete"):
            task_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="delete", user_id=user_id,
                submitted=TaskDeleteSubmission(task_id=task_id),
                previous=existing.model_copy(deep=True), proposed=None,
            ))
            existing = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
            if not existing:
                return TaskDeleteResult(success=False, plugin_warnings=task_warnings)
        success = await self.task_repo.delete_task(user_id=user_id, task_id=task_id)
        warnings: list[PluginWarning] = list(task_warnings)
        if success:
            logger.info("task deleted", extra={"task_id": task_id})
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.TASK,
                entity_id=task_id,
                action=ActionType.DELETED,
                snapshot=existing.model_dump(mode="json"),
            )
            if self._write_plugin:
                warnings += await self._write_plugin.after_save(TaskDeletedRequest(
                    user_id=user_id, deleted_task_id=task_id,
                    previous=existing.model_copy(deep=True),
                ))
            # Check plan auto-completion
            warnings += await self._check_plan_auto_completion(user_id, plan_id)
        return TaskDeleteResult(success=success, plugin_warnings=warnings)

    async def transition_task(
        self,
        user_id: UUID,
        task_id: int,
        new_state: TaskState,
        expected_version: int,
    ) -> TaskTransitionResult:
        """THE core method for state transitions with optimistic locking."""
        logger.info(
            "transitioning task",
            extra={"task_id": task_id, "new_state": new_state.value, "expected_version": expected_version},
        )

        # Fetch current task
        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not task:
            raise NotFoundError(f"Task with id {task_id} not found")

        # Verify version (optimistic locking)
        if task.version != expected_version:
            raise ConflictError(
                f"Version mismatch: expected {expected_version}, got {task.version}. "
                f"Task was modified by another agent.",
            )

        # Validate state transition
        current_state = TaskState(task.state)
        valid_targets = VALID_TASK_TRANSITIONS.get(current_state, set())
        if new_state not in valid_targets:
            raise InvalidStateTransitionError(
                f"Cannot transition task from {current_state.value} to {new_state.value}. "
                f"Valid transitions: {[s.value for s in valid_targets]}",
            )

        # If → doing: validate all dependencies are done
        if new_state == TaskState.DOING:
            await self._validate_dependencies_met(user_id, task)

        # If → done: validate all criteria are met (tasks with zero criteria CAN be marked done)
        if new_state == TaskState.DONE:
            await self._validate_all_criteria_met(user_id, task)

        plugin_warnings: list[PluginWarning] = []
        if self._write_plugin and self._write_plugin.has_before("transition"):
            # A transition carries the full post-write task, because TaskCreate has no state field.
            proposed = task.model_copy(update={
                "state": new_state,
                "version": task.version + 1,
            })
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="transition", user_id=user_id,
                submitted=TaskTransitionSubmission(
                    task_id=task_id, state=new_state, expected_version=expected_version,
                ),
                previous=task.model_copy(deep=True), proposed=proposed,
            ))
            # Re-check after the await: criteria or dependencies may have changed.
            if new_state == TaskState.DOING:
                await self._validate_dependencies_met(user_id, task)
                fresh = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
                if fresh is not None and fresh.dependency_ids != task.dependency_ids:
                    await self._validate_dependencies_met(user_id, fresh)
            if new_state == TaskState.DONE:
                await self._validate_all_criteria_met(user_id, task)

        # Atomic update
        updated = await self.task_repo.transition_task_state(
            user_id=user_id,
            task_id=task_id,
            new_state=new_state,
            expected_version=expected_version,
        )

        logger.info(
            "task transitioned",
            extra={"task_id": task_id, "old_state": current_state.value, "new_state": new_state.value},
        )

        await self._emit_event(
            user_id=user_id,
            entity_type=EntityType.TASK,
            entity_id=task_id,
            action=ActionType.UPDATED,
            snapshot=updated.model_dump(mode="json"),
            changes={"state": {"old": current_state.value, "new": new_state.value}},
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(TaskSavedRequest(
                operation="transition", user_id=user_id, saved=updated,
                previous=task.model_copy(deep=True),
            ))
        if new_state in (TaskState.DONE, TaskState.CANCELLED):
            plugin_warnings += await self._check_plan_auto_completion(user_id, task.plan_id)

        return TaskTransitionResult(task=updated, plugin_warnings=plugin_warnings)

    async def claim_task(
        self,
        user_id: UUID,
        task_id: int,
        agent_id: str,
        expected_version: int,
    ) -> TaskTransitionResult:
        """Convenience wrapper: claim task by setting agent and transitioning to doing."""
        logger.info(
            "claiming task",
            extra={"task_id": task_id, "agent_id": agent_id, "expected_version": expected_version},
        )

        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not task:
            raise NotFoundError(f"Task with id {task_id} not found")

        if task.version != expected_version:
            raise ConflictError(
                f"Version mismatch: expected {expected_version}, got {task.version}. "
                f"Task was modified by another agent.",
            )

        current_state = TaskState(task.state)
        if current_state not in (TaskState.TODO, TaskState.WAITING):
            raise InvalidStateTransitionError(
                f"Cannot claim task in {current_state.value} state. Must be todo or waiting.",
            )

        # Validate dependencies met
        await self._validate_dependencies_met(user_id, task)

        plugin_warnings: list[PluginWarning] = []
        if self._write_plugin and self._write_plugin.has_before("claim"):
            # A claim sets the agent and moves to doing in one version-checked write.
            proposed = task.model_copy(update={
                "state": TaskState.DOING,
                "assigned_agent": agent_id,
                "version": task.version + 1,
            })
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="claim", user_id=user_id,
                submitted=TaskClaimSubmission(
                    task_id=task_id, agent_id=agent_id, expected_version=expected_version,
                ),
                previous=task.model_copy(deep=True), proposed=proposed,
            ))
            # Re-check after the await: dependencies may have changed while the handler waited.
            await self._validate_dependencies_met(user_id, task)
            fresh = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
            if fresh is not None and fresh.dependency_ids != task.dependency_ids:
                await self._validate_dependencies_met(user_id, fresh)

        # Atomic: set assigned_agent + state=doing + version+=1
        updated = await self.task_repo.transition_task_state(
            user_id=user_id,
            task_id=task_id,
            new_state=TaskState.DOING,
            expected_version=expected_version,
            assigned_agent=agent_id,
        )

        logger.info("task claimed", extra={"task_id": task_id, "agent_id": agent_id})

        await self._emit_event(
            user_id=user_id,
            entity_type=EntityType.TASK,
            entity_id=task_id,
            action=ActionType.UPDATED,
            snapshot=updated.model_dump(mode="json"),
            changes={
                "state": {"old": current_state.value, "new": TaskState.DOING.value},
                "assigned_agent": {"old": task.assigned_agent, "new": agent_id},
            },
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(TaskSavedRequest(
                operation="claim", user_id=user_id, saved=updated,
                previous=task.model_copy(deep=True),
            ))
        # A claim is a transition with an agent attached, so it reuses that result type.
        return TaskTransitionResult(task=updated, plugin_warnings=plugin_warnings)

    # ---- Criteria ----

    async def add_criterion(
        self, user_id: UUID, task_id: int, criterion_data: CriterionCreate,
    ) -> CriterionWriteResult:
        await self._validate_criterion_target(user_id, task_id)

        plugin_warnings: list[PluginWarning] = []
        if self._write_plugin and self._write_plugin.has_before("criterion_add"):
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="criterion_add", user_id=user_id,
                submitted=CriterionAddSubmission(
                    task_id=task_id, criterion=criterion_data.model_copy(deep=True)),
                previous=None, proposed=criterion_data.model_copy(deep=True),
            ))
            # Re-check after the await: a handler must not let us add a criterion to a
            # task that was completed in the meantime.
            await self._validate_criterion_target(user_id, task_id)

        criterion = await self.task_repo.create_criterion(
            user_id=user_id, task_id=task_id, criterion_data=criterion_data,
        )
        logger.info("criterion added", extra={"criterion_id": criterion.id, "task_id": task_id})
        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(CriterionSavedRequest(
                operation="criterion_add", user_id=user_id, task_id=task_id,
                saved=criterion, previous=None,
            ))
        return CriterionWriteResult(criterion=criterion, plugin_warnings=plugin_warnings)

    async def update_criterion(
        self, user_id: UUID, criterion_id: int, criterion_data: CriterionUpdate,
    ) -> CriterionWriteResult:
        # The route is criterion-scoped, so the snapshot is read before the write.
        previous = await self._read_criterion_for_plugin(user_id, criterion_id)
        plugin_warnings: list[PluginWarning] = []
        if (
            self._write_plugin and previous is not None
            and self._write_plugin.has_before("criterion_update")
        ):
            proposed = Criterion.model_validate(
                previous.model_dump() | criterion_data.model_dump(exclude_unset=True),
            )
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="criterion_update", user_id=user_id,
                submitted=CriterionUpdateSubmission(
                    criterion_id=criterion_id,
                    criterion=criterion_data.model_copy(deep=True),
                ),
                previous=previous.model_copy(deep=True), proposed=proposed,
            ))
            previous = await self._read_criterion_for_plugin(user_id, criterion_id)

        criterion = await self.task_repo.update_criterion(
            user_id=user_id, criterion_id=criterion_id, criterion_data=criterion_data,
        )
        logger.info("criterion updated", extra={"criterion_id": criterion_id})
        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(CriterionSavedRequest(
                operation="criterion_update", user_id=user_id,
                task_id=criterion.task_id, saved=criterion, previous=previous,
            ))
        return CriterionWriteResult(criterion=criterion, plugin_warnings=plugin_warnings)

    async def delete_criterion(
        self, user_id: UUID, criterion_id: int,
    ) -> CriterionDeleteResult:
        previous = await self._read_criterion_for_plugin(user_id, criterion_id)
        plugin_warnings: list[PluginWarning] = []
        if (
            self._write_plugin and previous is not None
            and self._write_plugin.has_before("criterion_delete")
        ):
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="criterion_delete", user_id=user_id,
                submitted=CriterionDeleteSubmission(criterion_id=criterion_id),
                previous=previous.model_copy(deep=True), proposed=None,
            ))
            previous = await self._read_criterion_for_plugin(user_id, criterion_id)

        success = await self.task_repo.delete_criterion(user_id=user_id, criterion_id=criterion_id)
        if success:
            logger.info("criterion deleted", extra={"criterion_id": criterion_id})
            if self._write_plugin and previous is not None:
                plugin_warnings += await self._write_plugin.after_save(CriterionDeletedRequest(
                    user_id=user_id, deleted_criterion_id=criterion_id, previous=previous,
                ))
        return CriterionDeleteResult(success=success, plugin_warnings=plugin_warnings)

    # ---- Dependencies ----

    async def add_dependency(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> DependencyWriteResult:
        await self._validate_dependency_target(user_id, task_id, depends_on_task_id)

        plugin_warnings: list[PluginWarning] = []
        if self._write_plugin and self._write_plugin.has_before("dependency_add"):
            edge = TaskDependencyCreate(
                task_id=task_id, depends_on_task_id=depends_on_task_id,
            )
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="dependency_add", user_id=user_id,
                submitted=edge.model_copy(deep=True),
                previous=None, proposed=edge.model_copy(deep=True),
            ))
            # Re-validate after the await: existence, same-plan and cycle rules still
            # have to hold for the edge we are about to insert.
            await self._validate_dependency_target(user_id, task_id, depends_on_task_id)

        dep = await self.task_repo.add_dependency(
            user_id=user_id, task_id=task_id, depends_on_task_id=depends_on_task_id,
        )
        logger.info("dependency added", extra={"task_id": task_id, "depends_on": depends_on_task_id})
        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(DependencyAddedRequest(
                user_id=user_id, saved=dep,
            ))
        return DependencyWriteResult(dependency=dep, plugin_warnings=plugin_warnings)

    async def remove_dependency(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> DependencyDeleteResult:
        previous = await self._read_dependency_for_plugin(user_id, task_id, depends_on_task_id)
        plugin_warnings: list[PluginWarning] = []
        if (
            self._write_plugin and previous is not None
            and self._write_plugin.has_before("dependency_remove")
        ):
            plugin_warnings = await self._write_plugin.before_save(TaskWriteRequest(
                operation="dependency_remove", user_id=user_id,
                submitted=DependencyRemoveSubmission(
                    task_id=task_id, depends_on_task_id=depends_on_task_id,
                ),
                previous=previous.model_copy(deep=True), proposed=None,
            ))
            previous = await self._read_dependency_for_plugin(
                user_id, task_id, depends_on_task_id,
            )

        success = await self.task_repo.remove_dependency(
            user_id=user_id, task_id=task_id, depends_on_task_id=depends_on_task_id,
        )
        if success:
            logger.info("dependency removed", extra={"task_id": task_id, "depends_on": depends_on_task_id})
            if self._write_plugin and previous is not None:
                plugin_warnings += await self._write_plugin.after_save(DependencyRemovedRequest(
                    user_id=user_id, previous=previous,
                ))
        return DependencyDeleteResult(success=success, plugin_warnings=plugin_warnings)

    # ---- Private Helpers ----

    async def _validate_criterion_target(self, user_id: UUID, task_id: int) -> Task:
        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not task:
            raise NotFoundError(f"Task with id {task_id} not found")
        if TaskState(task.state) == TaskState.DONE:
            raise InvalidStateTransitionError("Cannot add criteria to a completed task")
        return task

    async def _validate_dependency_target(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> Task:
        """Existence, same-plan and cycle rules for a dependency edge.

        Run before a handler and again after it: no version guard covers this insert, so
        the rules must be checked against current state at the moment of the write.
        """
        task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=task_id)
        if not task:
            raise NotFoundError(f"Task with id {task_id} not found")

        dep_task = await self.task_repo.get_task_by_id(
            user_id=user_id, task_id=depends_on_task_id,
        )
        if not dep_task:
            raise NotFoundError(f"Task with id {depends_on_task_id} not found")

        await self._validate_same_plan(user_id, task_id, depends_on_task_id, task.plan_id)
        await self._validate_no_cycle(user_id, task_id, depends_on_task_id)
        return task

    async def _read_criterion_for_plugin(
        self, user_id: UUID, criterion_id: int,
    ) -> Criterion | None:
        """Prior snapshot for a hook; no read when no plugin is registered."""
        if self._write_plugin is None:
            return None
        return await self.task_repo.get_criterion_by_id(
            user_id=user_id, criterion_id=criterion_id,
        )

    async def _read_dependency_for_plugin(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> TaskDependency | None:
        """Prior snapshot for a hook; no read when no plugin is registered."""
        if self._write_plugin is None:
            return None
        return await self.task_repo.get_dependency(
            user_id=user_id, task_id=task_id, depends_on_task_id=depends_on_task_id,
        )

    async def _validate_dependencies_met(self, user_id: UUID, task: Task) -> None:
        """Check all dependencies are in done state."""
        dep_ids = task.dependency_ids
        if not dep_ids:
            return

        for dep_id in dep_ids:
            dep_task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=dep_id)
            if not dep_task or TaskState(dep_task.state) != TaskState.DONE:
                raise DependencyNotMetError(
                    f"Dependency task {dep_id} is not done "
                    f"(state: {dep_task.state if dep_task else 'not found'})",
                )

    async def _validate_all_criteria_met(self, user_id: UUID, task: Task) -> None:
        """Check all criteria have met=True. Tasks with zero criteria CAN be marked done."""
        criteria = await self.task_repo.get_criteria_for_task(user_id=user_id, task_id=task.id)
        if not criteria:
            return  # Zero criteria = can be done

        unmet = [c for c in criteria if not c.met]
        if unmet:
            raise InvalidStateTransitionError(
                f"Cannot mark task as done: {len(unmet)} acceptance criteria not met. "
                f"Unmet: {[c.description[:50] for c in unmet]}",
            )

    async def _validate_no_cycle(self, user_id: UUID, task_id: int, new_dep_id: int) -> None:
        """BFS from new_dep_id following existing 'depends_on' edges.
        If we reach task_id, adding this edge would create a cycle.
        """
        if task_id == new_dep_id:
            raise CyclicDependencyError("A task cannot depend on itself")

        visited: set[int] = set()
        queue: list[int] = [new_dep_id]

        while queue:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)

            deps = await self.task_repo.get_dependencies(user_id, current)
            for dep_id in deps:
                if dep_id == task_id:
                    raise CyclicDependencyError(
                        f"Adding dependency {task_id} -> {new_dep_id} would create a cycle "
                        f"(path exists from {new_dep_id} back to {task_id})",
                    )
                queue.append(dep_id)

    async def _validate_same_plan(
        self, user_id: UUID, task_id: int, dep_task_id: int, expected_plan_id: int,
    ) -> None:
        """Validate that the dependency task belongs to the same plan."""
        dep_task = await self.task_repo.get_task_by_id(user_id=user_id, task_id=dep_task_id)
        if not dep_task:
            raise NotFoundError(f"Task with id {dep_task_id} not found")
        if dep_task.plan_id != expected_plan_id:
            raise ValueError(
                f"Task {dep_task_id} belongs to plan {dep_task.plan_id}, "
                f"not plan {expected_plan_id}. Dependencies must be within the same plan.",
            )

    async def _plan_tasks_allow_completion(self, user_id: UUID, plan_id: int) -> bool:
        tasks = await self.task_repo.list_tasks(user_id=user_id, plan_id=plan_id)
        if not tasks:
            return False
        all_terminal = all(
            TaskState(t.state) in (TaskState.DONE, TaskState.CANCELLED)
            for t in tasks
        )
        has_done = any(TaskState(t.state) == TaskState.DONE for t in tasks)
        return all_terminal and has_done

    async def _check_plan_auto_completion(
        self, user_id: UUID, plan_id: int,
    ) -> list[PluginWarning]:
        """Complete an ACTIVE parent through plan policy after the task committed.

        Policy failure is advisory for this secondary mutation. Other failures
        retain existing propagation, even though the task has already committed.
        The plan repository compare-and-swaps on version for token-bearing
        updates; automatic completions carry no token and tolerate losing
        that race when the plan is already completed, so concurrent
        completions can both dispatch.
        Rechecking tasks after policy narrows the race window but is not atomic.
        """
        if not await self._plan_tasks_allow_completion(user_id, plan_id):
            return []
        try:
            plan = await self.plan_service.get_plan(user_id=user_id, plan_id=plan_id)
        except NotFoundError:
            return []
        if PlanStatus(plan.status) != PlanStatus.ACTIVE:
            return []
        logger.info("auto-completing plan", extra={"plan_id": plan_id})
        try:
            result = await self.plan_service.update_plan(
                user_id=user_id, plan_id=plan_id,
                plan_data=PlanUpdate(status=PlanStatus.COMPLETED), automatic=True,
                completion_guard=partial(self._plan_tasks_allow_completion, user_id, plan_id),
            )
        except PlanPluginRejectedError:
            return [PluginWarning(
                code="plan_auto_completion_rejected",
                message="The task change succeeded, but automatic plan completion was rejected by plan policy.",
            )]
        except (PlanPluginUnavailableError, PlanPluginStateChangedError):
            return [PluginWarning(
                code="plan_auto_completion_unavailable",
                message="The task change succeeded, but automatic plan completion was unavailable.",
            )]
        return result.plugin_warnings

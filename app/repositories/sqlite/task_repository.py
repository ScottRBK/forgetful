"""Task repository for SQLite data access operations"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import aliased, selectinload

from app.config.logging_config import logging
from app.exceptions import ConflictError, NotFoundError
from app.models.graph_models import GraphProjectionEntry
from app.models.plan_models import (
    Criterion,
    CriterionCreate,
    CriterionUpdate,
    Task,
    TaskCreate,
    TaskDependency,
    TaskPriority,
    TaskState,
    TaskSummary,
    TaskTitleEntry,
    TaskUpdate,
)
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import (
    CriteriaTable,
    TaskDependenciesTable,
    TasksTable,
)

logger = logging.getLogger(__name__)


class SqliteTaskRepository:
    """Repository for Task, Criterion, and TaskDependency operations in SQLite."""

    def __init__(self, db_adapter: SqliteDatabaseAdapter):
        self.db_adapter = db_adapter
        logger.info("Task repository initialized")

    # ---- Task CRUD ----

    async def create_task(self, user_id: UUID, task_data: TaskCreate) -> Task:
        logger.info("Creating task", extra={"plan_id": task_data.plan_id, "title": task_data.title})

        async with self.db_adapter.session(user_id) as session:
            data = task_data.model_dump(exclude={"criteria", "dependency_ids"})
            new_task = TasksTable(**data, user_id=str(user_id))
            session.add(new_task)
            await session.flush()
            await session.refresh(new_task, attribute_names=["criteria", "depends_on"])
            return Task.model_validate(new_task)

    async def get_task_by_id(self, user_id: UUID, task_id: int) -> Task | None:
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(TasksTable)
                .options(
                    selectinload(TasksTable.criteria),
                    selectinload(TasksTable.depends_on),
                )
                .where(TasksTable.user_id == str(user_id), TasksTable.id == task_id)
            )
            result = await session.execute(stmt)
            task_orm = result.scalar_one_or_none()
            if task_orm:
                return Task.model_validate(task_orm)
            return None

    async def list_tasks(
        self,
        user_id: UUID,
        plan_id: int,
        state: TaskState | None = None,
        priority: TaskPriority | None = None,
        assigned_agent: str | None = None,
    ) -> list[TaskSummary]:
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(TasksTable)
                .options(
                    selectinload(TasksTable.criteria),
                    selectinload(TasksTable.depends_on),
                )
                .where(TasksTable.user_id == str(user_id), TasksTable.plan_id == plan_id)
            )
            if state:
                stmt = stmt.where(TasksTable.state == state.value)
            if priority:
                stmt = stmt.where(TasksTable.priority == priority.value)
            if assigned_agent:
                stmt = stmt.where(TasksTable.assigned_agent == assigned_agent)
            stmt = stmt.order_by(TasksTable.created_at.asc())

            result = await session.execute(stmt)
            tasks_orm = result.scalars().all()

            # One batched lookup for every dependency target, not one per edge.
            # Missing or inaccessible targets stay absent, so they still block.
            dep_states: dict[int, str] = {}
            all_dep_ids = {d.depends_on_task_id for t in tasks_orm for d in t.depends_on}
            if all_dep_ids:
                dep_stmt = select(TasksTable.id, TasksTable.state).where(
                    TasksTable.user_id == str(user_id),
                    TasksTable.id.in_(sorted(all_dep_ids)),
                )
                dep_result = await session.execute(dep_stmt)
                dep_states = dict(dep_result.all())

            summaries = []
            for t in tasks_orm:
                criteria_met = sum(1 for c in t.criteria if c.met)
                criteria_total = len(t.criteria)
                dep_ids = [d.depends_on_task_id for d in t.depends_on]
                blocked = any(
                    dep_states.get(dep_id) != TaskState.DONE.value for dep_id in dep_ids
                )

                summaries.append(TaskSummary(
                    id=t.id,
                    title=t.title,
                    plan_id=t.plan_id,
                    state=TaskState(t.state),
                    priority=TaskPriority(t.priority),
                    assigned_agent=t.assigned_agent,
                    version=t.version,
                    criteria_met=criteria_met,
                    criteria_total=criteria_total,
                    blocked=blocked,
                    dependency_ids=dep_ids,
                    created_at=t.created_at,
                    updated_at=t.updated_at,
                ))
            return summaries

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
        """Return a counted SQL page using only summary columns.

        The dependency IDs of the page's tasks are read in one batched query. The count,
        the page and that batched read share one snapshot, so ``blocked`` and
        ``dependency_ids`` always agree.
        """
        async with self.db_adapter.snapshot_session(user_id) as session:
            conditions = [TasksTable.user_id == str(user_id), TasksTable.plan_id == plan_id]
            if state:
                conditions.append(TasksTable.state == state.value)
            if priority:
                conditions.append(TasksTable.priority == priority.value)
            if assigned_agent:
                conditions.append(TasksTable.assigned_agent == assigned_agent)

            # Count the same parent relationships used by the unpaged summaries.
            criteria_total = (
                select(func.count(CriteriaTable.id))
                .where(CriteriaTable.task_id == TasksTable.id)
                .correlate(TasksTable)
                .scalar_subquery()
                .label("criteria_total")
            )
            criteria_met = (
                select(func.count(CriteriaTable.id))
                .where(CriteriaTable.task_id == TasksTable.id, CriteriaTable.met.is_(True))
                .correlate(TasksTable)
                .scalar_subquery()
                .label("criteria_met")
            )
            target = aliased(TasksTable)
            owned_done_target = (
                select(target.id)
                .where(
                    target.id == TaskDependenciesTable.depends_on_task_id,
                    target.user_id == str(user_id),
                    target.state == TaskState.DONE.value,
                )
                .correlate(TaskDependenciesTable)
                .exists()
            )
            # Missing or inaccessible targets also block, just as the unpaged lookup does.
            blocked = (
                select(TaskDependenciesTable.id)
                .where(
                    TaskDependenciesTable.task_id == TasksTable.id,
                    ~owned_done_target,
                )
                .correlate(TasksTable)
                .exists()
                .label("blocked")
            )

            count_stmt = select(func.count(TasksTable.id)).where(*conditions)
            total = await session.scalar(count_stmt)
            stmt = (
                select(
                    TasksTable.id,
                    TasksTable.title,
                    TasksTable.plan_id,
                    TasksTable.state,
                    TasksTable.priority,
                    TasksTable.assigned_agent,
                    TasksTable.version,
                    criteria_met,
                    criteria_total,
                    blocked,
                    TasksTable.created_at,
                    TasksTable.updated_at,
                )
                .where(*conditions)
                .order_by(
                    TasksTable.created_at.asc(),
                    TasksTable.id.asc(),
                )
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            rows = result.mappings().all()
            if not rows:
                return [], total or 0

            deps_by_task = await self._dependency_ids_by_task(
                session, [row["id"] for row in rows],
            )
            return [
                TaskSummary.model_validate({
                    **row,
                    "dependency_ids": deps_by_task.get(row["id"], []),
                })
                for row in rows
            ], total or 0

    async def _dependency_ids_by_task(
        self, session, task_ids: list[int],
    ) -> dict[int, list[int]]:
        """Read the dependency IDs of many tasks in one query, each list ascending."""
        stmt = (
            select(
                TaskDependenciesTable.task_id,
                TaskDependenciesTable.depends_on_task_id,
            )
            .where(TaskDependenciesTable.task_id.in_(task_ids))
            # Same column order as ix_task_deps_unique, so the index can supply the sort.
            .order_by(
                TaskDependenciesTable.task_id.asc(),
                TaskDependenciesTable.depends_on_task_id.asc(),
            )
        )
        deps_by_task: dict[int, list[int]] = {}
        for task_id, dep_id in (await session.execute(stmt)).all():
            deps_by_task.setdefault(task_id, []).append(dep_id)
        return deps_by_task

    async def list_tasks_for_user(
        self,
        user_id: UUID,
        plan_ids: list[int] | None = None,
    ) -> list[TaskSummary]:
        if plan_ids is not None and len(plan_ids) == 0:
            return []
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(TasksTable)
                .options(
                    selectinload(TasksTable.criteria),
                    selectinload(TasksTable.depends_on),
                )
                .where(TasksTable.user_id == str(user_id))
            )
            if plan_ids is not None:
                stmt = stmt.where(TasksTable.plan_id.in_(plan_ids))
            stmt = stmt.order_by(TasksTable.created_at.asc())

            result = await session.execute(stmt)
            tasks_orm = result.scalars().all()

            dep_states: dict[int, str] = {}
            all_dep_ids = {d.depends_on_task_id for t in tasks_orm for d in t.depends_on}
            if all_dep_ids:
                dep_stmt = select(TasksTable.id, TasksTable.state).where(
                    TasksTable.user_id == str(user_id),
                    TasksTable.id.in_(sorted(all_dep_ids)),
                )
                dep_result = await session.execute(dep_stmt)
                dep_states = dict(dep_result.all())

            summaries = []
            for t in tasks_orm:
                criteria_met = sum(1 for c in t.criteria if c.met)
                criteria_total = len(t.criteria)
                dep_ids = [d.depends_on_task_id for d in t.depends_on]
                blocked = any(
                    dep_states.get(dep_id) != TaskState.DONE.value for dep_id in dep_ids
                )

                summaries.append(TaskSummary(
                    id=t.id,
                    title=t.title,
                    plan_id=t.plan_id,
                    state=TaskState(t.state),
                    priority=TaskPriority(t.priority),
                    assigned_agent=t.assigned_agent,
                    version=t.version,
                    criteria_met=criteria_met,
                    criteria_total=criteria_total,
                    blocked=blocked,
                    dependency_ids=dep_ids,
                    created_at=t.created_at,
                    updated_at=t.updated_at,
                ))
            return summaries

    async def update_task(
        self, user_id: UUID, task_id: int, task_data: TaskUpdate,
    ) -> Task:
        update_data = task_data.model_dump(exclude_unset=True)
        if not update_data:
            return await self.get_task_by_id(user_id, task_id)

        async with self.db_adapter.session(user_id) as session:
            update_data["updated_at"] = datetime.now(UTC)
            stmt = (
                update(TasksTable)
                .where(TasksTable.user_id == str(user_id), TasksTable.id == task_id)
                .values(**update_data)
                .returning(TasksTable)
            )
            result = await session.execute(stmt)
            task_orm = result.scalar_one_or_none()
            if not task_orm:
                raise NotFoundError(f"Task with id {task_id} not found")
            await session.refresh(task_orm, attribute_names=["criteria", "depends_on"])
            return Task.model_validate(task_orm)

    async def delete_task(self, user_id: UUID, task_id: int) -> bool:
        async with self.db_adapter.session(user_id) as session:
            stmt = delete(TasksTable).where(
                TasksTable.user_id == str(user_id), TasksTable.id == task_id,
            )
            result = await session.execute(stmt)
            return result.rowcount > 0

    # ---- Atomic state transition ----

    async def transition_task_state(
        self,
        user_id: UUID,
        task_id: int,
        new_state: TaskState,
        expected_version: int,
        assigned_agent: str | None = None,
    ) -> Task:
        async with self.db_adapter.session(user_id) as session:
            now = datetime.now(UTC)
            values = {
                "state": new_state.value,
                "version": expected_version + 1,
                "updated_at": now,
            }
            if assigned_agent is not None:
                values["assigned_agent"] = assigned_agent

            stmt = (
                update(TasksTable)
                .where(
                    TasksTable.user_id == str(user_id),
                    TasksTable.id == task_id,
                    TasksTable.version == expected_version,
                )
                .values(**values)
                .returning(TasksTable)
            )
            result = await session.execute(stmt)
            task_orm = result.scalar_one_or_none()

            if task_orm is None:
                # Distinguish not-found vs version conflict
                check = await session.execute(
                    select(TasksTable).where(
                        TasksTable.user_id == str(user_id),
                        TasksTable.id == task_id,
                    ),
                )
                exists = check.scalar_one_or_none()
                if not exists:
                    raise NotFoundError(f"Task with id {task_id} not found")
                raise ConflictError(
                    f"Version conflict for task {task_id}: expected {expected_version}, "
                    f"current is {exists.version}",
                )

            await session.refresh(task_orm, attribute_names=["criteria", "depends_on"])
            return Task.model_validate(task_orm)

    # ---- Criteria CRUD ----

    async def create_criterion(
        self, user_id: UUID, task_id: int, criterion_data: CriterionCreate,
    ) -> Criterion:
        async with self.db_adapter.session(user_id) as session:
            new_criterion = CriteriaTable(
                user_id=str(user_id),
                task_id=task_id,
                description=criterion_data.description,
            )
            session.add(new_criterion)
            await session.flush()
            return Criterion.model_validate(new_criterion)

    async def update_criterion(
        self, user_id: UUID, criterion_id: int, criterion_data: CriterionUpdate,
    ) -> Criterion:
        async with self.db_adapter.session(user_id) as session:
            update_data = criterion_data.model_dump(exclude_unset=True)
            if not update_data:
                stmt = select(CriteriaTable).where(
                    CriteriaTable.user_id == str(user_id),
                    CriteriaTable.id == criterion_id,
                )
                result = await session.execute(stmt)
                c = result.scalar_one_or_none()
                if not c:
                    raise NotFoundError(f"Criterion with id {criterion_id} not found")
                return Criterion.model_validate(c)

            # Auto-set met_at when met changes to True
            if update_data.get("met") is True:
                update_data["met_at"] = datetime.now(UTC)
            elif update_data.get("met") is False:
                update_data["met_at"] = None

            update_data["updated_at"] = datetime.now(UTC)

            stmt = (
                update(CriteriaTable)
                .where(
                    CriteriaTable.user_id == str(user_id),
                    CriteriaTable.id == criterion_id,
                )
                .values(**update_data)
                .returning(CriteriaTable)
            )
            result = await session.execute(stmt)
            c = result.scalar_one_or_none()
            if not c:
                raise NotFoundError(f"Criterion with id {criterion_id} not found")
            return Criterion.model_validate(c)

    async def delete_criterion(self, user_id: UUID, criterion_id: int) -> bool:
        async with self.db_adapter.session(user_id) as session:
            stmt = delete(CriteriaTable).where(
                CriteriaTable.user_id == str(user_id),
                CriteriaTable.id == criterion_id,
            )
            result = await session.execute(stmt)
            return result.rowcount > 0

    async def get_criterion_by_id(
        self, user_id: UUID, criterion_id: int,
    ) -> Criterion | None:
        """Read one criterion, for the pre-write snapshot a plugin phase receives."""
        async with self.db_adapter.session(user_id) as session:
            stmt = select(CriteriaTable).where(
                CriteriaTable.user_id == str(user_id),
                CriteriaTable.id == criterion_id,
            )
            result = await session.execute(stmt)
            criterion = result.scalar_one_or_none()
            return None if criterion is None else Criterion.model_validate(criterion)

    async def get_criteria_for_task(
        self, user_id: UUID, task_id: int,
    ) -> list[Criterion]:
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(CriteriaTable)
                .where(
                    CriteriaTable.user_id == str(user_id),
                    CriteriaTable.task_id == task_id,
                )
                .order_by(CriteriaTable.created_at.asc())
            )
            result = await session.execute(stmt)
            return [Criterion.model_validate(c) for c in result.scalars().all()]

    # ---- Dependencies ----

    async def list_graph_entries(
        self,
        user_id: UUID,
        *,
        plan_ids: list[int] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[GraphProjectionEntry], int]:
        """Narrow task rows (id, title, plan_id) for compact."""
        if plan_ids is not None and len(plan_ids) == 0:
            return [], 0
        conditions = [TasksTable.user_id == str(user_id)]
        if plan_ids is not None:
            conditions.append(TasksTable.plan_id.in_(plan_ids))
        stmt = (
            select(TasksTable.id, TasksTable.title, TasksTable.plan_id)
            .where(*conditions)
            .order_by(TasksTable.created_at.asc())
        )
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        count_stmt = select(func.count()).select_from(TasksTable).where(*conditions)
        async with self.db_adapter.session(user_id) as session:
            total = await session.scalar(count_stmt)
            rows = (await session.execute(stmt)).all()
        return [
            GraphProjectionEntry(id=r[0], label=r[1], plan_id=r[2]) for r in rows
        ], total or 0

    async def list_titles_by_ids(
        self,
        user_id: UUID,
        task_ids: list[int],
    ) -> list[TaskTitleEntry]:
        """Return id and title for the caller-owned tasks among these ids.

        Ids that are missing or owned by another user are omitted.
        """
        if not task_ids:
            return []
        async with self.db_adapter.session(user_id) as session:
            rows = (await session.execute(
                select(TasksTable.id, TasksTable.title).where(
                    TasksTable.user_id == str(user_id),
                    TasksTable.id.in_(task_ids),
                ),
            )).all()
        by_id = {row[0]: row[1] for row in rows}
        return [
            TaskTitleEntry(id=task_id, title=by_id[task_id])
            for task_id in task_ids
            if task_id in by_id
        ]

    async def add_dependency(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> TaskDependency:
        async with self.db_adapter.session(user_id) as session:
            dep = TaskDependenciesTable(
                user_id=str(user_id),
                task_id=task_id,
                depends_on_task_id=depends_on_task_id,
            )
            session.add(dep)
            await session.flush()
            return TaskDependency.model_validate(dep)

    async def remove_dependency(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> bool:
        async with self.db_adapter.session(user_id) as session:
            stmt = delete(TaskDependenciesTable).where(
                TaskDependenciesTable.user_id == str(user_id),
                TaskDependenciesTable.task_id == task_id,
                TaskDependenciesTable.depends_on_task_id == depends_on_task_id,
            )
            result = await session.execute(stmt)
            return result.rowcount > 0

    async def get_dependency(
        self, user_id: UUID, task_id: int, depends_on_task_id: int,
    ) -> TaskDependency | None:
        """Read one edge, for the pre-write snapshot a plugin phase receives."""
        async with self.db_adapter.session(user_id) as session:
            stmt = select(TaskDependenciesTable).where(
                TaskDependenciesTable.user_id == str(user_id),
                TaskDependenciesTable.task_id == task_id,
                TaskDependenciesTable.depends_on_task_id == depends_on_task_id,
            )
            result = await session.execute(stmt)
            dependency = result.scalar_one_or_none()
            return None if dependency is None else TaskDependency.model_validate(dependency)

    async def get_dependencies(self, user_id: UUID, task_id: int) -> list[int]:
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(TaskDependenciesTable.depends_on_task_id)
                .where(
                    TaskDependenciesTable.user_id == str(user_id),
                    TaskDependenciesTable.task_id == task_id,
                )
                .order_by(TaskDependenciesTable.depends_on_task_id.asc())
            )
            result = await session.execute(stmt)
            return [row[0] for row in result.all()]

    async def get_dependents(self, user_id: UUID, task_id: int) -> list[int]:
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                select(TaskDependenciesTable.task_id)
                .where(
                    TaskDependenciesTable.user_id == str(user_id),
                    TaskDependenciesTable.depends_on_task_id == task_id,
                )
            )
            result = await session.execute(stmt)
            return [row[0] for row in result.all()]

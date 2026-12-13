"""Shared E2E contract for TaskSummary.dependency_ids across SQLite and PostgreSQL.

Covers REST GET /api/v1/tasks (paged), MCP query_tasks, and list_tasks_for_user,
matching GET /api/v1/tasks/{task_id} and MCP get_task.
"""

import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace

from sqlalchemy import text

from app.config.settings import settings
from app.middleware.auth import get_user_from_auth
from app.models.plan_models import PlanCreate, TaskCreate, TaskState
from app.models.project_models import ProjectCreate
from app.models.user_models import UserCreate
from tests.list_pagination_cases import capture_sql

# The batched dependency read in list_tasks_page. Anchored at the start, so the page query's
# correlated `blocked` subquery on task_dependencies never matches.
DEPENDENCY_BATCH_SQL = re.compile(
    r"\s*select\s+task_dependencies\.task_id\s*,\s*task_dependencies\.depends_on_task_id\s+"
    r"from\s+task_dependencies\s+where\s+task_dependencies\.task_id\s+in\b",
    re.IGNORECASE,
)


@dataclass
class TaskSummaryEnvironment:
    http_client: object
    mcp_client: object
    app: object

    async def user(self):
        return await get_user_from_auth(SimpleNamespace(fastmcp=self.app))

    @property
    def adapter(self):
        return self.app.task_service.task_repo.db_adapter

    async def create_project(self, name: str) -> int:
        response = await self.http_client.post(
            "/api/v1/projects",
            json={
                "name": name,
                "description": f"Project for {name}",
                "project_type": "development",
                "status": "active",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    async def create_active_plan(self, project_id: int, title: str) -> int:
        response = await self.http_client.post(
            "/api/v1/plans",
            json={"project_id": project_id, "title": title, "status": "active"},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    async def create_task(
        self, plan_id: int, title: str, dependency_ids: list[int] | None = None,
    ) -> dict:
        payload: dict = {"plan_id": plan_id, "title": title}
        if dependency_ids is not None:
            payload["dependency_ids"] = dependency_ids
        response = await self.http_client.post("/api/v1/tasks", json=payload)
        assert response.status_code == 201, response.text
        return response.json()

    async def get_task_rest(self, task_id: int) -> dict:
        response = await self.http_client.get(f"/api/v1/tasks/{task_id}")
        assert response.status_code == 200, response.text
        return response.json()

    async def list_tasks_rest(
        self, plan_id: int, *, limit: int = 20, offset: int = 0,
    ) -> dict:
        response = await self.http_client.get(
            "/api/v1/tasks",
            params={"plan_id": plan_id, "limit": limit, "offset": offset},
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def query_tasks_mcp(self, plan_id: int) -> dict:
        result = await self.mcp_client.call_tool(
            "execute_forgetful_tool",
            {"tool_name": "query_tasks", "arguments": {"plan_id": plan_id}},
        )
        assert result.data is not None
        return result.data

    async def get_task_mcp(self, task_id: int) -> dict:
        result = await self.mcp_client.call_tool(
            "execute_forgetful_tool",
            {"tool_name": "get_task", "arguments": {"task_id": task_id}},
        )
        assert result.data is not None
        return result.data


def dependency_batch_queries(statements: list[dict]) -> list[dict]:
    return [row for row in statements if DEPENDENCY_BATCH_SQL.match(row["sql"])]


@asynccontextmanager
async def separate_connection_store(env: TaskSummaryEnvironment, monkeypatch, tmp_path):
    """Yield (user_id, plan_id, task_repo) where each session gets its own connection.

    In-memory SQLite shares one connection, so SQLite runs use a file database here.
    """
    repo = env.app.task_service.task_repo
    if "sqlite" not in type(repo).__module__:
        user = await env.user()
        project_id = await env.create_project("dep-ids-snapshot")
        yield user.id, await env.create_active_plan(project_id, "Snapshot Plan"), repo
        return

    from app.repositories.sqlite.plan_repository import SqlitePlanRepository
    from app.repositories.sqlite.project_repository import SqliteProjectRepository
    from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
    from app.repositories.sqlite.task_repository import SqliteTaskRepository
    from app.repositories.sqlite.user_repository import SqliteUserRepository

    with monkeypatch.context() as config:
        config.setattr(settings, "SQLITE_MEMORY", False)
        config.setattr(settings, "SQLITE_PATH", str(tmp_path / "task-summary-snapshot.db"))
        adapter = SqliteDatabaseAdapter()
        await adapter.init_db()
    try:
        user = await SqliteUserRepository(adapter).create_user(UserCreate(
            external_id="snapshot-owner", name="Snapshot owner", email="snapshot@example.test",
        ))
        project = await SqliteProjectRepository(adapter).create_project(user.id, ProjectCreate(
            name="dep-ids-snapshot", description="Snapshot project", project_type="development",
        ))
        plan = await SqlitePlanRepository(adapter).create_plan(user.id, PlanCreate(
            title="Snapshot Plan", project_id=project.id,
        ))
        yield user.id, plan.id, SqliteTaskRepository(adapter)
    finally:
        await adapter._engine.dispose()


class TaskSummaryDependencyCases:
    """Shared assertions run against both real SQLite and real PostgreSQL."""

    async def test_summary_dependency_ids_multiple_none_and_order_match_detail(
        self, task_summary_env,
    ):
        """REST list, MCP query_tasks, and list_tasks_for_user match detail dependency_ids."""
        env = task_summary_env
        project_id = await env.create_project("dep-ids-main")
        plan_id = await env.create_active_plan(project_id, "Main Plan")

        t1 = await env.create_task(plan_id, "Task 1")
        t2 = await env.create_task(plan_id, "Task 2")
        t3 = await env.create_task(plan_id, "Task 3")
        # Add dependencies in non-monotonic order (t3, then t1, then t2) to assert exact order parity
        dependent = await env.create_task(
            plan_id, "Dependent Task", dependency_ids=[t3["id"], t1["id"], t2["id"]],
        )

        # Detail endpoints are the source of truth
        rest_details = {
            tid: await env.get_task_rest(tid)
            for tid in (t1["id"], t2["id"], t3["id"], dependent["id"])
        }
        mcp_details = {
            tid: await env.get_task_mcp(tid)
            for tid in (t1["id"], t2["id"], t3["id"], dependent["id"])
        }
        assert rest_details[t1["id"]]["dependency_ids"] == []
        assert rest_details[dependent["id"]]["dependency_ids"] == sorted([t3["id"], t1["id"], t2["id"]])
        for tid in rest_details:
            assert mcp_details[tid]["dependency_ids"] == rest_details[tid]["dependency_ids"]

        # REST GET /api/v1/tasks (paged SQL path)
        rest_list = await env.list_tasks_rest(plan_id)
        rest_by_id = {row["id"]: row for row in rest_list["tasks"]}
        for tid, detail in rest_details.items():
            assert rest_by_id[tid]["dependency_ids"] == detail["dependency_ids"]
        assert rest_by_id[t1["id"]]["dependency_ids"] == []

        # MCP query_tasks (unpaged list_tasks path)
        mcp_list = await env.query_tasks_mcp(plan_id)
        mcp_by_id = {row["id"]: row for row in mcp_list["tasks"]}
        for tid, detail in mcp_details.items():
            assert mcp_by_id[tid]["dependency_ids"] == detail["dependency_ids"]
        assert mcp_by_id[t1["id"]]["dependency_ids"] == []

        # Per-user list_tasks_for_user path
        user = await env.user()
        user_tasks = await env.app.task_service.list_tasks_for_user(
            user_id=user.id, plan_ids=[plan_id],
        )
        user_by_id = {t.id: t for t in user_tasks}
        for tid, detail in rest_details.items():
            assert user_by_id[tid].dependency_ids == detail["dependency_ids"]

        # Removing a dependency updates summaries to match detail
        del_resp = await env.http_client.delete(
            f"/api/v1/tasks/{dependent['id']}/dependencies/{t1['id']}",
        )
        assert del_resp.status_code == 200, del_resp.text
        updated_detail = await env.get_task_rest(dependent["id"])
        assert updated_detail["dependency_ids"] == sorted([t2["id"], t3["id"]])
        updated_rest_row = next(
            r for r in (await env.list_tasks_rest(plan_id))["tasks"] if r["id"] == dependent["id"]
        )
        updated_mcp_row = next(
            r for r in (await env.query_tasks_mcp(plan_id))["tasks"] if r["id"] == dependent["id"]
        )
        assert updated_rest_row["dependency_ids"] == updated_detail["dependency_ids"]
        assert updated_mcp_row["dependency_ids"] == updated_detail["dependency_ids"]
        assert updated_rest_row["blocked"] is True

        # Completed dependencies stop blocking the task but stay in dependency_ids
        async with env.adapter.system_session() as session:
            await session.execute(
                text("UPDATE tasks SET state = :state WHERE id IN (:first, :second)"),
                {"state": TaskState.DONE.value, "first": t2["id"], "second": t3["id"]},
            )
        done_rest_row = next(
            r for r in (await env.list_tasks_rest(plan_id))["tasks"] if r["id"] == dependent["id"]
        )
        done_mcp_row = next(
            r for r in (await env.query_tasks_mcp(plan_id))["tasks"] if r["id"] == dependent["id"]
        )
        for row in (done_rest_row, done_mcp_row):
            assert (row["blocked"], row["dependency_ids"]) == (
                False, updated_detail["dependency_ids"],
            ), row

    async def test_summary_includes_cross_plan_dependency_matching_detail(
        self, task_summary_env,
    ):
        """A dependency pointing at a task in another plan is preserved on every summary path."""
        env = task_summary_env
        project_id = await env.create_project("dep-ids-cross-plan")
        plan_a = await env.create_active_plan(project_id, "Plan A")
        plan_b = await env.create_active_plan(project_id, "Plan B")

        in_plan_dep = await env.create_task(plan_a, "Plan A Prereq")
        other_plan_dep = await env.create_task(plan_b, "Plan B Prereq")
        task_a = await env.create_task(
            plan_a, "Plan A Task", dependency_ids=[in_plan_dep["id"]],
        )

        # Service rejects cross-plan adds on write, but the DB allows it; add via repository
        # to verify list queries do not filter dependency_ids by the queried plan_id.
        user = await env.user()
        await env.app.task_service.task_repo.add_dependency(
            user_id=user.id,
            task_id=task_a["id"],
            depends_on_task_id=other_plan_dep["id"],
        )

        detail_rest = await env.get_task_rest(task_a["id"])
        detail_mcp = await env.get_task_mcp(task_a["id"])
        expected = sorted([in_plan_dep["id"], other_plan_dep["id"]])
        assert detail_rest["dependency_ids"] == expected
        assert detail_mcp["dependency_ids"] == expected

        # REST paged list for Plan A
        rest_list = await env.list_tasks_rest(plan_a)
        rest_row = next(r for r in rest_list["tasks"] if r["id"] == task_a["id"])
        assert rest_row["dependency_ids"] == detail_rest["dependency_ids"]

        # MCP query_tasks for Plan A
        mcp_list = await env.query_tasks_mcp(plan_a)
        mcp_row = next(r for r in mcp_list["tasks"] if r["id"] == task_a["id"])
        assert mcp_row["dependency_ids"] == detail_mcp["dependency_ids"]

        # list_tasks_for_user scoped only to Plan A
        user_tasks = await env.app.task_service.list_tasks_for_user(
            user_id=user.id, plan_ids=[plan_a],
        )
        user_row = next(t for t in user_tasks if t.id == task_a["id"])
        assert user_row.dependency_ids == detail_rest["dependency_ids"]

    async def test_page_boundary_preserves_dependencies_and_avoids_n_plus_one(
        self, task_summary_env,
    ):
        """Tasks on page 2 keep dependencies on page 1 tasks, loaded in one batch SQL query."""
        env = task_summary_env
        project_id = await env.create_project("dep-ids-paging")
        plan_id = await env.create_active_plan(project_id, "Paging Plan")

        t1 = await env.create_task(plan_id, "Page 1 Task A")
        t2 = await env.create_task(plan_id, "Page 1 Task B", dependency_ids=[t1["id"]])
        t3 = await env.create_task(plan_id, "Page 2 Task C", dependency_ids=[t2["id"], t1["id"]])
        t4 = await env.create_task(plan_id, "Page 2 Task D", dependency_ids=[t3["id"]])
        t5 = await env.create_task(plan_id, "Page 3 Task E")

        # Page 1: limit=2, offset=0 -> t1, t2
        page1 = await env.list_tasks_rest(plan_id, limit=2, offset=0)
        assert page1["total"] == 5
        assert [row["id"] for row in page1["tasks"]] == [t1["id"], t2["id"]]
        assert page1["tasks"][0]["dependency_ids"] == []
        assert page1["tasks"][1]["dependency_ids"] == [t1["id"]]

        # Page 2: limit=2, offset=2 -> t3, t4 (both depend on tasks from page 1 / page 2)
        page2 = await env.list_tasks_rest(plan_id, limit=2, offset=2)
        assert page2["total"] == 5
        assert [row["id"] for row in page2["tasks"]] == [t3["id"], t4["id"]]
        detail_t3 = await env.get_task_rest(t3["id"])
        detail_t4 = await env.get_task_rest(t4["id"])
        assert page2["tasks"][0]["dependency_ids"] == detail_t3["dependency_ids"] == sorted([t2["id"], t1["id"]])
        assert page2["tasks"][1]["dependency_ids"] == detail_t4["dependency_ids"] == [t3["id"]]

        # Page 3: task with no deps returns []
        page3 = await env.list_tasks_rest(plan_id, limit=2, offset=4)
        assert [row["id"] for row in page3["tasks"]] == [t5["id"]]
        assert page3["tasks"][0]["dependency_ids"] == []

        # Empty page beyond the end: no task IDs, so no dependency batch query
        with capture_sql(env) as statements:
            empty_page = await env.list_tasks_rest(plan_id, limit=2, offset=10)
        assert empty_page["tasks"] == []
        assert empty_page["total"] == 5
        assert any("from tasks" in row["sql"].lower() for row in statements), statements
        assert dependency_batch_queries(statements) == [], statements

        # No N+1 queries: one page of all 5 tasks runs exactly one dependency batch query
        with capture_sql(env) as statements:
            all_page = await env.list_tasks_rest(plan_id, limit=10, offset=0)
        assert len(all_page["tasks"]) == 5
        assert len(dependency_batch_queries(statements)) == 1, statements

    async def test_page_reads_blocked_and_dependency_ids_from_one_snapshot(
        self, task_summary_env, monkeypatch, tmp_path,
    ):
        """A dependency removed between the page and dependency reads cannot split a row."""
        async with separate_connection_store(task_summary_env, monkeypatch, tmp_path) as store:
            user_id, plan_id, repo = store
            prereq = await repo.create_task(user_id, TaskCreate(title="Prereq", plan_id=plan_id))
            dependent = await repo.create_task(
                user_id, TaskCreate(title="Dependent", plan_id=plan_id),
            )
            await repo.add_dependency(user_id, dependent.id, prereq.id)

            read_dependencies = repo._dependency_ids_by_task
            removed = []

            async def remove_between_reads(session, task_ids):
                # The writer uses its own connection and commits before the batch read.
                removed.append(await repo.remove_dependency(user_id, dependent.id, prereq.id))
                return await read_dependencies(session, task_ids)

            with monkeypatch.context() as patch:
                patch.setattr(repo, "_dependency_ids_by_task", remove_between_reads)
                during, _ = await repo.list_tasks_page(user_id, plan_id, limit=10, offset=0)
            after, _ = await repo.list_tasks_page(user_id, plan_id, limit=10, offset=0)

        assert removed == [True]
        row = next(t for t in during if t.id == dependent.id)
        assert (row.blocked, row.dependency_ids) == (True, [prereq.id]), row
        row = next(t for t in after if t.id == dependent.id)
        assert (row.blocked, row.dependency_ids) == (False, []), row

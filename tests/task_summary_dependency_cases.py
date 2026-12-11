"""Shared E2E contract for TaskSummary.dependency_ids across SQLite and PostgreSQL.

Covers REST GET /api/v1/tasks (paged), MCP query_tasks, and list_tasks_for_user,
matching GET /api/v1/tasks/{task_id} and MCP get_task.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace

from sqlalchemy import event

from app.middleware.auth import get_user_from_auth


@dataclass
class TaskSummaryEnvironment:
    http_client: object
    mcp_client: object
    app: object
    backend: str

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


@contextmanager
def capture_sql_statements(env: TaskSummaryEnvironment):
    statements: list[str] = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    engine = env.adapter._engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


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
            assert "dependency_ids" in rest_by_id[tid]
            assert rest_by_id[tid]["dependency_ids"] is not None
            assert rest_by_id[tid]["dependency_ids"] == detail["dependency_ids"]
        assert rest_by_id[t1["id"]]["dependency_ids"] == []

        # MCP query_tasks (unpaged list_tasks path)
        mcp_list = await env.query_tasks_mcp(plan_id)
        mcp_by_id = {row["id"]: row for row in mcp_list["tasks"]}
        for tid, detail in mcp_details.items():
            assert "dependency_ids" in mcp_by_id[tid]
            assert mcp_by_id[tid]["dependency_ids"] is not None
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

        # Empty page beyond end
        empty_page = await env.list_tasks_rest(plan_id, limit=2, offset=10)
        assert empty_page["tasks"] == []
        assert empty_page["total"] == 5

        # No N+1 queries: fetching all 5 tasks in one page runs at most 1 dependency batch query
        # (user lookup if uncached + count + page select + 1 batch deps select).
        with capture_sql_statements(env) as statements:
            all_page = await env.list_tasks_rest(plan_id, limit=10, offset=0)
        assert len(all_page["tasks"]) == 5
        dep_batch_selects = [
            sql for sql in statements
            if sql.lstrip().upper().startswith("SELECT")
            and "FROM task_dependencies" in sql
            and "LIMIT" not in sql.upper()
        ]
        assert len(dep_batch_selects) == 1, statements

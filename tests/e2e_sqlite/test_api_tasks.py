"""E2E tests for Task REST API endpoints (SQLite)."""
import pytest


class TestTaskAPICrud:
    """Test Task GET operations."""

    @pytest.mark.asyncio
    async def test_list_tasks_invalid_plan_id(self, http_client):
        """GET /api/v1/tasks returns 400 for invalid plan_id."""
        response = await http_client.get("/api/v1/tasks?plan_id=not-an-int")
        assert response.status_code == 400
        assert "Invalid value for 'plan_id'" in response.json()["error"]

    @pytest.mark.asyncio
    async def test_list_tasks_invalid_state(self, http_client):
        """GET /api/v1/tasks returns 400 for invalid state."""
        response = await http_client.get("/api/v1/tasks?plan_id=1&state=bogus")
        assert response.status_code == 400
        assert "Invalid state: bogus" in response.json()["error"]

    @pytest.mark.asyncio
    async def test_list_tasks_invalid_priority(self, http_client):
        """GET /api/v1/tasks returns 400 for invalid priority."""
        response = await http_client.get("/api/v1/tasks?plan_id=1&priority=bogus")
        assert response.status_code == 400
        assert "Invalid priority: bogus" in response.json()["error"]

    @pytest.mark.asyncio
    async def test_get_task_not_found(self, http_client):
        """GET /api/v1/tasks/{id} returns 404 for missing task."""
        response = await http_client.get("/api/v1/tasks/99999")
        assert response.status_code == 404
        assert response.json()["error"] == "Task not found"

    @pytest.mark.asyncio
    async def test_list_tasks_includes_dependency_ids(self, http_client):
        """GET /api/v1/tasks returns dependency_ids on each TaskSummary."""
        project_resp = await http_client.post(
            "/api/v1/projects",
            json={
                "name": "Task summary deps",
                "description": "REST list dependency_ids",
                "project_type": "development",
            },
        )
        assert project_resp.status_code == 201, project_resp.text
        plan_resp = await http_client.post(
            "/api/v1/plans",
            json={
                "project_id": project_resp.json()["id"],
                "title": "Deps plan",
                "goal": "verify summaries",
            },
        )
        assert plan_resp.status_code == 201, plan_resp.text
        plan_id = plan_resp.json()["id"]

        async def create_task(title: str, dependency_ids=None):
            body = {"plan_id": plan_id, "title": title}
            if dependency_ids:
                body["dependency_ids"] = dependency_ids
            resp = await http_client.post("/api/v1/tasks", json=body)
            assert resp.status_code == 201, resp.text
            return resp.json()

        root = await create_task("Root")
        mid = await create_task("Mid", [root["id"]])
        await create_task("Leaf", [root["id"], mid["id"]])
        await create_task("Isolated")

        list_resp = await http_client.get(f"/api/v1/tasks?plan_id={plan_id}&limit=20")
        assert list_resp.status_code == 200, list_resp.text
        by_title = {row["title"]: row for row in list_resp.json()["tasks"]}
        assert by_title["Root"]["dependency_ids"] == []
        assert by_title["Isolated"]["dependency_ids"] == []
        assert by_title["Mid"]["dependency_ids"] == [root["id"]]
        assert by_title["Leaf"]["dependency_ids"] == [root["id"], mid["id"]]

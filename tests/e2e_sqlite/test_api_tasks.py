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

"""E2E tests for Plan REST API endpoints (SQLite)."""
import pytest

from tests.plan_external_ref_cases import (
    TestPlanExternalRefAPI as TestPlanExternalRefAPI,
)


class TestPlanAPICrud:
    """Test Plan GET operations."""

    @pytest.mark.asyncio
    async def test_list_plans_invalid_project_id(self, http_client):
        """GET /api/v1/plans returns 400 for invalid project_id."""
        response = await http_client.get("/api/v1/plans?project_id=not-an-int")
        assert response.status_code == 400
        assert "Invalid value for 'project_id'" in response.json()["error"]

    @pytest.mark.asyncio
    async def test_list_plans_empty_project_id(self, http_client):
        """GET /api/v1/plans treats an empty project_id as no filter."""
        response = await http_client.get("/api/v1/plans?project_id=")
        unfiltered_response = await http_client.get("/api/v1/plans")
        assert response.status_code == unfiltered_response.status_code == 200
        assert response.json() == unfiltered_response.json()

    @pytest.mark.asyncio
    async def test_get_plan_not_found(self, http_client):
        """GET /api/v1/plans/{id} returns 404 for missing plan."""
        response = await http_client.get("/api/v1/plans/99999")
        assert response.status_code == 404
        assert response.json()["error"] == "Plan not found"

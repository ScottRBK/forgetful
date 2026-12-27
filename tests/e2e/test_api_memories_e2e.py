"""PostgreSQL E2E coverage for the memory REST API."""

import pytest

from tests.memory_list_cases import TestMemoryListContract as TestMemoryListContract
from tests.memory_search_obsolete_cases import (
    TestMemorySearchObsoleteContract as TestMemorySearchObsoleteContract,
)

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.mark.e2e
async def test_importance_filter_applies_before_pagination(http_client):
    """GET /api/v1/memories filters by importance before paginating."""
    project_response = await http_client.post("/api/v1/projects", json={
        "name": "Importance filter project",
        "description": "Project for testing importance filtering",
        "project_type": "development",
    })
    project_id = project_response.json()["id"]

    await http_client.post("/api/v1/memories", json={
        "title": "High importance memory",
        "content": "High importance content",
        "context": "Filter test",
        "keywords": ["filter"],
        "tags": ["test"],
        "importance": 9,
        "project_ids": [project_id],
    })
    await http_client.post("/api/v1/memories", json={
        "title": "Low importance memory",
        "content": "Low importance content",
        "context": "Filter test",
        "keywords": ["filter"],
        "tags": ["test"],
        "importance": 3,
        "project_ids": [project_id],
    })

    response = await http_client.get(
        f"/api/v1/memories?project_id={project_id}&importance_min=8&limit=1",
    )

    assert response.status_code == 200
    data = response.json()
    assert [memory["title"] for memory in data["memories"]] == [
        "High importance memory",
    ]
    assert data["total"] == 1


@pytest.mark.e2e
async def test_restore_returns_memory_to_lists_and_search(http_client):
    """Obsolete then restore on PostgreSQL: active and searchable again."""
    created = await http_client.post("/api/v1/memories", json={
        "title": "Restorable release checklist",
        "content": "Drain the queue before the migration.",
        "context": "Postgres restore round trip",
        "keywords": ["postgres-restore-round-trip"],
        "tags": ["test"],
        "importance": 6,
    })
    memory_id = created.json()["id"]
    path = f"/api/v1/memories/{memory_id}"
    search = {
        "query": "postgres-restore-round-trip drain queue migration",
        "query_context": "Checking restore visibility in search",
        "k": 5,
    }

    obsolete = await http_client.request(
        "DELETE", path, json={"reason": "Archived by mistake", "superseded_by": None},
    )
    assert obsolete.status_code == 200
    hidden = await http_client.post("/api/v1/memories/search", json=search)
    assert hidden.status_code == 200
    assert memory_id not in [m["id"] for m in hidden.json()["primary_memories"]]

    restored = await http_client.post(f"{path}/restore")
    assert restored.status_code == 200
    assert restored.json() == {"success": True}

    memory = (await http_client.get(path)).json()
    assert memory["is_obsolete"] is False
    assert memory["obsolete_reason"] is None
    assert memory["superseded_by"] is None
    assert memory["obsoleted_at"] is None
    listed = await http_client.get("/api/v1/memories")
    assert memory_id in [m["id"] for m in listed.json()["memories"]]
    found = await http_client.post("/api/v1/memories/search", json=search)
    assert memory_id in [m["id"] for m in found.json()["primary_memories"]]


@pytest.mark.e2e
async def test_restore_refuses_active_memory(http_client):
    """A memory that was never obsolete is refused, matching the tool."""
    created = await http_client.post("/api/v1/memories", json={
        "title": "Never archived",
        "content": "Nothing to restore here.",
        "context": "Postgres restore refusal",
        "keywords": ["postgres-restore-refusal"],
        "tags": ["test"],
        "importance": 4,
    })
    memory_id = created.json()["id"]

    response = await http_client.post(f"/api/v1/memories/{memory_id}/restore")

    assert response.status_code == 422
    assert response.json() == {"error": f"Memory {memory_id} is not obsolete"}

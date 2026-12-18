"""SQLite E2E tests: optimistic concurrency on the task plain update path.

Mirrors the memory token contract: `version` starts at 1, advances on every
successful update, a stale token is HTTP 409 `version_conflict`, a never-issued
token is HTTP 412 `precondition_failed`, ownership is checked before either
shape, and omitting the token preserves today's behaviour. The optional
`version` query parameter guards DELETE the same way.
"""

import pytest

from app.config.settings import settings

PAYLOAD = {
    "title": "Concurrency task",
    "description": "Task for the concurrency test.",
    "priority": "P2",
}


async def _create(http_client) -> int:
    project = await http_client.post("/api/v1/projects", json={
        "name": "Concurrency task project",
        "description": "Project for the concurrency test.",
        "project_type": "development",
    })
    assert project.status_code == 201, project.text
    plan = await http_client.post("/api/v1/plans", json={
        "project_id": project.json()["id"],
        "title": "Concurrency task plan",
    })
    assert plan.status_code == 201, plan.text
    response = await http_client.post(
        "/api/v1/tasks", json={**PAYLOAD, "plan_id": plan.json()["id"]},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _get(http_client, task_id: int) -> dict:
    response = await http_client.get(f"/api/v1/tasks/{task_id}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_two_writers_same_version_exactly_one_succeeds(http_client):
    task_id = await _create(http_client)
    read_version = (await _get(http_client, task_id))["version"]
    assert read_version == 1

    first = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "Writer one wins", "version": read_version},
    )
    assert first.status_code == 200, first.text
    assert first.json()["version"] == read_version + 1

    second = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "Writer two loses", "version": read_version},
    )
    assert second.status_code == 409
    assert second.json()["error_code"] == "version_conflict"

    stored = await _get(http_client, task_id)
    assert stored["title"] == "Writer one wins"
    assert stored["version"] == read_version + 1


@pytest.mark.asyncio
async def test_future_version_is_precondition_failed(http_client):
    task_id = await _create(http_client)
    read_version = (await _get(http_client, task_id))["version"]

    response = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "From the future", "version": read_version + 5},
    )

    assert response.status_code == 412
    assert response.json()["error_code"] == "precondition_failed"
    assert (await _get(http_client, task_id))["version"] == read_version


@pytest.mark.asyncio
async def test_update_without_version_token_still_applies(http_client):
    """Backward compatibility: omitting the token updates exactly as before."""
    task_id = await _create(http_client)
    before = await _get(http_client, task_id)

    response = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "Edited without a token"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Edited without a token"
    assert response.json()["version"] == before["version"] + 1


@pytest.mark.asyncio
async def test_expected_version_alias_accepted(http_client):
    task_id = await _create(http_client)
    read_version = (await _get(http_client, task_id))["version"]

    response = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "Alias writer", "expected_version": read_version},
    )

    assert response.status_code == 200, response.text
    assert response.json()["version"] == read_version + 1


@pytest.mark.asyncio
async def test_non_owner_gets_not_found_without_version_information(
    http_client, monkeypatch,
):
    task_id = await _create(http_client)
    read_version = (await _get(http_client, task_id))["version"]

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "task-concurrency-user-b")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "task-b@example.test")

        for token in (read_version, read_version + 999):
            foreign = await http_client.put(
                f"/api/v1/tasks/{task_id}",
                json={"title": "Foreign overwrite", "version": token},
            )
            assert foreign.status_code == 404
            assert foreign.json() == {"error": "Task not found"}
            assert "version" not in foreign.text.lower()

        missing = await http_client.put(
            "/api/v1/tasks/999999",
            json={"title": "Foreign overwrite", "version": read_version},
        )
        assert missing.status_code == 404
        assert missing.json() == {"error": "Task not found"}

    stored = await _get(http_client, task_id)
    assert stored["title"] == PAYLOAD["title"]
    assert stored["version"] == read_version


@pytest.mark.asyncio
async def test_stale_delete_is_refused_and_current_delete_succeeds(http_client):
    task_id = await _create(http_client)
    current = (await _get(http_client, task_id))["version"]

    updated = await http_client.put(
        f"/api/v1/tasks/{task_id}",
        json={"title": "Advanced", "version": current},
    )
    assert updated.status_code == 200, updated.text

    stale = await http_client.delete(
        f"/api/v1/tasks/{task_id}", params={"version": current},
    )
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "version_conflict"
    assert (await _get(http_client, task_id))["title"] == "Advanced"

    future = await http_client.delete(
        f"/api/v1/tasks/{task_id}", params={"version": current + 9},
    )
    assert future.status_code == 412
    assert future.json()["error_code"] == "precondition_failed"

    deleted = await http_client.delete(
        f"/api/v1/tasks/{task_id}", params={"version": current + 1},
    )
    assert deleted.status_code == 200, deleted.text
    gone = await http_client.get(f"/api/v1/tasks/{task_id}")
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_delete_without_token_still_applies(http_client):
    task_id = await _create(http_client)

    response = await http_client.delete(f"/api/v1/tasks/{task_id}")

    assert response.status_code == 200, response.text
    gone = await http_client.get(f"/api/v1/tasks/{task_id}")
    assert gone.status_code == 404

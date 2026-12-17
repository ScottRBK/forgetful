"""SQLite E2E tests: optimistic concurrency on the file update path.

Mirrors the memory token contract: `version` starts at 1, advances on every
successful update, a stale token is HTTP 409 `version_conflict`, a never-issued
token is HTTP 412 `precondition_failed`, ownership is checked before either
shape, and omitting the token preserves today's behaviour. The optional
`version` query parameter guards DELETE the same way.
"""

import pytest

from app.config.settings import settings

PAYLOAD = {
    "filename": "concurrency.txt",
    "description": "File for the concurrency test.",
    "data": "SGVsbG8sIFdvcmxkIQ==",
    "mime_type": "text/plain",
    "tags": ["concurrency-test"],
}


async def _create(http_client) -> int:
    response = await http_client.post("/api/v1/files", json=PAYLOAD)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _get(http_client, file_id: int) -> dict:
    response = await http_client.get(f"/api/v1/files/{file_id}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_two_writers_same_version_exactly_one_succeeds(http_client):
    file_id = await _create(http_client)
    read_version = (await _get(http_client, file_id))["version"]
    assert read_version == 1

    first = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "winner.txt", "version": read_version},
    )
    assert first.status_code == 200, first.text
    assert first.json()["version"] == read_version + 1

    second = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "loser.txt", "version": read_version},
    )
    assert second.status_code == 409
    assert second.json()["error_code"] == "version_conflict"

    stored = await _get(http_client, file_id)
    assert stored["filename"] == "winner.txt"
    assert stored["version"] == read_version + 1


@pytest.mark.asyncio
async def test_future_version_is_precondition_failed(http_client):
    file_id = await _create(http_client)
    read_version = (await _get(http_client, file_id))["version"]

    response = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "future.txt", "version": read_version + 5},
    )

    assert response.status_code == 412
    assert response.json()["error_code"] == "precondition_failed"
    assert (await _get(http_client, file_id))["version"] == read_version


@pytest.mark.asyncio
async def test_update_without_version_token_still_applies(http_client):
    """Backward compatibility: omitting the token updates exactly as before."""
    file_id = await _create(http_client)
    before = await _get(http_client, file_id)

    response = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "edited.txt"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["filename"] == "edited.txt"
    assert response.json()["version"] == before["version"] + 1


@pytest.mark.asyncio
async def test_expected_version_alias_accepted(http_client):
    file_id = await _create(http_client)
    read_version = (await _get(http_client, file_id))["version"]

    response = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "alias.txt", "expected_version": read_version},
    )

    assert response.status_code == 200, response.text
    assert response.json()["version"] == read_version + 1


@pytest.mark.asyncio
async def test_non_owner_gets_not_found_without_version_information(
    http_client, monkeypatch,
):
    file_id = await _create(http_client)
    read_version = (await _get(http_client, file_id))["version"]

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "file-concurrency-user-b")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "file-b@example.test")

        for token in (read_version, read_version + 999):
            foreign = await http_client.put(
                f"/api/v1/files/{file_id}",
                json={"filename": "foreign.txt", "version": token},
            )
            assert foreign.status_code == 404
            assert foreign.json() == {"error": "File not found"}
            assert "version" not in foreign.text.lower()

        missing = await http_client.put(
            "/api/v1/files/999999",
            json={"filename": "foreign.txt", "version": read_version},
        )
        assert missing.status_code == 404
        assert missing.json() == {"error": "File not found"}

    stored = await _get(http_client, file_id)
    assert stored["filename"] == PAYLOAD["filename"]
    assert stored["version"] == read_version


@pytest.mark.asyncio
async def test_stale_delete_is_refused_and_current_delete_succeeds(http_client):
    file_id = await _create(http_client)
    current = (await _get(http_client, file_id))["version"]

    updated = await http_client.put(
        f"/api/v1/files/{file_id}",
        json={"filename": "advanced.txt", "version": current},
    )
    assert updated.status_code == 200, updated.text

    stale = await http_client.delete(
        f"/api/v1/files/{file_id}", params={"version": current},
    )
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "version_conflict"
    assert (await _get(http_client, file_id))["filename"] == "advanced.txt"

    future = await http_client.delete(
        f"/api/v1/files/{file_id}", params={"version": current + 9},
    )
    assert future.status_code == 412
    assert future.json()["error_code"] == "precondition_failed"

    deleted = await http_client.delete(
        f"/api/v1/files/{file_id}", params={"version": current + 1},
    )
    assert deleted.status_code == 200, deleted.text
    gone = await http_client.get(f"/api/v1/files/{file_id}")
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_delete_without_token_still_applies(http_client):
    file_id = await _create(http_client)

    response = await http_client.delete(f"/api/v1/files/{file_id}")

    assert response.status_code == 200, response.text
    gone = await http_client.get(f"/api/v1/files/{file_id}")
    assert gone.status_code == 404

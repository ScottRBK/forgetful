"""SQLite E2E tests: optimistic concurrency on the memory update path.

A caller reads a memory (which now carries a ``version`` token), edits it, and
sends the edit back with the token it read. The first writer wins; a second
writer holding the same token is rejected instead of silently overwriting.

Two failure shapes are distinguished, matching the codebase error taxonomy:

- stale token (``version`` below the current revision: the record moved on
  since the token was issued) -> HTTP 409, ``error_code="version_conflict"``
  (the existing ``ConflictError`` mapping used by task/plan version checks);
- supplied token that does not match the current revision and was never
  issued for it (``version`` above the current revision) -> HTTP 412,
  ``error_code="precondition_failed"`` (HTTP Precondition Failed).

Ownership is checked before either shape: a caller who does not own the record
gets exactly today's 404 response and learns nothing about its revision state.
The MCP ``update_memory`` tool funnels into the same service path and must
reject the same way.
"""
import re

import pytest

from app.config.settings import settings

PAYLOAD = {
    "title": "Concurrency token memory",
    "content": "Original content for the concurrency test.",
    "context": "Testing optimistic concurrency on memory update",
    "keywords": ["concurrency", "optimistic-locking"],
    "tags": ["concurrency-test"],
    "importance": 7,
}


async def _create(http_client) -> int:
    response = await http_client.post("/api/v1/memories", json=PAYLOAD)
    assert response.status_code == 201
    return response.json()["id"]


async def _get(http_client, memory_id: int) -> dict:
    response = await http_client.get(f"/api/v1/memories/{memory_id}")
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_two_writers_same_version_exactly_one_succeeds_rest(http_client):
    """Two writers read v, both submit v: exactly one succeeds, stored content is the winner's."""
    memory_id = await _create(http_client)
    read_version = (await _get(http_client, memory_id))["version"]

    first = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Writer one wins", "version": read_version},
    )
    assert first.status_code == 200
    assert first.json()["title"] == "Writer one wins"
    assert first.json()["version"] == read_version + 1

    second = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Writer two loses", "version": read_version},
    )
    assert second.status_code == 409
    assert second.json()["error_code"] == "version_conflict"

    stored = await _get(http_client, memory_id)
    assert stored["title"] == "Writer one wins"
    assert stored["version"] == read_version + 1


@pytest.mark.asyncio
async def test_future_version_is_precondition_failed_distinct_from_conflict(http_client):
    """A token above the current revision (never issued) is 412, distinguishable from 409."""
    memory_id = await _create(http_client)
    read_version = (await _get(http_client, memory_id))["version"]

    stale = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Stale writer", "version": read_version},
    )
    assert stale.status_code == 200  # advances the revision by one

    conflict = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Writer two loses", "version": read_version},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "version_conflict"

    future = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Never issued token", "version": read_version + 999},
    )
    assert future.status_code == 412
    assert future.json()["error_code"] == "precondition_failed"

    assert future.status_code != conflict.status_code
    assert future.json()["error_code"] != conflict.json()["error_code"]
    assert future.json()["error"] != conflict.json()["error"]

    stored = await _get(http_client, memory_id)
    assert stored["title"] == "Stale writer"
    assert stored["version"] == read_version + 1


@pytest.mark.asyncio
async def test_expected_version_alias_accepted_on_rest(http_client):
    """The ``expected_version`` spelling of the token is accepted like ``version``."""
    memory_id = await _create(http_client)
    read_version = (await _get(http_client, memory_id))["version"]

    response = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Alias writer", "expected_version": read_version},
    )
    assert response.status_code == 200
    assert response.json()["version"] == read_version + 1

    replay = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Alias replay", "expected_version": read_version},
    )
    assert replay.status_code == 409


@pytest.mark.asyncio
async def test_non_owner_gets_not_found_without_version_information_rest(
    http_client, monkeypatch,
):
    """Ownership precedes the version check: a foreign caller gets today's 404, verbatim."""
    memory_id = await _create(http_client)
    read_version = (await _get(http_client, memory_id))["version"]

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "concurrency-user-b")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "concurrency-b@example.test")

        for token in (read_version, read_version + 999):
            foreign = await http_client.put(
                f"/api/v1/memories/{memory_id}",
                json={"title": "Foreign overwrite", "version": token},
            )
            assert foreign.status_code == 404
            assert foreign.json() == {"error": "Memory not found"}
            assert "version" not in foreign.text.lower()
            assert "error_code" not in foreign.json()

        missing = await http_client.put(
            "/api/v1/memories/999999",
            json={"title": "Foreign overwrite", "version": read_version},
        )
        assert missing.status_code == 404
        assert missing.json() == {"error": "Memory not found"}

    stored = await _get(http_client, memory_id)
    assert stored["title"] == PAYLOAD["title"]
    assert stored["version"] == read_version


@pytest.mark.asyncio
async def test_version_changes_on_update_obsolete_and_restore(http_client):
    """Every successful mutation path (update, obsolete, restore) advances the token."""
    memory_id = await _create(http_client)
    version = (await _get(http_client, memory_id))["version"]

    first = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"importance": 8, "version": version},
    )
    assert first.status_code == 200
    assert first.json()["version"] == version + 1
    version += 1

    second = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"importance": 9, "version": version},
    )
    assert second.status_code == 200
    assert second.json()["version"] == version + 1
    version += 1

    obsoleted = await http_client.request(
        "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": "Superseded"},
    )
    assert obsoleted.status_code == 200
    after_obsolete = await _get(http_client, memory_id)
    assert after_obsolete["is_obsolete"] is True
    assert after_obsolete["version"] == version + 1
    version += 1

    stale_after_obsolete = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"importance": 3, "version": version - 1},
    )
    assert stale_after_obsolete.status_code == 409

    restored = await http_client.post(f"/api/v1/memories/{memory_id}/restore")
    assert restored.status_code == 200
    after_restore = await _get(http_client, memory_id)
    assert after_restore["is_obsolete"] is False
    assert after_restore["version"] == version + 1
    version += 1

    final = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"importance": 4, "version": version},
    )
    assert final.status_code == 200
    assert final.json()["version"] == version + 1


async def _mcp_call(mcp_client, tool_name: str, arguments: dict):
    return await mcp_client.call_tool(
        "execute_forgetful_tool",
        {"tool_name": tool_name, "arguments": arguments},
    )


@pytest.mark.asyncio
async def test_mcp_update_memory_rejects_stale_and_future_versions(mcp_client):
    """The MCP tool surface enforces the same token check as REST, with distinct shapes."""
    created = await _mcp_call(mcp_client, "create_memory", PAYLOAD)
    memory_id = created.data["id"]

    read = await _mcp_call(mcp_client, "get_memory", {"memory_id": memory_id})
    read_version = read.data["version"]

    winner = await _mcp_call(mcp_client, "update_memory", {
        "memory_id": memory_id, "title": "MCP writer one", "version": read_version,
    })
    assert winner.data["title"] == "MCP writer one"
    assert winner.data["version"] == read_version + 1

    with pytest.raises(Exception, match="MEMORY_VERSION_CONFLICT"):
        await _mcp_call(mcp_client, "update_memory", {
            "memory_id": memory_id, "title": "MCP writer two", "version": read_version,
        })

    with pytest.raises(Exception, match="MEMORY_PRECONDITION_FAILED"):
        await _mcp_call(mcp_client, "update_memory", {
            "memory_id": memory_id, "title": "MCP future token",
            "version": read_version + 999,
        })

    stored = await _mcp_call(mcp_client, "get_memory", {"memory_id": memory_id})
    assert stored.data["title"] == "MCP writer one"
    assert stored.data["version"] == read_version + 1


@pytest.mark.asyncio
async def test_mcp_non_owner_learns_nothing_about_revision(mcp_client, monkeypatch):
    """A foreign MCP caller gets the same not-found shape as for a missing id, token or not."""
    created = await _mcp_call(mcp_client, "create_memory", PAYLOAD)
    memory_id = created.data["id"]
    read = await _mcp_call(mcp_client, "get_memory", {"memory_id": memory_id})
    read_version = read.data["version"]

    def _normalized(message: str) -> str:
        return re.sub(r"\d+", "<id>", message)

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "concurrency-user-b")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "concurrency-b@example.test")

        with pytest.raises(Exception) as foreign:
            await _mcp_call(mcp_client, "update_memory", {
                "memory_id": memory_id, "title": "Foreign overwrite",
                "version": read_version + 999,
            })
        with pytest.raises(Exception) as missing:
            await _mcp_call(mcp_client, "update_memory", {
                "memory_id": 999999, "title": "Foreign overwrite",
                "version": read_version + 999,
            })

    assert "MEMORY_VERSION_CONFLICT" not in str(foreign.value)
    assert "MEMORY_PRECONDITION_FAILED" not in str(foreign.value)
    assert "version" not in str(foreign.value).lower()
    assert _normalized(str(foreign.value)) == _normalized(str(missing.value))

    stored = await _mcp_call(mcp_client, "get_memory", {"memory_id": memory_id})
    assert stored.data["title"] == PAYLOAD["title"]
    assert stored.data["version"] == read_version


@pytest.mark.asyncio
async def test_update_without_version_token_still_applies(http_client):
    """Backward compatibility: a caller that sends no token edits as before.

    The token is opt-in. Making it mandatory would break every existing REST and
    MCP client that was built before the field existed, so absence must apply the
    write (and still advance the stored version for the next reader).
    """
    memory_id = await _create(http_client)
    before = await _get(http_client, memory_id)

    response = await http_client.put(
        f"/api/v1/memories/{memory_id}",
        json={"title": "Edited without a token"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Edited without a token"
    assert response.json()["version"] == before["version"] + 1
    stored = await _get(http_client, memory_id)
    assert stored["title"] == "Edited without a token"
    assert stored["version"] == before["version"] + 1

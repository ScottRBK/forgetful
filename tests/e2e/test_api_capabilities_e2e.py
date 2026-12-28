"""End-to-end tests for the write capability published by GET /.well-known.

``rest_writes`` mirrors ``REST_WRITES_ENABLED`` on every request. While it is false, a
REST write that ignores the advertisement is refused with 403 by the write gate before
its handler runs; these tests pin both the advertised value and that refusal over the
PostgreSQL stack. The gate covers REST only: MCP on the same listener is exempt, so
this flag is not a security boundary and does not make an instance read-only by itself.
"""
import pytest

from app.config.settings import settings

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

MEMORY = {
    "title": "Capability check",
    "content": "Content of a REST write attempted while rest_writes is advertised as off.",
    "context": "A REST write attempted while writes are advertised as off",
    "keywords": ["capability"],
    "tags": ["test"],
    "importance": 7,
}


async def advertised_rest_writes(http_client) -> bool:
    response = await http_client.get("/.well-known")
    assert response.status_code == 200, response.text[:300]
    return response.json()["capabilities"]["rest_writes"]


@pytest.mark.e2e
async def test_rest_writes_are_off_and_refused(http_client, monkeypatch):
    # Arrange: an instance that never opted in.
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

    # Act
    advertised = await advertised_rest_writes(http_client)
    refused = await http_client.post("/api/v1/memories", json=MEMORY)

    # Assert: the document says no, and the request meets the gate that enforces it.
    assert advertised is False
    assert refused.status_code == 403, refused.text[:300]
    assert refused.json() == {"error": "Writes are disabled on this instance"}


async def test_rest_writes_capability_follows_the_setting(http_client, monkeypatch):
    # Arrange
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)

    # Act
    advertised = await advertised_rest_writes(http_client)

    # Assert
    assert advertised is True

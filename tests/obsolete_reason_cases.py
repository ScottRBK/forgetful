"""Obsolete-reason validation, exercised unchanged against SQLite and PostgreSQL.

A null or non-string ``reason`` when marking a memory obsolete must produce
one validation message naming the field, on both the REST and agent paths,
and must never reach storage. Validation runs before the not-found lookup
so the caller hears about the bad field first on either surface.
"""

import pytest


async def _create_plain_memory(http_client, title: str) -> int:
    response = await http_client.post("/api/v1/memories", json={
        "title": title,
        "content": f"Content of {title}",
        "context": "Obsolete reason validation test",
        "keywords": ["obsolete-reason"],
        "tags": ["obsolete-reason-test"],
        "importance": 5,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _mcp_call(mcp_client, tool_name, arguments):
    return await mcp_client.call_tool(
        "execute_forgetful_tool", {"tool_name": tool_name, "arguments": arguments},
    )


class TestMarkObsoleteReasonContract:
    """A null or non-string obsolete reason is one validation message naming
    the field, on both the REST and agent paths, and never reaches storage.
    Validation runs before the not-found lookup so the caller hears about
    the bad field first on either surface.
    """

    async def test_rest_null_or_non_string_reason_is_400_naming_reason(self, http_client):
        for bad_reason in (None, 123):
            memory_id = await _create_plain_memory(http_client, f"REST reason {bad_reason!r}")

            response = await http_client.request(
                "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": bad_reason},
            )

            assert response.status_code == 400, response.text
            # Identical core message on REST and the agent interface.
            assert response.json() == {"error": "reason: must be a string"}
            stored = await http_client.get(f"/api/v1/memories/{memory_id}")
            assert stored.json()["is_obsolete"] is False

    async def test_rest_nonexistent_memory_with_valid_reason_is_404(self, http_client):
        response = await http_client.request(
            "DELETE", "/api/v1/memories/999999", json={"reason": "a reason"},
        )

        assert response.status_code == 404, response.text
        assert response.json() == {"error": "Memory not found"}

    async def test_rest_nonexistent_with_invalid_reason_validates_first(self, http_client):
        response = await http_client.request(
            "DELETE", "/api/v1/memories/999999", json={"reason": None},
        )

        assert response.status_code == 400, response.text
        assert "reason" in response.json()["error"]

    async def test_rest_valid_string_reason_still_obsoletes(self, http_client):
        memory_id = await _create_plain_memory(http_client, "REST valid reason")

        response = await http_client.request(
            "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": "superseded"},
        )

        assert response.status_code == 200, response.text
        stored = await http_client.get(f"/api/v1/memories/{memory_id}")
        assert stored.json()["is_obsolete"] is True
        assert stored.json()["obsolete_reason"] == "superseded"

    async def test_mcp_null_or_non_string_reason_names_reason_and_keeps_record(
        self, http_client, mcp_client,
    ):
        for bad_reason in (None, 123):
            memory_id = await _create_plain_memory(http_client, f"MCP reason {bad_reason!r}")

            with pytest.raises(Exception) as exc_info:
                await _mcp_call(mcp_client, "mark_memory_obsolete", {
                    "memory_id": memory_id, "reason": bad_reason,
                })

            assert "reason" in str(exc_info.value)
            stored = await http_client.get(f"/api/v1/memories/{memory_id}")
            assert stored.json()["is_obsolete"] is False

    async def test_mcp_nonexistent_with_invalid_reason_validates_before_not_found(
        self, mcp_client,
    ):
        with pytest.raises(Exception) as exc_info:
            await _mcp_call(mcp_client, "mark_memory_obsolete", {
                "memory_id": 999999, "reason": None,
            })

        assert "reason" in str(exc_info.value)
        assert "not found" not in str(exc_info.value).lower()

    async def test_mcp_valid_string_reason_still_obsoletes(self, http_client, mcp_client):
        memory_id = await _create_plain_memory(http_client, "MCP valid reason")

        result = await _mcp_call(mcp_client, "mark_memory_obsolete", {
            "memory_id": memory_id, "reason": "outdated approach",
        })

        assert result.data["success"] is True
        stored = await http_client.get(f"/api/v1/memories/{memory_id}")
        assert stored.json()["is_obsolete"] is True
        assert stored.json()["obsolete_reason"] == "outdated approach"

    async def test_mcp_nonexistent_with_valid_reason_reports_not_found(self, mcp_client):
        with pytest.raises(Exception) as exc_info:
            await _mcp_call(mcp_client, "mark_memory_obsolete", {
                "memory_id": 999999, "reason": "a reason",
            })

        assert "not found" in str(exc_info.value).lower()

"""Memory ``skill_ids`` on the update path, exercised unchanged against SQLite and PostgreSQL.

Regression coverage for the update-path 500: the SQLite and PostgreSQL
``update_memory`` implementations passed ``skill_ids`` into the column
``.values()`` call (``skill_ids`` is a relationship property on the table,
not a column) and never applied the association change, so every save
carrying the field failed and all other edits in the request were lost.
These tests pin add, replace and clear semantics, the invalid-id 400, and
that omitting the field leaves associations untouched.
"""

import pytest


async def _create_skill(http_client, name: str) -> int:
    response = await http_client.post("/api/v1/skills", json={
        "name": name,
        "description": f"Skill for {name}",
        "content": f"# {name}\n\nSteps for {name}.",
        "tags": ["skill-ids-update"],
        "importance": 7,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_memory(http_client, skill_ids: list[int] | None = None) -> int:
    payload = {
        "title": "Skill ids memory",
        "content": "Original content for the skill ids update test.",
        "context": "Testing skill_ids on the memory update path",
        "keywords": ["skill-ids", "update"],
        "tags": ["skill-ids-test"],
        "importance": 7,
    }
    if skill_ids is not None:
        payload["skill_ids"] = skill_ids
    response = await http_client.post("/api/v1/memories", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _get_memory(http_client, memory_id: int) -> dict:
    response = await http_client.get(f"/api/v1/memories/{memory_id}")
    assert response.status_code == 200, response.text
    return response.json()


class TestMemorySkillIdsUpdateContract:
    """Update-path skill_ids: add, replace, clear, invalid id, and omission."""

    async def test_update_adds_skill_ids(self, http_client):
        skill_id = await _create_skill(http_client, "skill-ids-added")
        memory_id = await _create_memory(http_client)
        assert (await _get_memory(http_client, memory_id))["skill_ids"] == []

        response = await http_client.put(
            f"/api/v1/memories/{memory_id}",
            json={"title": "Skill ids memory edited", "skill_ids": [skill_id]},
        )

        assert response.status_code == 200, response.text
        stored = await _get_memory(http_client, memory_id)
        assert stored["skill_ids"] == [skill_id]
        # The other field in the same request is saved too, not discarded.
        assert stored["title"] == "Skill ids memory edited"

    async def test_update_replaces_skill_ids(self, http_client):
        first_skill = await _create_skill(http_client, "skill-ids-replaced-from")
        second_skill = await _create_skill(http_client, "skill-ids-replaced-to")
        memory_id = await _create_memory(http_client, skill_ids=[first_skill])
        assert (await _get_memory(http_client, memory_id))["skill_ids"] == [first_skill]

        response = await http_client.put(
            f"/api/v1/memories/{memory_id}",
            json={"skill_ids": [second_skill]},
        )

        assert response.status_code == 200, response.text
        assert (await _get_memory(http_client, memory_id))["skill_ids"] == [second_skill]

    async def test_update_clears_skill_ids(self, http_client):
        skill_id = await _create_skill(http_client, "skill-ids-cleared")
        memory_id = await _create_memory(http_client, skill_ids=[skill_id])
        assert (await _get_memory(http_client, memory_id))["skill_ids"] == [skill_id]

        response = await http_client.put(
            f"/api/v1/memories/{memory_id}",
            json={"skill_ids": []},
        )

        assert response.status_code == 200, response.text
        assert (await _get_memory(http_client, memory_id))["skill_ids"] == []

    async def test_update_invalid_skill_id_is_400_naming_the_field(self, http_client):
        skill_id = await _create_skill(http_client, "skill-ids-untouched")
        memory_id = await _create_memory(http_client, skill_ids=[skill_id])

        response = await http_client.put(
            f"/api/v1/memories/{memory_id}",
            json={"title": "Must not be saved", "skill_ids": [999999]},
        )

        assert response.status_code == 400, response.text
        assert "skill_ids" in response.json()["error"]
        # The rejected save is atomic: neither the title nor the
        # associations changed.
        stored = await _get_memory(http_client, memory_id)
        assert stored["title"] == "Skill ids memory"
        assert stored["skill_ids"] == [skill_id]

    async def test_create_invalid_skill_id_is_400_naming_the_field(self, http_client):
        response = await http_client.post("/api/v1/memories", json={
            "title": "Bad skill memory",
            "content": "Original content for the skill ids update test.",
            "context": "Testing skill_ids on the memory create path",
            "keywords": ["skill-ids"],
            "tags": [],
            "importance": 5,
            "skill_ids": [999999],
        })

        assert response.status_code == 400, response.text
        assert "skill_ids" in response.json()["error"]

    async def test_update_without_skill_ids_leaves_associations_untouched(self, http_client):
        skill_id = await _create_skill(http_client, "skill-ids-preserved")
        memory_id = await _create_memory(http_client, skill_ids=[skill_id])
        before = await _get_memory(http_client, memory_id)

        response = await http_client.put(
            f"/api/v1/memories/{memory_id}",
            json={"title": "Edited without the skill field", "importance": 3},
        )

        assert response.status_code == 200, response.text
        stored = await _get_memory(http_client, memory_id)
        assert stored["title"] == "Edited without the skill field"
        assert stored["importance"] == 3
        assert stored["skill_ids"] == [skill_id]
        assert stored["content"] == before["content"]
        assert stored["keywords"] == before["keywords"]


MISSING_SKILL_ID = 999999


async def _mcp_call(mcp_client, tool_name, arguments):
    return await mcp_client.call_tool(
        "execute_forgetful_tool", {"tool_name": tool_name, "arguments": arguments},
    )


async def _mcp_create_skill(mcp_client, name: str) -> int:
    result = await _mcp_call(mcp_client, "create_skill", {
        "name": name,
        "description": f"Skill for {name}",
        "content": f"# {name}\n\nSteps for {name}.",
        "tags": ["skill-ids-update"],
        "importance": 7,
    })
    return result.data["id"]


async def _mcp_create_memory(mcp_client, title: str, skill_ids=None):
    arguments = {
        "title": title,
        "content": f"Memory body for {title}",
        "context": "Testing MCP skill_ids parity with REST",
        "keywords": ["skill-ids"],
        "tags": ["test"],
        "importance": 6,
    }
    if skill_ids is not None:
        arguments["skill_ids"] = skill_ids
    return await _mcp_call(mcp_client, "create_memory", arguments)


async def _mcp_get_skill_ids(mcp_client, memory_id: int) -> list[int]:
    result = await _mcp_call(mcp_client, "get_memory", {"memory_id": memory_id})
    return result.data["skill_ids"]


class TestMemorySkillIdsMcpContract:
    """The MCP memory tools expose the same skill_ids update semantics as REST."""

    async def test_mcp_create_memory_with_skill_ids(self, mcp_client):
        skill_id = await _mcp_create_skill(mcp_client, "mcp-skill-create-link")

        created = await _mcp_create_memory(mcp_client, "MCP create with skill", [skill_id])

        assert created.data["skill_ids"] == [skill_id]
        assert await _mcp_get_skill_ids(mcp_client, created.data["id"]) == [skill_id]

    async def test_mcp_update_memory_skill_ids_replaces_and_clears(self, mcp_client):
        first_id = await _mcp_create_skill(mcp_client, "mcp-skill-replace-from")
        second_id = await _mcp_create_skill(mcp_client, "mcp-skill-replace-to")
        created = await _mcp_create_memory(mcp_client, "MCP replace skill link", [first_id])

        updated = await _mcp_call(
            mcp_client, "update_memory",
            {"memory_id": created.data["id"], "skill_ids": [second_id]},
        )
        assert updated.data["skill_ids"] == [second_id]
        assert await _mcp_get_skill_ids(mcp_client, created.data["id"]) == [second_id]

        cleared = await _mcp_call(
            mcp_client, "update_memory",
            {"memory_id": created.data["id"], "skill_ids": []},
        )
        assert cleared.data["skill_ids"] == []
        assert await _mcp_get_skill_ids(mcp_client, created.data["id"]) == []

    async def test_mcp_update_memory_without_skill_ids_preserves_links(self, mcp_client):
        skill_id = await _mcp_create_skill(mcp_client, "mcp-skill-preserve")
        created = await _mcp_create_memory(mcp_client, "MCP preserve skill link", [skill_id])

        await _mcp_call(
            mcp_client, "update_memory",
            {"memory_id": created.data["id"], "title": "MCP preserve skill link renamed"},
        )

        assert await _mcp_get_skill_ids(mcp_client, created.data["id"]) == [skill_id]

    async def test_mcp_update_memory_unknown_skill_id_fails_and_keeps_links(self, mcp_client):
        skill_id = await _mcp_create_skill(mcp_client, "mcp-skill-kept-on-error")
        created = await _mcp_create_memory(mcp_client, "MCP unknown skill on update", [skill_id])

        with pytest.raises(Exception) as exc_info:
            await _mcp_call(
                mcp_client, "update_memory",
                {"memory_id": created.data["id"], "skill_ids": [MISSING_SKILL_ID]},
            )

        assert "skill_ids" in str(exc_info.value)
        assert await _mcp_get_skill_ids(mcp_client, created.data["id"]) == [skill_id]

    @pytest.mark.parametrize("tool_name", ["create_memory", "update_memory"])
    async def test_mcp_memory_tools_advertise_skill_ids(self, mcp_client, tool_name):
        result = await mcp_client.call_tool(
            "how_to_use_forgetful_tool", {"tool_name": tool_name},
        )

        assert "skill_ids" in [param["name"] for param in result.data["parameters"]]

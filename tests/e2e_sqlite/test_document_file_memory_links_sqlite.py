"""E2E tests for the document and file memory-link queries over MCP and REST.

Runs against the in-memory SQLite-backed server, so the repository SQL, the
tool adapters and the REST routes are all exercised for real.
"""
import pytest
from fastmcp.exceptions import ToolError


async def _create_document(mcp_client, title="Link document"):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_document",
        "arguments": {
            "title": title,
            "description": "Document used by memory-link tests",
            "content": "# Body\n\nEnough content to be valid.\n",
            "tags": [],
        },
    })
    assert result.data is not None
    return result.data


async def _create_file(mcp_client, filename="link.txt"):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_file",
        "arguments": {
            "filename": filename,
            "description": "File used by memory-link tests",
            "data": "aGVsbG8=",
            "mime_type": "text/plain",
            "tags": [],
        },
    })
    assert result.data is not None
    return result.data


async def _create_memory(mcp_client, title, **links):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": title,
            "content": f"Content for {title}",
            "context": "Testing memory-link queries",
            "keywords": [],
            "tags": [],
            "importance": 7,
            **links,
        },
    })
    assert result.data is not None
    return result.data


@pytest.mark.asyncio
async def test_get_document_memories_tool(mcp_client):
    document = await _create_document(mcp_client)
    linked = await _create_memory(
        mcp_client, "Linked to the document", document_ids=[document["id"]],
    )
    await _create_memory(mcp_client, "Not linked to anything")

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": document["id"]},
    })

    assert result.data == {
        "memory_ids": [linked["id"]],
        "count": 1,
        "memories": [{"id": linked["id"], "title": "Linked to the document"}],
    }


@pytest.mark.asyncio
async def test_get_file_memories_tool(mcp_client):
    stored = await _create_file(mcp_client)
    linked = await _create_memory(
        mcp_client, "Linked to the file", file_ids=[stored["id"]],
    )

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_file_memories",
        "arguments": {"file_id": stored["id"]},
    })

    assert result.data == {
        "memory_ids": [linked["id"]],
        "count": 1,
        "memories": [{"id": linked["id"], "title": "Linked to the file"}],
    }


@pytest.mark.asyncio
async def test_get_document_memories_tool_returns_empty_for_unlinked_document(mcp_client):
    document = await _create_document(mcp_client, title="Unlinked document")

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": document["id"]},
    })

    assert result.data == {"memory_ids": [], "count": 0, "memories": []}


@pytest.mark.asyncio
async def test_get_file_memories_tool_returns_empty_for_unlinked_file(mcp_client):
    stored = await _create_file(mcp_client, filename="unlinked.txt")

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_file_memories",
        "arguments": {"file_id": stored["id"]},
    })

    assert result.data == {"memory_ids": [], "count": 0, "memories": []}


@pytest.mark.asyncio
async def test_get_document_memories_tool_rejects_missing_document(mcp_client):
    missing_id = 999999
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_document_memories",
            "arguments": {"document_id": missing_id},
        })

    assert f"Document {missing_id} not found" in str(excinfo.value)


@pytest.mark.asyncio
async def test_get_file_memories_tool_rejects_missing_file(mcp_client):
    missing_id = 999999
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_file_memories",
            "arguments": {"file_id": missing_id},
        })

    assert f"File {missing_id} not found" in str(excinfo.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [True, [1]])
async def test_get_document_memories_rejects_non_integer_ids_without_sql(mcp_client, value):
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_document_memories",
            "arguments": {"document_id": value},
        })

    message = str(excinfo.value)
    assert "document_id" in message.lower()
    assert "select" not in message.lower()
    assert "sql" not in message.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [True, [1]])
async def test_get_file_memories_rejects_non_integer_ids_without_sql(mcp_client, value):
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_file_memories",
            "arguments": {"file_id": value},
        })

    message = str(excinfo.value)
    assert "file_id" in message.lower()
    assert "select" not in message.lower()
    assert "sql" not in message.lower()


@pytest.mark.asyncio
async def test_document_memories_are_scoped_to_single_document(mcp_client):
    first = await _create_document(mcp_client, title="First doc")
    second = await _create_document(mcp_client, title="Second doc")

    first_mem = await _create_memory(mcp_client, "Doc1 first")
    second_mem = await _create_memory(
        mcp_client, "Doc2 only", document_ids=[second["id"]],
    )
    third_mem = await _create_memory(mcp_client, "Doc1 second")

    # Link the first document's memories in non-ascending id order so the
    # documented ORDER BY memory_id is exercised instead of insertion order.
    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {"memory_id": third_mem["id"], "document_ids": [first["id"]]},
    })
    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {"memory_id": first_mem["id"], "document_ids": [first["id"]]},
    })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": first["id"]},
    })

    assert result.data["count"] == 2
    assert result.data["memory_ids"] == sorted([first_mem["id"], third_mem["id"]])
    assert result.data["memories"] == [
        {"id": first_mem["id"], "title": "Doc1 first"},
        {"id": third_mem["id"], "title": "Doc1 second"},
    ]
    assert second_mem["id"] not in result.data["memory_ids"]

    other = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": second["id"]},
    })
    assert other.data["memory_ids"] == [second_mem["id"]]
    assert other.data["count"] == 1


@pytest.mark.asyncio
async def test_file_memories_are_scoped_to_single_file(mcp_client):
    first = await _create_file(mcp_client, filename="first.txt")
    second = await _create_file(mcp_client, filename="second.txt")

    first_mem = await _create_memory(mcp_client, "File1 first")
    second_mem = await _create_memory(
        mcp_client, "File2 only", file_ids=[second["id"]],
    )
    third_mem = await _create_memory(mcp_client, "File1 second")

    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {"memory_id": third_mem["id"], "file_ids": [first["id"]]},
    })
    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {"memory_id": first_mem["id"], "file_ids": [first["id"]]},
    })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_file_memories",
        "arguments": {"file_id": first["id"]},
    })

    assert result.data["count"] == 2
    assert result.data["memory_ids"] == sorted([first_mem["id"], third_mem["id"]])
    assert result.data["memories"] == [
        {"id": first_mem["id"], "title": "File1 first"},
        {"id": third_mem["id"], "title": "File1 second"},
    ]
    assert second_mem["id"] not in result.data["memory_ids"]

    other = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_file_memories",
        "arguments": {"file_id": second["id"]},
    })
    assert other.data["memory_ids"] == [second_mem["id"]]
    assert other.data["count"] == 1


@pytest.mark.asyncio
async def test_document_memories_rest_route(http_client):
    document = await http_client.post("/api/v1/documents", json={
        "title": "REST document",
        "description": "Document used by REST memory-link tests",
        "content": "# Body\n\nEnough content to be valid.\n",
        "tags": [],
    })
    assert document.status_code == 201
    document_id = document.json()["id"]

    memory = await http_client.post("/api/v1/memories", json={
        "title": "Linked over REST",
        "content": "Linked over REST",
        "context": "Testing the REST route",
        "keywords": [],
        "tags": [],
        "document_ids": [document_id],
    })
    assert memory.status_code in (200, 201)
    memory_id = memory.json()["id"]

    response = await http_client.get(f"/api/v1/documents/{document_id}/memories")

    assert response.status_code == 200
    assert response.json() == {
        "memory_ids": [memory_id],
        "count": 1,
        "memories": [{"id": memory_id, "title": "Linked over REST"}],
    }


@pytest.mark.asyncio
async def test_file_memories_rest_route(http_client):
    stored = await http_client.post("/api/v1/files", json={
        "filename": "rest.txt",
        "description": "File used by REST memory-link tests",
        "data": "aGVsbG8=",
        "mime_type": "text/plain",
        "tags": [],
    })
    assert stored.status_code == 201
    file_id = stored.json()["id"]

    memory = await http_client.post("/api/v1/memories", json={
        "title": "Linked file over REST",
        "content": "Linked file over REST",
        "context": "Testing the REST route",
        "keywords": [],
        "tags": [],
        "file_ids": [file_id],
    })
    assert memory.status_code in (200, 201)
    memory_id = memory.json()["id"]

    response = await http_client.get(f"/api/v1/files/{file_id}/memories")

    assert response.status_code == 200
    assert response.json() == {
        "memory_ids": [memory_id],
        "count": 1,
        "memories": [{"id": memory_id, "title": "Linked file over REST"}],
    }


@pytest.mark.asyncio
async def test_document_memories_rest_route_returns_404_for_unknown_document(http_client):
    response = await http_client.get("/api/v1/documents/999999/memories")

    assert response.status_code == 404
    assert response.json() == {"error": "Document not found"}


@pytest.mark.asyncio
async def test_file_memories_rest_route_returns_404_for_unknown_file(http_client):
    response = await http_client.get("/api/v1/files/999999/memories")

    assert response.status_code == 404
    assert response.json() == {"error": "File not found"}

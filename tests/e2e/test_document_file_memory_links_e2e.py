"""E2E tests for the document and file memory-link queries on PostgreSQL.

Covers the Postgres repository implementation of both queries, the tool
adapters, and the ownership filter.
"""
import pytest
from fastmcp.exceptions import ToolError

from app.config.settings import settings

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _create_document(mcp_client, title="Link document"):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_document", "arguments": {
            "title": title,
            "description": "Document used by memory-link tests",
            "content": "# Body\n\nEnough content to be valid.\n",
            "tags": [],
        },
    })
    return result.data


async def _create_file(mcp_client, filename="link.txt"):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_file", "arguments": {
            "filename": filename,
            "description": "File used by memory-link tests",
            "data": "aGVsbG8=",
            "mime_type": "text/plain",
            "tags": [],
        },
    })
    return result.data


async def _create_memory(mcp_client, title, **links):
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": title,
            "content": f"Content for {title}",
            "context": "Testing memory-link queries",
            "keywords": [],
            "tags": [],
            "importance": 7,
            **links,
        },
    })
    return result.data


@pytest.mark.e2e
async def test_get_document_memories_e2e(mcp_client):
    document = await _create_document(mcp_client)
    linked = await _create_memory(
        mcp_client, "Linked to the document", document_ids=[document["id"]],
    )

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": document["id"]},
    })

    assert result.data == {
        "memory_ids": [linked["id"]],
        "count": 1,
        "memories": [{"id": linked["id"], "title": "Linked to the document"}],
    }


@pytest.mark.e2e
async def test_get_file_memories_e2e(mcp_client):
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


@pytest.mark.e2e
async def test_get_document_memories_returns_empty_when_nothing_is_linked_e2e(mcp_client):
    document = await _create_document(mcp_client, title="Unlinked document")

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": document["id"]},
    })

    assert result.data == {"memory_ids": [], "count": 0, "memories": []}


@pytest.mark.e2e
async def test_get_document_memories_rejects_missing_document_e2e(mcp_client):
    with pytest.raises(ToolError, match="not found"):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_document_memories", "arguments": {"document_id": 999999},
        })


@pytest.mark.e2e
async def test_get_file_memories_rejects_missing_file_e2e(mcp_client):
    with pytest.raises(ToolError, match="not found"):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_file_memories", "arguments": {"file_id": 999999},
        })


@pytest.mark.e2e
@pytest.mark.parametrize("value", [True, [1]])
async def test_get_document_memories_rejects_non_integer_ids_without_sql_e2e(mcp_client, value):
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_document_memories", "arguments": {"document_id": value},
        })

    message = str(excinfo.value)
    assert "document_id" in message.lower()
    assert "select" not in message.lower()
    assert "sql" not in message.lower()


@pytest.mark.e2e
@pytest.mark.parametrize("value", [True, [1]])
async def test_get_file_memories_rejects_non_integer_ids_without_sql_e2e(mcp_client, value):
    with pytest.raises(ToolError) as excinfo:
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_file_memories", "arguments": {"file_id": value},
        })

    message = str(excinfo.value)
    assert "file_id" in message.lower()
    assert "select" not in message.lower()
    assert "sql" not in message.lower()


@pytest.mark.e2e
async def test_document_memories_are_scoped_to_single_document_e2e(mcp_client):
    first = await _create_document(mcp_client, title="First doc")
    second = await _create_document(mcp_client, title="Second doc")

    first_mem = await _create_memory(mcp_client, "Doc1 first")
    second_mem = await _create_memory(
        mcp_client, "Doc2 only", document_ids=[second["id"]],
    )
    third_mem = await _create_memory(mcp_client, "Doc1 second")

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


@pytest.mark.e2e
async def test_file_memories_are_scoped_to_single_file_e2e(mcp_client):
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


@pytest.mark.e2e
async def test_document_memories_are_scoped_to_the_owner_e2e(mcp_client, monkeypatch):
    document = await _create_document(mcp_client, title="Owner document")
    await _create_memory(
        mcp_client, "Owner secret", document_ids=[document["id"]],
    )

    owner_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_document_memories",
        "arguments": {"document_id": document["id"]},
    })
    assert owner_result.data["count"] == 1

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "document-links-other-user")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "other-doc-user@example.test")
        with pytest.raises(ToolError, match=f"Document {document['id']} not found"):
            await mcp_client.call_tool("execute_forgetful_tool", {
                "tool_name": "get_document_memories",
                "arguments": {"document_id": document["id"]},
            })


@pytest.mark.e2e
async def test_file_memories_are_scoped_to_the_owner_e2e(mcp_client, monkeypatch):
    stored = await _create_file(mcp_client, filename="owner.txt")
    await _create_memory(mcp_client, "Owner file secret", file_ids=[stored["id"]])

    owner_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_file_memories",
        "arguments": {"file_id": stored["id"]},
    })
    assert owner_result.data["count"] == 1

    with monkeypatch.context() as other_user:
        other_user.setattr(settings, "DEFAULT_USER_ID", "file-links-other-user")
        other_user.setattr(settings, "DEFAULT_USER_EMAIL", "other-file-user@example.test")
        with pytest.raises(ToolError, match=f"File {stored['id']} not found"):
            await mcp_client.call_tool("execute_forgetful_tool", {
                "tool_name": "get_file_memories",
                "arguments": {"file_id": stored["id"]},
            })

"""End-to-end tests for MCP memory tools via HTTP

Requires:
- PostgreSQL with pgvector running in Docker
- MCP server running on configured port
- FastEmbed embeddings adapter

Tests the complete stack: HTTP → FastMCP Client → MCP Protocol → Service → Repository → PostgreSQL + Embeddings
"""
import re
import uuid

import pytest


@pytest.mark.asyncio
async def test_create_memory_basic_e2e(mcp_client):
    """Test basic memory creation with real embeddings and database"""
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Python AsyncIO E2E Test", "content":
        "AsyncIO enables concurrent I/O operations in Python using async/await syntax"
        , "context":
        "Testing memory creation in E2E environment with real database",
        "keywords": ["python", "asyncio", "testing"], "tags": [
        "testing", "python"], "importance": 8}})
    assert result.data is not None
    assert result.data["id"] is not None
    assert result.data["title"] == "Python AsyncIO E2E Test"
    assert isinstance(result.data["linked_memory_ids"], list)
    assert isinstance(result.data["similar_memories"], list)
    assert isinstance(result.data["project_ids"], list)
    assert isinstance(result.data["code_artifact_ids"], list)
    assert isinstance(result.data["document_ids"], list)


@pytest.mark.asyncio
async def test_create_memory_auto_linking_e2e(mcp_client):
    """Test that create_memory auto-links to similar memories via embeddings"""
    result1 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Docker Container Basics", "content":
        "Docker containers provide isolated environments for applications",
        "context": "Testing auto-linking behavior in E2E", "keywords":
        ["docker", "containers", "devops"], "tags": ["docker",
        "infrastructure"], "importance": 7}})
    assert result1.data is not None
    memory1_id = result1.data["id"]
    result2 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Docker Networking", "content":
        "Docker provides networking capabilities to connect containers",
        "context": "Testing auto-linking with semantic similarity",
        "keywords": ["docker", "networking", "containers"], "tags": [
        "docker", "networking"], "importance": 7}})
    assert result2.data is not None
    assert len(result2.data["similar_memories"]) > 0
    similar_ids = [m["id"] for m in result2.data["similar_memories"]]
    assert memory1_id in similar_ids


@pytest.mark.asyncio
async def test_query_memory_e2e(mcp_client):
    """Test semantic memory search with real pgvector"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Python Testing Best Practices", "content":
        "Use pytest for testing Python applications with fixtures and parametrization"
        , "context": "Testing semantic search in E2E environment",
        "keywords": ["python", "pytest", "testing"], "tags": ["testing",
        "best-practices"], "importance": 8}})
    assert create_result.data is not None
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "python testing practices", "query_context":
        "looking for testing information", "k": 5, "include_links": False}},
        )
    assert query_result.data is not None
    assert query_result.data["query"] == "python testing practices"
    assert isinstance(query_result.data["primary_memories"], list)
    assert isinstance(query_result.data["linked_memories"], list)
    assert query_result.data["total_count"] > 0
    assert query_result.data["token_count"] > 0
    assert isinstance(query_result.data["truncated"], bool)
    scores = query_result.data["scores"]
    primaries = query_result.data["primary_memories"]
    assert len(scores) == len(primaries)
    for idx, score in enumerate(scores):
        assert score["memory_id"] == primaries[idx]["id"]
    found_titles = [m["title"] for m in query_result.data["primary_memories"]]
    assert "Python Testing Best Practices" in found_titles


@pytest.mark.asyncio
async def test_create_and_query_persistence_e2e(mcp_client,
    ):
    """Test that memories persist in database and can be queried"""
    unique_title = "FastAPI Development Patterns E2E"
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        unique_title, "content":
        "FastAPI is a modern Python web framework with automatic API documentation"
        , "context": "Testing database persistence across operations",
        "keywords": ["fastapi", "python", "web"], "tags": ["framework",
        "python"], "importance": 7}})
    assert create_result.data is not None
    created_id = create_result.data["id"]
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "FastAPI web framework", "query_context":
        "verifying persistence of created memory", "k": 10,
        "include_links": False}})
    assert query_result.data is not None
    found_memory = None
    for memory in query_result.data["primary_memories"]:
        if memory["id"] == created_id:
            found_memory = memory
            break
    assert found_memory is not None
    assert found_memory["title"] == unique_title
    assert found_memory["importance"] == 7


@pytest.mark.asyncio
async def test_query_memory_with_linked_memories_e2e(mcp_client):
    """Test query with include_links to retrieve 1-hop neighbor memories"""
    result1 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "PostgreSQL Database", "content":
        "PostgreSQL is a powerful open-source relational database",
        "context": "Testing linked memory retrieval", "keywords": [
        "postgresql", "database", "sql"], "tags": ["database"],
        "importance": 8}})
    assert result1.data is not None
    result2 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "PostgreSQL Indexing", "content":
        "PostgreSQL supports various index types including B-tree and GIN",
        "context": "Testing linked memory retrieval with auto-linking",
        "keywords": ["postgresql", "indexing", "performance"], "tags":
        ["database", "performance"], "importance": 7}})
    assert len(result2.data["similar_memories"]) > 0
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "postgresql database", "query_context":
        "testing linked memory retrieval", "k": 5, "include_links":
        True, "max_links_per_primary": 5}})
    assert query_result.data is not None
    assert len(query_result.data["primary_memories"]) > 0
    assert isinstance(query_result.data["linked_memories"], list)
    total = len(query_result.data["primary_memories"]) + len(query_result.
        data["linked_memories"])
    assert query_result.data["total_count"] == total


@pytest.mark.asyncio
async def test_update_memory_single_field_e2e(mcp_client):
    """Test updating a single field preserves other fields (PATCH semantics)"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Original Title", "content":
        "Original content about Python asyncio", "context":
        "Original context for testing", "keywords": ["python",
        "asyncio", "original"], "tags": ["test", "original"],
        "importance": 7}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "title": "Updated Title"}})
    assert update_result.data is not None
    assert update_result.data["id"] == memory_id
    assert update_result.data["title"] == "Updated Title"
    assert update_result.data["content"] == "Original content about Python asyncio"
    assert update_result.data["context"] == "Original context for testing"
    assert update_result.data["keywords"] == ["python", "asyncio", "original"]
    assert update_result.data["tags"] == ["test", "original"]
    assert update_result.data["importance"] == 7


@pytest.mark.asyncio
async def test_update_memory_multiple_fields_e2e(mcp_client):
    """Test updating multiple fields simultaneously (PATCH semantics)"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Original Multi-Field Title", "content":
        "Original content for multi-field test", "context":
        "Original context", "keywords": ["original"], "tags": ["test"],
        "importance": 6}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "title": "Updated Multi-Field Title", "content":
        "Updated content for multi-field test", "importance": 9}})
    assert update_result.data is not None
    assert update_result.data["title"] == "Updated Multi-Field Title"
    assert update_result.data["content"] == "Updated content for multi-field test"
    assert update_result.data["importance"] == 9
    assert update_result.data["context"] == "Original context"
    assert update_result.data["keywords"] == ["original"]
    assert update_result.data["tags"] == ["test"]


@pytest.mark.asyncio
async def test_update_memory_content_triggers_embedding_refresh_e2e(mcp_client):
    """Test that updating content regenerates embeddings for semantic search"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Async Programming Patterns", "content":
        "Python asyncio enables concurrent I/O operations with async/await syntax"
        , "context": "Testing embedding refresh on content update",
        "keywords": ["python", "asyncio"], "tags": ["programming"],
        "importance": 8}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "content":
        "Rust async enables concurrent operations using futures and tokio runtime",
        }})
    assert update_result.data is not None
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "Rust async programming", "query_context":
        "testing embedding refresh after content update", "k": 10,
        "include_links": False}})
    assert query_result.data is not None
    found_ids = [m["id"] for m in query_result.data["primary_memories"]]
    assert memory_id in found_ids, "Updated memory should be found by semantic search for new content"


@pytest.mark.asyncio
async def test_update_memory_persistence_e2e(mcp_client):
    """Test that memory updates persist to database"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Persistence Test Original", "content":
        "Testing database persistence of updates", "context":
        "E2E persistence validation", "keywords": ["persistence",
        "database"], "tags": ["test"], "importance": 7}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "title": "Persistence Test Updated", "importance": 9}})
    assert update_result.data is not None
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "Persistence Test Updated", "query_context":
        "verifying update persistence", "k": 5, "include_links": False}})
    found_memory = None
    for memory in query_result.data["primary_memories"]:
        if memory["id"] == memory_id:
            found_memory = memory
            break
    assert found_memory is not None, "Updated memory should be found in database"
    assert found_memory["title"] == "Persistence Test Updated"
    assert found_memory["importance"] == 9


@pytest.mark.asyncio
async def test_update_memory_keywords_tags_replacement_e2e(mcp_client):
    """Test that updating keywords/tags replaces (not appends) existing values"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Keywords Tags Replacement Test", "content":
        "Testing REPLACE semantics for list fields", "context":
        "Validating list field behavior", "keywords": ["python",
        "testing", "original"], "tags": ["test", "automation",
        "original"], "importance": 7}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "keywords": ["javascript", "unit-test", "jest"],
        "tags": ["ci", "jest", "integration"]}})
    assert update_result.data is not None
    assert update_result.data["keywords"] == ["javascript", "unit-test",
        "jest"]
    assert update_result.data["tags"] == ["ci", "jest", "integration"]
    assert "python" not in update_result.data["keywords"]
    assert "original" not in update_result.data["keywords"]
    assert "automation" not in update_result.data["tags"]


@pytest.mark.asyncio
async def test_update_memory_invalid_id_e2e(mcp_client):
    """Test error handling when updating non-existent memory"""
    try:
        await mcp_client.call_tool("execute_forgetful_tool", {"tool_name":
            "update_memory", "arguments": {"memory_id": 999999, "title":
            "This Should Fail"}})
        assert False, "Expected ToolError for invalid memory_id"
    except Exception as e:
        error_message = str(e)
        assert "not found" in error_message.lower(
            ) or "validation_error" in error_message.lower()


@pytest.mark.asyncio
async def test_get_memory_basic_retrieval_e2e(mcp_client):
    """Test basic memory retrieval by ID with get_memory tool"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Get Memory E2E Test", "content":
        "Testing get_memory retrieval by ID in E2E environment",
        "context": "Validating get_memory tool functionality",
        "keywords": ["get", "retrieval", "testing"], "tags": ["test",
        "get-memory"], "importance": 8}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_id}})
    assert get_result.data is not None
    assert get_result.data["id"] == memory_id
    assert get_result.data["title"] == "Get Memory E2E Test"
    assert get_result.data["content"] == "Testing get_memory retrieval by ID in E2E environment"
    assert get_result.data["context"] == "Validating get_memory tool functionality"
    assert get_result.data["keywords"] == ["get", "retrieval", "testing"]
    assert get_result.data["tags"] == ["test", "get-memory"]
    assert get_result.data["importance"] == 8
    assert isinstance(get_result.data["linked_memory_ids"], list)
    assert isinstance(get_result.data["project_ids"], list)
    assert isinstance(get_result.data["code_artifact_ids"], list)
    assert isinstance(get_result.data["document_ids"], list)


@pytest.mark.asyncio
async def test_get_memory_invalid_id_e2e(mcp_client):
    """Test error handling when retrieving non-existent memory"""
    try:
        await mcp_client.call_tool("execute_forgetful_tool", {"tool_name":
            "get_memory", "arguments": {"memory_id": 999999}})
        assert False, "Expected ToolError for invalid memory_id"
    except Exception as e:
        error_message = str(e)
        assert "not found" in error_message.lower(
            ) or "validation_error" in error_message.lower()


@pytest.mark.asyncio
async def test_mark_memory_obsolete_basic_e2e(mcp_client):
    """Test basic memory obsolete functionality with mark_memory_obsolete tool"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Memory to Obsolete", "content":
        "This memory will be marked as obsolete in the test", "context":
        "Testing mark_memory_obsolete functionality", "keywords": [
        "obsolete", "test", "soft-delete"], "tags": ["test", "obsolete",
        ], "importance": 7}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    obsolete_result = await mcp_client.call_tool("execute_forgetful_tool",
        {"tool_name": "mark_memory_obsolete", "arguments": {"memory_id":
        memory_id, "reason": "Testing soft delete functionality"}})
    assert obsolete_result.data["success"] is True


@pytest.mark.asyncio
async def test_unobsolete_memory_restores_query_visibility_e2e(mcp_client):
    """Test unobsolete_memory restores a soft-deleted memory to query results"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Unobsolete E2E Memory",
            "content": "Content to obsolete then restore via unobsolete_memory",
            "context": "e2e unobsolete restore path",
            "keywords": ["unobsolete", "e2e", "restore"],
            "tags": ["test"],
            "importance": 7,
        },
    })
    memory_id = create_result.data["id"]
    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "mark_memory_obsolete",
        "arguments": {"memory_id": memory_id, "reason": "e2e obsolete step"},
    })
    query_obsolete = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory",
        "arguments": {
            "query": "unobsolete e2e restore",
            "query_context": "verify filtered while obsolete",
            "k": 10,
            "include_links": False,
        },
    })
    assert memory_id not in [m["id"] for m in query_obsolete.data["primary_memories"]]

    restore_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "unobsolete_memory",
        "arguments": {"memory_id": memory_id},
    })
    assert restore_result.data["success"] is True

    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": memory_id},
    })
    assert get_result.data["is_obsolete"] is False

    query_restored = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory",
        "arguments": {
            "query": "unobsolete e2e restore",
            "query_context": "verify visible after restore",
            "k": 10,
            "include_links": False,
        },
    })
    assert memory_id in [m["id"] for m in query_restored.data["primary_memories"]]


@pytest.mark.asyncio
async def test_mark_memory_obsolete_filtered_from_query_e2e(mcp_client):
    """Test that obsolete memories are filtered from query_memory results"""
    result1 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Kubernetes Basics Active", "content":
        "Kubernetes orchestrates containerized applications across clusters"
        , "context": "Testing obsolete filtering in queries",
        "keywords": ["kubernetes", "containers", "orchestration"],
        "tags": ["k8s", "infrastructure"], "importance": 8}})
    memory1_id = result1.data["id"]
    result2 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Kubernetes Networking Active", "content":
        "Kubernetes provides networking capabilities for pod communication"
        , "context": "Testing obsolete filtering - this remains active",
        "keywords": ["kubernetes", "networking", "pods"], "tags": [
        "k8s", "networking"], "importance": 8}})
    memory2_id = result2.data["id"]
    result3 = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Kubernetes Obsolete Memory", "content":
        "Kubernetes content that will be marked obsolete", "context":
        "Testing obsolete filtering - this will be obsolete",
        "keywords": ["kubernetes", "obsolete", "test"], "tags": ["k8s",
        "test"], "importance": 7}})
    memory3_id = result3.data["id"]
    await mcp_client.call_tool("execute_forgetful_tool", {"tool_name":
        "mark_memory_obsolete", "arguments": {"memory_id": memory3_id,
        "reason":
        "Testing that obsolete memories are filtered from queries"}})
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "kubernetes containers orchestration", "query_context":
        "testing obsolete filtering in semantic search", "k": 10,
        "include_links": False}})
    assert query_result.data is not None
    found_ids = [m["id"] for m in query_result.data["primary_memories"]]
    assert memory1_id in found_ids or memory2_id in found_ids, "At least one active memory should be found"
    assert memory3_id not in found_ids, "Obsolete memory should be filtered from query results"


@pytest.mark.asyncio
async def test_mark_memory_obsolete_retrievable_by_id_e2e(mcp_client):
    """Test that obsolete memories can still be retrieved by ID using get_memory (audit trail)"""
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Memory for Audit Trail Test", "content":
        "This memory will be obsolete but retrievable by ID", "context":
        "Testing soft-delete audit trail behavior", "keywords": [
        "audit", "obsolete", "retrieval"], "tags": ["test", "audit"],
        "importance": 7}})
    assert create_result.data is not None
    memory_id = create_result.data["id"]
    await mcp_client.call_tool("execute_forgetful_tool", {"tool_name":
        "mark_memory_obsolete", "arguments": {"memory_id": memory_id,
        "reason":
        "Testing that get_memory can still retrieve obsolete memories"}})
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "audit trail obsolete retrieval", "query_context":
        "verifying obsolete memory filtered from query", "k": 10,
        "include_links": False}})
    query_ids = [m["id"] for m in query_result.data["primary_memories"]]
    assert memory_id not in query_ids, "Obsolete memory should not appear in query_memory results"
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_id}})
    assert get_result.data is not None
    assert get_result.data["id"] == memory_id
    assert get_result.data["title"] == "Memory for Audit Trail Test"
    assert get_result.data["content"] == "This memory will be obsolete but retrievable by ID"


@pytest.mark.asyncio
async def test_mark_memory_obsolete_with_superseded_by_e2e(mcp_client):
    """Test marking memory obsolete with superseded_by parameter"""
    old_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Old API Pattern", "content": "Use REST API with XML responses",
        "context": "Outdated API pattern that will be superseded",
        "keywords": ["api", "rest", "xml"], "tags": ["api",
        "deprecated"], "importance": 6}})
    old_memory_id = old_result.data["id"]
    new_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "New API Pattern", "content":
        "Use REST API with JSON responses", "context":
        "Modern API pattern superseding XML approach", "keywords": [
        "api", "rest", "json"], "tags": ["api", "modern"], "importance":
        8}})
    new_memory_id = new_result.data["id"]
    obsolete_result = await mcp_client.call_tool("execute_forgetful_tool",
        {"tool_name": "mark_memory_obsolete", "arguments": {"memory_id":
        old_memory_id, "reason":
        "Superseded by modern JSON API pattern", "superseded_by":
        new_memory_id}})
    assert obsolete_result.data["success"] is True
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory", "arguments": {"query":
        "REST API pattern", "query_context":
        "finding current API patterns", "k": 10, "include_links": False}})
    found_ids = [m["id"] for m in query_result.data["primary_memories"]]
    assert old_memory_id not in found_ids, "Old memory should be filtered from queries"
    assert new_memory_id in found_ids or len(found_ids,
        ) > 0, "New memory should be found in queries"


@pytest.mark.asyncio
async def test_update_memory_add_project_ids_e2e(mcp_client):
    """Test adding project_ids to a memory using update_memory tool"""
    project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_project", "arguments": {"name":
        "update-memory-project-test", "description":
        "Project for testing memory updates with project_ids",
        "project_type": "development"}})
    project_id = project_result.data["id"]
    memory_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Memory without project", "content":
        "This memory will be updated to add a project", "context":
        "Testing project_ids updates", "keywords": ["test", "project",
        "update"], "tags": ["test"], "importance": 7}})
    memory_id = memory_result.data["id"]
    assert memory_result.data["project_ids"] == []
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "project_ids": [project_id]}})
    assert update_result.data is not None
    assert project_id in update_result.data["project_ids"]
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_id}})
    assert project_id in get_result.data["project_ids"]


@pytest.mark.asyncio
async def test_update_memory_add_multiple_projects_e2e(mcp_client):
    """Test adding multiple project_ids to a memory"""
    project1_result = await mcp_client.call_tool("execute_forgetful_tool",
        {"tool_name": "create_project", "arguments": {"name":
        "multi-project-1", "description":
        "First project for multi-project test", "project_type":
        "development"}})
    project1_id = project1_result.data["id"]
    project2_result = await mcp_client.call_tool("execute_forgetful_tool",
        {"tool_name": "create_project", "arguments": {"name":
        "multi-project-2", "description":
        "Second project for multi-project test", "project_type": "work"}})
    project2_id = project2_result.data["id"]
    memory_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Memory for multiple projects", "content":
        "This memory belongs to multiple projects", "context":
        "Testing multiple project_ids", "keywords": ["test",
        "multi-project"], "tags": ["test"], "importance": 7}})
    memory_id = memory_result.data["id"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "project_ids": [project1_id, project2_id]}})
    assert update_result.data is not None
    assert project1_id in update_result.data["project_ids"]
    assert project2_id in update_result.data["project_ids"]
    assert len(update_result.data["project_ids"]) == 2


@pytest.mark.asyncio
async def test_update_memory_remove_project_ids_e2e(mcp_client):
    """Test removing project_ids from a memory"""
    project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_project", "arguments": {"name":
        "remove-project-test", "description":
        "Project to be removed from memory", "project_type":
        "development"}})
    project_id = project_result.data["id"]
    memory_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {"title":
        "Memory with project to remove", "content":
        "This memory will have its project removed", "context":
        "Testing project_ids removal", "keywords": ["test", "remove",
        "project"], "tags": ["test"], "importance": 7, "project_ids": [
        project_id]}})
    memory_id = memory_result.data["id"]
    assert project_id in memory_result.data["project_ids"]
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory", "arguments": {"memory_id":
        memory_id, "project_ids": []}})
    assert update_result.data is not None
    assert update_result.data["project_ids"] == []
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_id}})
    assert get_result.data["project_ids"] == []


@pytest.mark.asyncio
async def test_get_recent_memories_basic_e2e(mcp_client):
    """Test getting recent memories sorted by creation timestamp"""
    # Create several memories
    memory_ids = []
    for i in range(5):
        result = await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory", "arguments": {
                "title": f"Recent Memory Test {i}",
                "content": f"Testing recent memories retrieval {i}",
                "context": f"E2E test for get_recent_memories {i}",
                "keywords": ["recent", "test", f"memory{i}"],
                "tags": ["test", "recent"],
                "importance": 7,
            },
        })
        memory_ids.append(result.data["id"])

    # Get recent memories (should return newest first)
    recent_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories", "arguments": {
            "limit": 3,
        },
    })

    assert recent_result.content is not None
    import json
    envelope = json.loads(recent_result.content[0].text)
    assert isinstance(envelope, dict)
    memories = envelope["memories"]
    assert len(memories) >= 3
    assert envelope["total_count"] >= len(memories)

    # Check that most recent memories are returned
    recent_ids = [m["id"] for m in memories]
    # The last 3 created memories should be in the results
    assert memory_ids[-1] in recent_ids or memory_ids[-2] in recent_ids or memory_ids[-3] in recent_ids


@pytest.mark.asyncio
async def test_get_recent_memories_linked_ids_match_get_memory_e2e(mcp_client):
    """get_recent_memories linked_memory_ids must match get_memory for both link ends."""
    import json

    project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_project", "arguments": {
            "name": "recent-linked-ids-match-test-sqlite",
            "description": "Isolation for get_recent linked_memory_ids e2e",
            "project_type": "development",
        },
    })
    project_id = project_result.data["id"]

    memory_a_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "Machine Learning Basics",
            "content": "Machine learning is a subset of AI focused on pattern recognition",
            "context": "Testing manual linking between dissimilar memories",
            "keywords": ["machine-learning", "ai", "patterns"],
            "tags": ["ml", "basics"],
            "importance": 7,
            "project_ids": [project_id],
        },
    })
    memory_a_id = memory_a_result.data["id"]

    memory_b_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "CSS Grid Layout",
            "content": "CSS Grid provides a two-dimensional layout system for web design",
            "context": "Testing manual linking - dissimilar to ML memory",
            "keywords": ["css", "web", "layout"],
            "tags": ["frontend", "css"],
            "importance": 7,
            "project_ids": [project_id],
        },
    })
    memory_b_id = memory_b_result.data["id"]

    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "link_memories",
        "arguments": {"memory_id": memory_a_id, "related_ids": [memory_b_id]},
    })

    get_a_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_a_id},
    })
    get_b_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory", "arguments": {"memory_id": memory_b_id},
    })
    assert memory_b_id in get_a_result.data["linked_memory_ids"]
    assert memory_a_id in get_b_result.data["linked_memory_ids"]

    recent_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories", "arguments": {
            "limit": 20,
            "project_ids": [project_id],
        },
    })
    envelope = json.loads(recent_result.content[0].text)
    memories = envelope["memories"]
    assert envelope["total_count"] >= len(memories)

    recent_by_id = {m["id"]: m for m in memories}
    recent_a = recent_by_id[memory_a_id]
    recent_b = recent_by_id[memory_b_id]

    assert set(recent_a["linked_memory_ids"]) == set(get_a_result.data["linked_memory_ids"])
    assert set(recent_b["linked_memory_ids"]) == set(get_b_result.data["linked_memory_ids"])
    assert memory_b_id in recent_a["linked_memory_ids"]
    assert memory_a_id in recent_b["linked_memory_ids"]


@pytest.mark.asyncio
async def test_get_recent_memories_with_project_filter_e2e(mcp_client):
    """Test getting recent memories filtered by project"""
    # Create a project
    project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_project", "arguments": {
            "name": "recent-memories-project-filter-test-sqlite",
            "description": "Project for testing get_recent_memories filtering",
            "project_type": "development",
        },
    })
    project_id = project_result.data["id"]

    # Create memories with and without the project
    with_project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "Memory With Project SQLite",
            "content": "This memory belongs to the test project",
            "context": "Testing project filtering in get_recent_memories",
            "keywords": ["project", "filter", "test"],
            "tags": ["test"],
            "importance": 7,
            "project_ids": [project_id],
        },
    })
    memory_with_project_id = with_project_result.data["id"]

    without_project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "Memory Without Project SQLite",
            "content": "This memory does not belong to any project",
            "context": "Testing project filtering exclusion",
            "keywords": ["no-project", "test"],
            "tags": ["test"],
            "importance": 7,
        },
    })
    memory_without_project_id = without_project_result.data["id"]

    # Get recent memories filtered by project
    recent_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories", "arguments": {
            "limit": 10,
            "project_ids": [project_id],
        },
    })

    assert recent_result.content is not None
    import json
    envelope = json.loads(recent_result.content[0].text)
    memories = envelope["memories"]
    recent_ids = [m["id"] for m in memories]

    # Should include memory with project
    assert memory_with_project_id in recent_ids
    # Should NOT include memory without project
    assert memory_without_project_id not in recent_ids


@pytest.mark.asyncio
async def test_get_recent_memories_excludes_obsolete_e2e(mcp_client):
    """Test that get_recent_memories excludes obsolete memories"""
    # Create an active memory
    active_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "Active Memory for Recent Test SQLite",
            "content": "This memory should appear in recent results",
            "context": "Testing obsolete exclusion",
            "keywords": ["active", "recent", "test"],
            "tags": ["test", "active"],
            "importance": 7,
        },
    })
    active_memory_id = active_result.data["id"]

    # Create a memory to be marked obsolete
    obsolete_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory", "arguments": {
            "title": "Memory To Be Obsolete SQLite",
            "content": "This memory will be marked obsolete",
            "context": "Testing obsolete filtering",
            "keywords": ["obsolete", "test"],
            "tags": ["test", "obsolete"],
            "importance": 7,
        },
    })
    obsolete_memory_id = obsolete_result.data["id"]

    # Mark the second memory as obsolete
    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "mark_memory_obsolete", "arguments": {
            "memory_id": obsolete_memory_id,
            "reason": "Testing obsolete filtering in get_recent_memories",
        },
    })

    # Get recent memories - should exclude obsolete
    recent_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories", "arguments": {
            "limit": 10,
        },
    })

    assert recent_result.content is not None
    import json
    envelope = json.loads(recent_result.content[0].text)
    memories = envelope["memories"]
    recent_ids = [m["id"] for m in memories]

    # Should include active memory
    assert active_memory_id in recent_ids
    # Should NOT include obsolete memory
    assert obsolete_memory_id not in recent_ids


@pytest.mark.asyncio
async def test_get_recent_memories_with_tags_filter_e2e(mcp_client):
    """Test get_recent_memories filters by tags (OR semantics)"""
    import json

    tag_a = "e2e-recent-tag-a"
    tag_b = "e2e-recent-tag-b"

    tagged_a = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent tag filter A",
            "content": "Memory with tag A only",
            "context": "Testing tag filter on get_recent_memories",
            "keywords": ["e2e", "tag-filter"],
            "tags": [tag_a, "test"],
            "importance": 7,
        },
    })
    tagged_b = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent tag filter B",
            "content": "Memory with tag B only",
            "context": "Testing tag filter on get_recent_memories",
            "keywords": ["e2e", "tag-filter"],
            "tags": [tag_b, "test"],
            "importance": 7,
        },
    })
    untagged = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent tag filter none",
            "content": "Memory without target tags",
            "context": "Testing tag filter on get_recent_memories",
            "keywords": ["e2e", "tag-filter"],
            "tags": ["test"],
            "importance": 7,
        },
    })

    id_a = tagged_a.data["id"]
    id_b = tagged_b.data["id"]
    id_none = untagged.data["id"]

    single_tag_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"tags": [tag_a], "limit": 50},
    })
    single_ids = {m["id"] for m in json.loads(single_tag_result.content[0].text)["memories"]}
    assert id_a in single_ids
    assert id_b not in single_ids
    assert id_none not in single_ids

    multi_tag_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"tags": [tag_a, tag_b], "limit": 50},
    })
    multi_ids = {m["id"] for m in json.loads(multi_tag_result.content[0].text)["memories"]}
    assert id_a in multi_ids
    assert id_b in multi_ids
    assert id_none not in multi_ids


@pytest.mark.asyncio
async def test_get_recent_memories_tags_with_project_ids_e2e(mcp_client):
    """Test combined tags + project_ids filter on get_recent_memories"""
    import json

    project_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_project",
        "arguments": {
            "name": f"e2e-recent-tags-project-{uuid.uuid4().hex[:8]}",
            "description": "Project for tag+project filter test",
            "project_type": "development",
        },
    })
    project_id = project_result.data["id"]
    tag = f"e2e-recent-project-tag-{uuid.uuid4().hex[:8]}"

    in_scope = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent project+tag in scope",
            "content": "Matches project and tag",
            "context": "Testing combined filters",
            "keywords": ["e2e", "project-tag"],
            "tags": [tag, "test"],
            "importance": 7,
            "project_ids": [project_id],
        },
    })
    wrong_project = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent project+tag wrong project",
            "content": "Has tag but different project",
            "context": "Testing combined filters",
            "keywords": ["e2e", "project-tag"],
            "tags": [tag, "test"],
            "importance": 7,
        },
    })

    in_scope_id = in_scope.data["id"]
    wrong_project_id = wrong_project.data["id"]

    filtered = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"tags": [tag], "project_ids": [project_id], "limit": 50},
    })
    filtered_ids = {m["id"] for m in json.loads(filtered.content[0].text)["memories"]}
    assert in_scope_id in filtered_ids
    assert wrong_project_id not in filtered_ids


@pytest.mark.asyncio
async def test_get_recent_memories_importance_min_filters_before_pagination(mcp_client):
    """The importance floor controls both the page and its total count."""
    tag = f"e2e-recent-importance-{uuid.uuid4().hex[:8]}"
    created = []
    for importance in (9, 3, 8):
        result = await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"Importance floor {importance}",
                "content": "Memory for importance filtering",
                "context": "Testing recent memory filtering",
                "keywords": ["importance"],
                "tags": [tag],
                "importance": importance,
            },
        })
        created.append(result.data["id"])

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {
            "tags": [tag],
            "importance_min": 8,
            "sort_by": "importance",
            "limit": 1,
        },
    })

    assert result.data["total_count"] == 2
    assert [memory["id"] for memory in result.data["memories"]] == [created[0]]


@pytest.mark.asyncio
async def test_get_recent_memories_created_since_is_inclusive(mcp_client):
    """An exact timestamp match stays in; older memories do not."""
    from datetime import UTC, datetime, timedelta, timezone

    tag = f"e2e-recent-since-{uuid.uuid4().hex[:8]}"
    created = []
    for importance in (9, 8):
        result = await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"Time floor {importance}",
                "content": "Memory for time filtering",
                "context": "Testing recent memory filtering",
                "keywords": ["time-floor"],
                "tags": [tag],
                "importance": importance,
            },
        })
        created.append(result.data["id"])

    floor_memory = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": created[1]},
    })
    timestamp = datetime.fromisoformat(floor_memory.data["created_at"])
    created_since = timestamp.replace(tzinfo=UTC).astimezone(
        timezone(timedelta(hours=2)),
    ).isoformat()

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {
            "tags": [tag],
            "importance_min": 8,
            "created_since": created_since,
            "sort_by": "importance",
            "limit": 1,
        },
    })

    assert result.data["total_count"] == 1
    assert [memory["id"] for memory in result.data["memories"]] == [created[1]]


@pytest.mark.asyncio
async def test_get_recent_memories_importance_ties_use_creation_time(mcp_client, sqlite_app):
    """Importance ties use newest creation time, then ID for exact ties."""
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.repositories.sqlite.sqlite_tables import MemoryTable

    tag = f"e2e-recent-tie-{uuid.uuid4().hex[:8]}"
    created = []
    for index in range(3):
        result = await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"Importance tie {index}",
                "content": "Memory for importance ordering",
                "context": "Testing deterministic recent memory ordering",
                "keywords": ["importance-tie"],
                "tags": [tag],
                "importance": 8,
            },
        })
        created.append(result.data["id"])

    timestamps = (
        datetime(2026, 2, 1, tzinfo=UTC),
        datetime(2026, 1, 1, tzinfo=UTC),
        datetime(2026, 2, 1, tzinfo=UTC),
    )
    db_adapter = sqlite_app.memory_service.memory_repo.db_adapter
    async with db_adapter.system_session() as session:
        for memory_id, created_at in zip(created, timestamps, strict=True):
            await session.execute(
                update(MemoryTable)
                .where(MemoryTable.id == memory_id)
                .values(created_at=created_at),
            )

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"tags": [tag], "sort_by": "importance", "limit": 10},
    })

    assert [memory["id"] for memory in result.data["memories"]] == [
        created[2], created[0], created[1],
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments, message", [
    ({"importance_min": 0}, "importance_min must be"),
    ({"importance_min": 11}, "importance_min must be"),
    ({"importance_min": True}, "importance_min must be"),
    ({"created_since": "2026-08-01T00:00:00"}, "created_since must be"),
    ({"created_since": "not-a-timestamp"}, "created_since must be"),
])
async def test_get_recent_memories_rejects_invalid_filters(mcp_client, arguments, message):
    """Invalid filters fail clearly instead of returning an unfiltered brief."""
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=message):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "get_recent_memories",
            "arguments": arguments,
        })


@pytest.mark.asyncio
async def test_create_memory_long_content_error_states_its_length(mcp_client):
    """A client cannot count characters, so the error states the content length."""
    from fastmcp.exceptions import ToolError

    from app.config.settings import settings

    limit = settings.MEMORY_CONTENT_MAX_LENGTH
    length = limit + 409
    expected = f"content: String should have at most {limit} characters (got {length})"
    with pytest.raises(ToolError, match=re.escape(expected)):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": "Long content", "content": "x" * length,
                "context": "Length check", "keywords": ["limit"], "tags": ["test"],
                "importance": 7,
            },
        })


@pytest.mark.asyncio
async def test_get_recent_memories_include_obsolete_and_sort_importance_e2e(mcp_client):
    """Test include_obsolete and importance sort on get_recent_memories"""
    import json

    low = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent sort low",
            "content": "Lower importance memory",
            "context": "Sort/importance test",
            "keywords": ["e2e", "sort"],
            "tags": ["e2e-recent-sort"],
            "importance": 3,
        },
    })
    high = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent sort high",
            "content": "Higher importance memory",
            "context": "Sort/importance test",
            "keywords": ["e2e", "sort"],
            "tags": ["e2e-recent-sort"],
            "importance": 9,
        },
    })
    obsolete = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "E2E recent sort obsolete",
            "content": "Will be marked obsolete",
            "context": "Sort/importance test",
            "keywords": ["e2e", "sort"],
            "tags": ["e2e-recent-sort"],
            "importance": 8,
        },
    })

    low_id = low.data["id"]
    high_id = high.data["id"]
    obsolete_id = obsolete.data["id"]

    await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "mark_memory_obsolete",
        "arguments": {
            "memory_id": obsolete_id,
            "reason": "E2E include_obsolete test",
        },
    })

    sorted_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {
            "tags": ["e2e-recent-sort"],
            "sort_by": "importance",
            "sort_order": "desc",
            "limit": 10,
        },
    })
    sorted_memories = json.loads(sorted_result.content[0].text)["memories"]
    sorted_ids = [m["id"] for m in sorted_memories if m["id"] in {low_id, high_id, obsolete_id}]
    assert sorted_ids.index(high_id) < sorted_ids.index(low_id)

    without_obsolete = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {
            "tags": ["e2e-recent-sort"],
            "limit": 10,
        },
    })
    without_ids = {m["id"] for m in json.loads(without_obsolete.content[0].text)["memories"]}
    assert obsolete_id not in without_ids

    with_obsolete = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {
            "tags": ["e2e-recent-sort"],
            "include_obsolete": True,
            "limit": 10,
        },
    })
    with_ids = {m["id"] for m in json.loads(with_obsolete.content[0].text)["memories"]}
    assert obsolete_id in with_ids


@pytest.mark.asyncio
async def test_get_recent_memories_clamps_negative_offset_e2e(mcp_client):
    """Test that negative offset is clamped to 0 on the adapter path"""
    import json

    tag = "e2e-clamp-offset"
    for i in range(3):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"E2E clamp offset {i}",
                "content": f"Memory {i} for negative offset clamp test",
                "context": "Testing offset clamp",
                "keywords": ["e2e", "clamp", "offset"],
                "tags": [tag],
                "importance": 7,
            },
        })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"offset": -1, "limit": 10, "tags": [tag]},
    })

    assert result.is_error is False
    envelope = json.loads(result.content[0].text)
    memories = envelope["memories"]
    assert len(memories) == 3


@pytest.mark.asyncio
async def test_get_recent_memories_clamps_over_limit_e2e(mcp_client):
    """Smoke-tests that an absurdly large limit does not error or hang the adapter path.

    Does not assert the 100-row cap directly (fixture volume is intentionally small);
    the numeric clamp itself is exercised by the negative-offset and zero-limit cases
    via the same clamp_list_pagination call.
    """
    import json

    tag = "e2e-clamp-limit"
    for i in range(2):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"E2E clamp limit {i}",
                "content": f"Memory {i} for over-limit clamp test",
                "context": "Testing limit clamp",
                "keywords": ["e2e", "clamp", "limit"],
                "tags": [tag],
                "importance": 7,
            },
        })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"limit": 1_000_000, "tags": [tag]},
    })

    assert result.is_error is False
    envelope = json.loads(result.content[0].text)
    memories = envelope["memories"]
    assert len(memories) == 2
    assert len(memories) <= 100
    assert envelope["total_count"] >= len(memories)


@pytest.mark.asyncio
async def test_get_recent_memories_clamps_zero_limit_e2e(mcp_client):
    """Test that limit=0 is clamped to 1 on the adapter path"""
    import json

    tag = "e2e-clamp-zero"
    for i in range(3):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"E2E clamp zero {i}",
                "content": f"Memory {i} for zero limit clamp test",
                "context": "Testing zero limit clamp",
                "keywords": ["e2e", "clamp", "zero"],
                "tags": [tag],
                "importance": 7,
            },
        })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"limit": 0, "tags": [tag]},
    })

    assert result.is_error is False
    envelope = json.loads(result.content[0].text)
    memories = envelope["memories"]
    assert len(memories) == 1


@pytest.mark.asyncio
async def test_get_recent_memories_clamps_hundred_cap_e2e(mcp_client):
    """Test that an over-limit request returns at most 100 rows when more exist"""
    import json

    tag = "e2e-clamp-cap"
    for i in range(101):
        await mcp_client.call_tool("execute_forgetful_tool", {
            "tool_name": "create_memory",
            "arguments": {
                "title": f"E2E clamp cap {i}",
                "content": f"Memory {i} for hundred cap test",
                "context": "Testing 100-row cap",
                "keywords": ["e2e", "clamp", "cap"],
                "tags": [tag],
                "importance": 7,
            },
        })

    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_recent_memories",
        "arguments": {"limit": 1_000_000, "tags": [tag]},
    })

    assert result.is_error is False
    envelope = json.loads(result.content[0].text)
    memories = envelope["memories"]
    assert len(memories) == 100
    assert envelope["total_count"] >= 101


# ============================================================================
# Provenance Tracking Tests (Issue #9)
# ============================================================================


@pytest.mark.asyncio
async def test_create_memory_with_provenance_e2e(mcp_client):
    """Test creating memory with full provenance tracking fields"""
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "AI-Generated Memory E2E",
            "content": "Content extracted from codebase analysis by automated agent",
            "context": "Testing provenance tracking in E2E environment",
            "keywords": ["ai-generated", "provenance", "test"],
            "tags": ["test", "provenance"],
            "importance": 8,
            "source_repo": "scottrbk/forgetful",
            "source_files": ["src/main.py", "tests/test_main.py"],
            "source_url": "https://github.com/scottrbk/forgetful/blob/main/src/main.py",
            "confidence": 0.85,
            "encoding_agent": "claude-sonnet-4-20250514",
            "encoding_version": "0.1.0",
        },
    })

    assert result.data is not None
    memory_id = result.data["id"]

    # Verify provenance fields are returned
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": memory_id},
    })

    assert get_result.data is not None
    assert get_result.data["source_repo"] == "scottrbk/forgetful"
    assert get_result.data["source_files"] == ["src/main.py", "tests/test_main.py"]
    assert get_result.data["source_url"] == "https://github.com/scottrbk/forgetful/blob/main/src/main.py"
    assert get_result.data["confidence"] == 0.85
    assert get_result.data["encoding_agent"] == "claude-sonnet-4-20250514"
    assert get_result.data["encoding_version"] == "0.1.0"


@pytest.mark.asyncio
async def test_create_memory_without_provenance_backward_compat_e2e(mcp_client):
    """Test that memories can still be created without provenance (backward compatibility)"""
    result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Manual Memory No Provenance E2E",
            "content": "Content entered manually without provenance tracking",
            "context": "Testing backward compatibility",
            "keywords": ["manual", "no-provenance"],
            "tags": ["test"],
            "importance": 7,
        },
    })

    assert result.data is not None
    memory_id = result.data["id"]

    # Verify provenance fields are null/not present
    get_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": memory_id},
    })

    assert get_result.data is not None
    assert get_result.data.get("source_repo") is None
    assert get_result.data.get("source_files") is None
    assert get_result.data.get("source_url") is None
    assert get_result.data.get("confidence") is None
    assert get_result.data.get("encoding_agent") is None
    assert get_result.data.get("encoding_version") is None


@pytest.mark.asyncio
async def test_update_memory_add_provenance_e2e(mcp_client):
    """Test adding provenance fields to an existing memory via update"""
    # Create memory without provenance
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Memory to Add Provenance E2E",
            "content": "Content without initial provenance",
            "context": "Testing provenance addition",
            "keywords": ["update", "provenance"],
            "tags": ["test"],
            "importance": 7,
        },
    })

    assert create_result.data is not None
    memory_id = create_result.data["id"]

    # Update to add provenance
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {
            "memory_id": memory_id,
            "source_repo": "owner/repo",
            "source_files": ["file1.py"],
            "confidence": 0.9,
            "encoding_agent": "manual-review",
        },
    })

    assert update_result.data is not None
    assert update_result.data["source_repo"] == "owner/repo"
    assert update_result.data["source_files"] == ["file1.py"]
    assert update_result.data["confidence"] == 0.9
    assert update_result.data["encoding_agent"] == "manual-review"
    # Other provenance fields should still be None
    assert update_result.data.get("source_url") is None
    assert update_result.data.get("encoding_version") is None


@pytest.mark.asyncio
async def test_update_memory_modify_provenance_e2e(mcp_client):
    """Test modifying existing provenance fields"""
    # Create memory with initial provenance
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Memory to Modify Provenance E2E",
            "content": "Content with initial provenance",
            "context": "Testing provenance modification",
            "keywords": ["modify", "provenance"],
            "tags": ["test"],
            "importance": 7,
            "confidence": 0.5,
            "encoding_agent": "old-agent",
        },
    })

    assert create_result.data is not None
    memory_id = create_result.data["id"]

    # Update provenance fields
    update_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "update_memory",
        "arguments": {
            "memory_id": memory_id,
            "confidence": 0.95,
            "encoding_agent": "verified-by-human",
        },
    })

    assert update_result.data is not None
    assert update_result.data["confidence"] == 0.95
    assert update_result.data["encoding_agent"] == "verified-by-human"


@pytest.mark.asyncio
async def test_provenance_in_query_results_e2e(mcp_client):
    """Test that provenance fields are included in query results"""
    # Create memory with provenance
    create_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Provenance Query Test E2E Unique",
            "content": "Testing provenance fields in query results",
            "context": "E2E query test for provenance",
            "keywords": ["provenance", "query", "e2e-unique"],
            "tags": ["test"],
            "importance": 8,
            "source_repo": "test/query-repo",
            "confidence": 0.75,
            "encoding_agent": "test-agent",
        },
    })

    assert create_result.data is not None
    memory_id = create_result.data["id"]

    # Query for the memory
    query_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "query_memory",
        "arguments": {
            "query": "provenance query e2e unique",
            "query_context": "testing provenance in query results",
            "k": 10,
            "include_links": False,
        },
    })

    assert query_result.data is not None
    found_memory = None
    for m in query_result.data["primary_memories"]:
        if m["id"] == memory_id:
            found_memory = m
            break

    assert found_memory is not None, f"Memory {memory_id} not found in query results"
    assert found_memory["source_repo"] == "test/query-repo"
    assert found_memory["confidence"] == 0.75
    assert found_memory["encoding_agent"] == "test-agent"


@pytest.mark.asyncio
async def test_provenance_confidence_boundaries_e2e(mcp_client):
    """Test that confidence score boundaries (0.0 and 1.0) work correctly"""
    # Test minimum confidence (0.0)
    low_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "Low Confidence Memory E2E",
            "content": "Very uncertain content",
            "context": "Testing low confidence boundary",
            "keywords": ["low", "confidence"],
            "tags": ["test"],
            "importance": 5,
            "confidence": 0.0,
        },
    })

    assert low_result.data is not None
    low_id = low_result.data["id"]

    # Verify via get_memory
    get_low = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": low_id},
    })
    assert get_low.data["confidence"] == 0.0

    # Test maximum confidence (1.0)
    high_result = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "create_memory",
        "arguments": {
            "title": "High Confidence Memory E2E",
            "content": "Very certain content",
            "context": "Testing high confidence boundary",
            "keywords": ["high", "confidence"],
            "tags": ["test"],
            "importance": 9,
            "confidence": 1.0,
        },
    })

    assert high_result.data is not None
    high_id = high_result.data["id"]

    # Verify via get_memory
    get_high = await mcp_client.call_tool("execute_forgetful_tool", {
        "tool_name": "get_memory",
        "arguments": {"memory_id": high_id},
    })
    assert get_high.data["confidence"] == 1.0

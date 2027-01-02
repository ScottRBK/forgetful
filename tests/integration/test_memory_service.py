"""Integration tests for MemoryService with stubbed database

Tests critical memory workflows without real PostgreSQL/embeddings dependency
"""
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.config.settings import settings
from app.models.activity_models import ActionType, EntityType
from app.models.memory_models import MemoryCreate, MemoryQueryRequest, MemoryUpdate


@pytest.mark.asyncio
async def test_create_memory_basic(test_memory_service):
    """Test basic memory creation without auto-linking"""
    user_id = uuid4()

    memory_data = MemoryCreate(
        title="Test Memory",
        content="This is a test memory about integration testing patterns",
        context="Testing memory creation in isolated environment",
        keywords=["test", "integration", "memory"],
        tags=["testing", "pattern"],
        importance=7,
    )

    write_result = await test_memory_service.create_memory(
        user_id=user_id,
        memory_data=memory_data,
    )
    memory = write_result.memory
    similar_memories = write_result.similar_memories

    assert memory is not None
    assert memory.id is not None
    assert memory.title == "Test Memory"
    assert memory.importance == 7
    assert isinstance(memory.linked_memory_ids, list)
    assert isinstance(similar_memories, list)


@pytest.mark.asyncio
async def test_create_memory_with_auto_linking(test_memory_service):
    """Test that create_memory auto-links to similar memories"""
    user_id = uuid4()

    # Create first memory
    memory1_data = MemoryCreate(
        title="Python Testing Best Practices",
        content="Use pytest for async testing with proper fixtures",
        context="Documenting testing approach for Python projects",
        keywords=["python", "pytest", "testing"],
        tags=["testing", "python"],
        importance=9,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    # Create second similar memory - should auto-link
    memory2_data = MemoryCreate(
        title="Python Integration Testing",
        content="Integration tests verify multiple layers work together",
        context="Extending testing documentation with integration patterns",
        keywords=["python", "integration", "testing"],
        tags=["testing", "python"],
        importance=8,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory
    similar_memories = write_result.similar_memories

    # Verify auto-linking occurred
    assert len(similar_memories) > 0
    assert memory1.id in memory2.linked_memory_ids
    assert similar_memories[0].id == memory1.id


@pytest.mark.asyncio
async def test_query_memory_with_token_budget(test_memory_service):
    """Test that query_memory calculates token counts correctly"""
    user_id = uuid4()

    # Create multiple memories with varying importance
    for i in range(10):
        memory_data = MemoryCreate(
            title=f"Memory {i}",
            content=f"Content for memory {i} with detailed information",
            context=f"Context {i}",
            keywords=[f"keyword{i}"],
            tags=[f"tag{i}"],
            importance=5 + (i % 5),  # Importance 5-9
        )
        await test_memory_service.create_memory(user_id, memory_data)

    # Query memories
    query_request = MemoryQueryRequest(
        query="test query",
        query_context="looking for test information",
        k=10,
        include_links=False,
    )

    result = await test_memory_service.query_memory(user_id, query_request)

    # Verify token counting works
    assert result.token_count > 0  # Should have counted tokens
    assert result.total_count == 10  # Should return all memories
    assert len(result.primary_memories) == 10
    assert result.truncated is False  # Should not truncate with reasonable content


@pytest.mark.asyncio
async def test_query_memory_with_linked_memories(test_memory_service):
    """Test that query_memory retrieves 1-hop linked memories"""
    user_id = uuid4()

    # Create primary memory
    primary_data = MemoryCreate(
        title="Primary Memory",
        content="Main memory content",
        context="Primary context",
        keywords=["primary"],
        tags=["main"],
        importance=9,
    )
    write_result = await test_memory_service.create_memory(user_id, primary_data)
    primary = write_result.memory

    # Create linked memory
    linked_data = MemoryCreate(
        title="Linked Memory",
        content="Related content",
        context="Related context",
        keywords=["linked"],
        tags=["related"],
        importance=8,
    )
    write_result = await test_memory_service.create_memory(user_id, linked_data)
    linked = write_result.memory

    # Manually link them
    await test_memory_service.link_memories(
        user_id=user_id,
        memory_id=primary.id,
        related_ids=[linked.id],
    )

    # Query should return primary + linked
    query_request = MemoryQueryRequest(
        query="primary",
        query_context="searching for primary memory",
        k=5,
        include_links=True,
        max_links_per_primary=5,
    )

    result = await test_memory_service.query_memory(user_id, query_request)

    # Should have primary memory
    assert len(result.primary_memories) >= 1
    assert any(m.id == primary.id for m in result.primary_memories)

    # Should have linked memory
    if result.linked_memories:
        assert any(lm.memory.id == linked.id for lm in result.linked_memories)


@pytest.mark.asyncio
async def test_link_memories_bidirectional(test_memory_service):
    """Test that manual linking creates bidirectional links"""
    user_id = uuid4()

    # Create two DISSIMILAR memories to avoid auto-linking
    memory1_data = MemoryCreate(
        title="Python AsyncIO Event Loop",
        content="AsyncIO provides event loop for asynchronous programming in Python",
        context="Technical documentation about Python async features",
        keywords=["python", "asyncio", "async"],
        tags=["programming", "python"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="Database Connection Pooling",
        content="Connection pooling improves database performance by reusing connections",
        context="Database optimization technique",
        keywords=["database", "pooling", "performance"],
        tags=["database", "optimization"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory

    # Link them
    links_created = await test_memory_service.link_memories(
        user_id=user_id,
        memory_id=memory1.id,
        related_ids=[memory2.id],
    )

    assert len(links_created) > 0

    # Verify bidirectional - memory1 should link to memory2
    updated_memory1 = await test_memory_service.get_memory(user_id, memory1.id)
    assert memory2.id in updated_memory1.linked_memory_ids

    # And memory2 should link to memory1
    updated_memory2 = await test_memory_service.get_memory(user_id, memory2.id)
    assert memory1.id in updated_memory2.linked_memory_ids


@pytest.mark.asyncio
async def test_list_memories_linked_ids_match_get_memory(test_memory_service):
    """list_memories linked_memory_ids must match get_memory for both link ends."""
    user_id = uuid4()

    memory1_data = MemoryCreate(
        title="Python AsyncIO Event Loop",
        content="AsyncIO provides event loop for asynchronous programming in Python",
        context="Technical documentation about Python async features",
        keywords=["python", "asyncio", "async"],
        tags=["programming", "python"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="Database Connection Pooling",
        content="Connection pooling improves database performance by reusing connections",
        context="Database optimization technique",
        keywords=["database", "pooling", "performance"],
        tags=["database", "optimization"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory

    await test_memory_service.link_memories(
        user_id=user_id,
        memory_id=memory1.id,
        related_ids=[memory2.id],
    )

    get_a = await test_memory_service.get_memory(user_id, memory1.id)
    get_b = await test_memory_service.get_memory(user_id, memory2.id)
    assert memory2.id in get_a.linked_memory_ids
    assert memory1.id in get_b.linked_memory_ids

    recent, total = await test_memory_service.list_memories(user_id=user_id, limit=10)
    assert total >= 2

    recent_by_id = {m.id: m for m in recent}
    recent_a = recent_by_id[memory1.id]
    recent_b = recent_by_id[memory2.id]

    assert set(recent_a.linked_memory_ids) == set(get_a.linked_memory_ids)
    assert set(recent_b.linked_memory_ids) == set(get_b.linked_memory_ids)
    assert memory2.id in recent_a.linked_memory_ids
    assert memory1.id in recent_b.linked_memory_ids


@pytest.mark.asyncio
async def test_update_memory_content(test_memory_service):
    """Test updating memory content"""
    user_id = uuid4()

    # Create memory
    memory_data = MemoryCreate(
        title="Original Title",
        content="Original content",
        context="Original context",
        keywords=["original"],
        tags=["original"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory_data)
    memory = write_result.memory

    # Update content and importance
    memory_update = MemoryUpdate(
        title="Updated Title",
        content="Updated content with new information",
        importance=9,
    )

    updated_memory = await test_memory_service.update_memory(
        user_id=user_id,
        memory_id=memory.id,
        updated_memory=memory_update,
    )
    updated_memory = updated_memory.memory

    assert updated_memory is not None
    assert updated_memory.title == "Updated Title"
    assert updated_memory.content == "Updated content with new information"
    assert updated_memory.importance == 9
    assert updated_memory.id == memory.id


@pytest.mark.asyncio
async def test_mark_memory_obsolete(test_memory_service):
    """Test soft delete with superseded_by reference"""
    user_id = uuid4()

    # Create old memory
    old_memory_data = MemoryCreate(
        title="Old Memory",
        content="Outdated information",
        context="Old context",
        keywords=["old"],
        tags=["outdated"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, old_memory_data)
    old_memory = write_result.memory

    # Create new memory that supersedes it
    new_memory_data = MemoryCreate(
        title="New Memory",
        content="Updated information",
        context="New context",
        keywords=["new"],
        tags=["current"],
        importance=8,
    )
    write_result = await test_memory_service.create_memory(user_id, new_memory_data)
    new_memory = write_result.memory

    # Mark old memory as obsolete
    success = await test_memory_service.mark_memory_obsolete(
        user_id=user_id,
        memory_id=old_memory.id,
        reason="Superseded by updated information",
        superseded_by=new_memory.id,
    )

    assert success.success is True

    # Old memory should still be retrievable for audit purposes
    obsolete_memory = await test_memory_service.get_memory(user_id, old_memory.id)
    assert obsolete_memory is not None
    assert obsolete_memory.id == old_memory.id
    assert obsolete_memory.is_obsolete is True
    assert obsolete_memory.obsolete_reason == "Superseded by updated information"
    assert obsolete_memory.superseded_by == new_memory.id
    assert obsolete_memory.obsoleted_at is not None

    # New memory should still be accessible
    retrieved = await test_memory_service.get_memory(user_id, new_memory.id)
    assert retrieved.id == new_memory.id
    assert retrieved.is_obsolete is False


@pytest.mark.asyncio
async def test_list_memories_defaults_to_recent_first(test_memory_service):
    """Test listing memories with the default creation timestamp order."""
    user_id = uuid4()

    # Create memories with small delays to ensure different timestamps
    import asyncio
    memories_created = []
    for i in range(5):
        memory_data = MemoryCreate(
            title=f"Memory {i}",
            content=f"Content for memory {i}",
            context=f"Context {i}",
            keywords=[f"keyword{i}"],
            tags=[f"tag{i}"],
            importance=7,
        )
        write_result = await test_memory_service.create_memory(user_id, memory_data)
        memory = write_result.memory
        memories_created.append(memory)
        await asyncio.sleep(0.01)  # Small delay to ensure different timestamps

    # Get recent memories (should be in reverse creation order)
    recent, total = await test_memory_service.list_memories(user_id, limit=3)

    assert len(recent) == 3
    assert total == 5  # Total count before pagination
    # Most recent should be first (Memory 4, then 3, then 2)
    assert recent[0].title == "Memory 4"
    assert recent[1].title == "Memory 3"
    assert recent[2].title == "Memory 2"


@pytest.mark.asyncio
async def test_list_memories_with_project_filter(test_memory_service):
    """Test listing memories filtered by project."""
    user_id = uuid4()

    # Create memories with different project associations
    memory1_data = MemoryCreate(
        title="Project A Memory 1",
        content="Content for project A",
        context="Context A",
        keywords=["projectA"],
        tags=["project"],
        importance=7,
        project_ids=[1],
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    _memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="Project B Memory",
        content="Content for project B",
        context="Context B",
        keywords=["projectB"],
        tags=["project"],
        importance=7,
        project_ids=[2],
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    _memory2 = write_result.memory

    memory3_data = MemoryCreate(
        title="Project A Memory 2",
        content="Another content for project A",
        context="Context A2",
        keywords=["projectA"],
        tags=["project"],
        importance=7,
        project_ids=[1],
    )
    write_result = await test_memory_service.create_memory(user_id, memory3_data)
    _memory3 = write_result.memory

    # Get recent memories for project 1 only
    recent_project_a, total = await test_memory_service.list_memories(
        user_id,
        limit=10,
        project_ids=[1],
    )

    assert len(recent_project_a) == 2
    assert total == 2  # Total count for filtered results
    # Should only have Project A memories
    assert all("Project A" in m.title for m in recent_project_a)


@pytest.mark.asyncio
async def test_list_memories_created_since_accepts_offset_and_counts_matches(test_memory_service):
    """The service keeps the time floor inclusive before paging."""
    from datetime import timedelta, timezone

    user_id = uuid4()
    created = []
    for importance in (9, 8, 3):
        write_result = await test_memory_service.create_memory(
            user_id,
            MemoryCreate(
                title=f"Created since {importance}",
                content="Memory for time-floor filtering",
                context="Testing list_memories",
                keywords=["created-since"],
                tags=["created-since"],
                importance=importance,
            ),
        )
        memory = write_result.memory
        created.append(memory)

    floor = created[1].created_at.astimezone(timezone(timedelta(hours=2)))

    memories, total = await test_memory_service.list_memories(
        user_id,
        limit=1,
        importance_min=8,
        created_since=floor,
        sort_by="importance",
    )

    assert total == 1
    assert [memory.id for memory in memories] == [created[1].id]


@pytest.mark.asyncio
async def test_list_memories_excludes_obsolete(test_memory_service):
    """Test that list_memories excludes obsolete memories."""
    user_id = uuid4()

    # Create memories
    memory1_data = MemoryCreate(
        title="Active Memory",
        content="This memory is active",
        context="Active context",
        keywords=["active"],
        tags=["current"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="To Be Obsolete",
        content="This will be marked obsolete",
        context="Obsolete context",
        keywords=["obsolete"],
        tags=["old"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory

    # Mark second memory as obsolete
    await test_memory_service.mark_memory_obsolete(
        user_id=user_id,
        memory_id=memory2.id,
        reason="Testing obsolete filtering",
    )

    # Get recent memories - should only return active one
    recent, total = await test_memory_service.list_memories(user_id, limit=10)

    assert len(recent) == 1
    assert total == 1  # Only non-obsolete count
    assert recent[0].id == memory1.id
    assert recent[0].title == "Active Memory"


@pytest.mark.asyncio
async def test_unlink_memories_success(test_memory_service):
    """Test that unlink_memories removes bidirectional links"""
    user_id = uuid4()

    # Create two dissimilar memories to avoid auto-linking
    memory1_data = MemoryCreate(
        title="Guitar Practice Schedule",
        content="Practice scales and chords daily for 30 minutes",
        context="Musical hobby routine",
        keywords=["guitar", "music", "practice"],
        tags=["hobby", "music"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="SQL Query Optimization",
        content="Use indexes and avoid SELECT * for better query performance",
        context="Database performance tips",
        keywords=["sql", "database", "performance"],
        tags=["database", "optimization"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory

    # Link them
    await test_memory_service.link_memories(
        user_id=user_id,
        memory_id=memory1.id,
        related_ids=[memory2.id],
    )

    # Verify link exists
    updated_memory1 = await test_memory_service.get_memory(user_id, memory1.id)
    assert memory2.id in updated_memory1.linked_memory_ids

    # Unlink them
    success = await test_memory_service.unlink_memories(
        user_id=user_id,
        memory_id=memory1.id,
        target_id=memory2.id,
    )

    assert success is True

    # Verify link is removed from both sides
    final_memory1 = await test_memory_service.get_memory(user_id, memory1.id)
    final_memory2 = await test_memory_service.get_memory(user_id, memory2.id)

    assert memory2.id not in final_memory1.linked_memory_ids
    assert memory1.id not in final_memory2.linked_memory_ids


@pytest.mark.asyncio
async def test_unlink_memories_not_found(test_memory_service):
    """Test that unlink_memories returns False for non-existent link"""
    user_id = uuid4()

    # Create two memories with COMPLETELY different keywords to avoid auto-linking
    # (stub uses keyword overlap for similarity)
    memory1_data = MemoryCreate(
        title="Quantum Entanglement Research",
        content="Studying spooky action at a distance",
        context="Physics research notes",
        keywords=["quantum", "physics", "entanglement"],
        tags=["science"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory1_data)
    memory1 = write_result.memory

    memory2_data = MemoryCreate(
        title="Medieval Castle Architecture",
        content="Fortified structures from the middle ages",
        context="Historical architecture",
        keywords=["castle", "medieval", "architecture"],
        tags=["history"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory2_data)
    memory2 = write_result.memory

    # Verify they didn't auto-link (different keywords = no overlap)
    refreshed_m1 = await test_memory_service.get_memory(user_id, memory1.id)
    assert memory2.id not in refreshed_m1.linked_memory_ids, "Should not auto-link with different keywords"

    # Try to unlink non-existent link
    success = await test_memory_service.unlink_memories(
        user_id=user_id,
        memory_id=memory1.id,
        target_id=memory2.id,
    )

    assert success is False


# ============================================================================
# Provenance Tracking Tests (Issue #9)
# ============================================================================


@pytest.mark.asyncio
async def test_create_memory_with_provenance(test_memory_service):
    """Test creating memory with full provenance tracking fields"""
    user_id = uuid4()

    memory_data = MemoryCreate(
        title="AI-Generated Memory",
        content="Content extracted from codebase analysis",
        context="Automated knowledge extraction",
        keywords=["ai-generated", "code-analysis"],
        tags=["provenance-test"],
        importance=7,
        source_repo="scottrbk/forgetful",
        source_files=["src/main.py", "tests/test_main.py"],
        source_url="https://github.com/scottrbk/forgetful/blob/main/src/main.py",
        confidence=0.85,
        encoding_agent="claude-sonnet-4-20250514",
        encoding_version="0.1.0",
    )

    write_result = await test_memory_service.create_memory(
        user_id=user_id,
        memory_data=memory_data,
    )
    memory = write_result.memory

    assert memory is not None
    assert memory.source_repo == "scottrbk/forgetful"
    assert memory.source_files == ["src/main.py", "tests/test_main.py"]
    assert memory.source_url == "https://github.com/scottrbk/forgetful/blob/main/src/main.py"
    assert memory.confidence == 0.85
    assert memory.encoding_agent == "claude-sonnet-4-20250514"
    assert memory.encoding_version == "0.1.0"


@pytest.mark.asyncio
async def test_create_memory_without_provenance(test_memory_service):
    """Test that memories can still be created without provenance (backward compatibility)"""
    user_id = uuid4()

    memory_data = MemoryCreate(
        title="Manual Memory",
        content="Content entered by user",
        context="User-provided knowledge",
        keywords=["manual", "user"],
        tags=["no-provenance"],
        importance=7,
        # No provenance fields - should default to None
    )

    write_result = await test_memory_service.create_memory(
        user_id=user_id,
        memory_data=memory_data,
    )
    memory = write_result.memory

    assert memory is not None
    assert memory.source_repo is None
    assert memory.source_files is None
    assert memory.source_url is None
    assert memory.confidence is None
    assert memory.encoding_agent is None
    assert memory.encoding_version is None


@pytest.mark.asyncio
async def test_update_memory_add_provenance(test_memory_service):
    """Test adding provenance fields to an existing memory via update"""
    user_id = uuid4()

    # Create memory without provenance
    memory_data = MemoryCreate(
        title="Memory Without Provenance",
        content="Content without source tracking",
        context="Initial creation",
        keywords=["no-provenance"],
        tags=["test"],
        importance=7,
    )
    write_result = await test_memory_service.create_memory(user_id, memory_data)
    memory = write_result.memory

    assert memory.source_repo is None

    # Update to add provenance
    memory_update = MemoryUpdate(
        source_repo="owner/repo",
        source_files=["file1.py"],
        confidence=0.9,
        encoding_agent="manual-review",
    )

    updated_memory = await test_memory_service.update_memory(
        user_id=user_id,
        memory_id=memory.id,
        updated_memory=memory_update,
    )
    updated_memory = updated_memory.memory

    assert updated_memory.source_repo == "owner/repo"
    assert updated_memory.source_files == ["file1.py"]
    assert updated_memory.confidence == 0.9
    assert updated_memory.encoding_agent == "manual-review"
    # Other provenance fields should still be None
    assert updated_memory.source_url is None
    assert updated_memory.encoding_version is None


@pytest.mark.asyncio
async def test_update_memory_modify_provenance(test_memory_service):
    """Test modifying existing provenance fields"""
    user_id = uuid4()

    # Create memory with initial provenance
    memory_data = MemoryCreate(
        title="Memory With Provenance",
        content="Content with source tracking",
        context="Initial creation with provenance",
        keywords=["provenance"],
        tags=["test"],
        importance=7,
        confidence=0.5,
        encoding_agent="old-agent",
    )
    write_result = await test_memory_service.create_memory(user_id, memory_data)
    memory = write_result.memory

    assert memory.confidence == 0.5
    assert memory.encoding_agent == "old-agent"

    # Update provenance fields
    memory_update = MemoryUpdate(
        confidence=0.95,
        encoding_agent="verified-by-human",
    )

    updated_memory = await test_memory_service.update_memory(
        user_id=user_id,
        memory_id=memory.id,
        updated_memory=memory_update,
    )
    updated_memory = updated_memory.memory

    assert updated_memory.confidence == 0.95
    assert updated_memory.encoding_agent == "verified-by-human"


@pytest.mark.asyncio
async def test_provenance_fields_in_query_results(test_memory_service):
    """Test that provenance fields are included in query results"""
    user_id = uuid4()

    # Create memory with provenance
    memory_data = MemoryCreate(
        title="Provenance Query Test",
        content="Test content for query verification",
        context="Testing provenance in search results",
        keywords=["provenance", "query", "test"],
        tags=["test"],
        importance=8,
        source_repo="test/repo",
        confidence=0.75,
        encoding_agent="test-agent",
    )
    await test_memory_service.create_memory(user_id, memory_data)

    # Query for the memory
    query_request = MemoryQueryRequest(
        query="provenance query test",
        query_context="testing provenance fields in results",
        k=5,
        include_links=False,
    )

    result = await test_memory_service.query_memory(user_id, query_request)

    assert len(result.primary_memories) >= 1
    found_memory = next(
        (m for m in result.primary_memories if m.title == "Provenance Query Test"),
        None,
    )
    assert found_memory is not None
    assert found_memory.source_repo == "test/repo"
    assert found_memory.confidence == 0.75
    assert found_memory.encoding_agent == "test-agent"


@pytest.mark.asyncio
async def test_confidence_validation(test_memory_service):
    """Test that confidence score is validated between 0.0 and 1.0"""
    user_id = uuid4()

    # Valid confidence at boundaries
    memory_data_low = MemoryCreate(
        title="Low Confidence Memory",
        content="Very uncertain content",
        context="Testing low confidence",
        keywords=["low"],
        tags=["test"],
        importance=5,
        confidence=0.0,  # Minimum valid
    )
    write_result = await test_memory_service.create_memory(user_id, memory_data_low)
    memory_low = write_result.memory
    assert memory_low.confidence == 0.0

    memory_data_high = MemoryCreate(
        title="High Confidence Memory",
        content="Very certain content",
        context="Testing high confidence",
        keywords=["high"],
        tags=["test"],
        importance=9,
        confidence=1.0,  # Maximum valid
    )
    write_result = await test_memory_service.create_memory(user_id, memory_data_high)
    memory_high = write_result.memory
    assert memory_high.confidence == 1.0


@pytest.mark.asyncio
async def test_source_files_empty_string_cleaning(test_memory_service):
    """Test that empty strings are cleaned from source_files list"""
    user_id = uuid4()

    memory_data = MemoryCreate(
        title="Source Files Cleaning Test",
        content="Testing source files validation",
        context="Validation test",
        keywords=["validation"],
        tags=["test"],
        importance=7,
        source_files=["file1.py", "", "  ", "file2.py", "   file3.py   "],
    )

    write_result = await test_memory_service.create_memory(user_id, memory_data)
    memory = write_result.memory

    # Empty strings and whitespace-only strings should be removed
    # Strings with content should be trimmed
    assert memory.source_files == ["file1.py", "file2.py", "file3.py"]


# ============================================================================
# Activity Event Emission Tests (get_memory READ events)
# ============================================================================


@pytest.mark.asyncio
async def test_get_memory_emits_read_event_when_tracking_enabled(
    test_memory_service_with_event_bus,
):
    """get_memory() emits READ event when ACTIVITY_TRACK_READS=True."""
    service, event_bus = test_memory_service_with_event_bus
    user_id = uuid4()

    # Create a memory first
    memory_data = MemoryCreate(
        title="Test Memory",
        content="Content for testing read events",
        context="Context",
        keywords=["test"],
        tags=["test"],
        importance=7,
    )
    write_result = await service.create_memory(user_id, memory_data)
    memory = write_result.memory
    event_bus.collected_events.clear()  # Clear creation event

    # Read the memory with tracking enabled
    with patch.object(settings, "ACTIVITY_TRACK_READS", True):
        result = await service.get_memory(user_id, memory.id)

    assert result is not None
    assert len(event_bus.collected_events) == 1
    event = event_bus.collected_events[0]
    assert event.entity_type == EntityType.MEMORY
    assert event.entity_id == memory.id
    assert event.action == ActionType.READ


@pytest.mark.asyncio
async def test_get_memory_no_event_when_tracking_disabled(
    test_memory_service_with_event_bus,
):
    """get_memory() does not emit event when ACTIVITY_TRACK_READS=False."""
    service, event_bus = test_memory_service_with_event_bus
    user_id = uuid4()

    # Create a memory first
    memory_data = MemoryCreate(
        title="Test Memory",
        content="Content",
        context="Context",
        keywords=["test"],
        tags=["test"],
        importance=7,
    )
    write_result = await service.create_memory(user_id, memory_data)
    memory = write_result.memory
    event_bus.collected_events.clear()

    # Read with tracking disabled (default)
    with patch.object(settings, "ACTIVITY_TRACK_READS", False):
        result = await service.get_memory(user_id, memory.id)

    assert result is not None
    assert len(event_bus.collected_events) == 0


@pytest.mark.asyncio
async def test_get_memory_no_event_when_memory_not_found(
    test_memory_service_with_event_bus,
):
    """get_memory() does not emit event when memory doesn't exist."""
    service, event_bus = test_memory_service_with_event_bus
    user_id = uuid4()
    event_bus.collected_events.clear()

    with patch.object(settings, "ACTIVITY_TRACK_READS", True):
        result = await service.get_memory(user_id, 99999)  # Non-existent

    assert result is None
    assert len(event_bus.collected_events) == 0


@pytest.mark.asyncio
async def test_query_memory_preserves_search_ranking_over_importance(
    test_memory_service,
):
    """Primary search results and scores keep search/rerank order, not importance."""
    from app.models.memory_models import MemoryScore

    user_id = uuid4()
    created = {}
    for label, importance in (("low", 3), ("mid", 6), ("high", 9)):
        write_result = await test_memory_service.create_memory(
            user_id,
            MemoryCreate(
                title=f"Rank test {label}",
                content=f"Content for {label} importance memory",
                context="Testing rerank order preservation",
                keywords=[label],
                tags=["ranking"],
                importance=importance,
            ),
        )
        created[label] = write_result.memory

    ranked = [
        (created["low"], MemoryScore(memory_id=created["low"].id, similarity=0.6, rerank_score=0.95)),
        (created["mid"], MemoryScore(memory_id=created["mid"].id, similarity=0.7, rerank_score=0.70)),
        (created["high"], MemoryScore(memory_id=created["high"].id, similarity=0.8, rerank_score=0.40)),
    ]

    async def fake_search_scored(**_kwargs):
        return ranked

    with patch.object(
        test_memory_service.memory_repo,
        "search_scored",
        side_effect=fake_search_scored,
    ):
        result = await test_memory_service.query_memory(
            user_id,
            MemoryQueryRequest(
                query="rank test low",
                query_context="rerank order test",
                k=3,
                include_links=False,
            ),
        )

    expected_ids = [created["low"].id, created["mid"].id, created["high"].id]
    assert [m.id for m in result.primary_memories] == expected_ids
    assert [s.memory_id for s in result.scores] == expected_ids


@pytest.mark.asyncio
async def test_query_memory_truncation_keeps_top_ranked_primaries(
    test_memory_service,
):
    """Count and token truncation drop lower-ranked primaries, not lower-importance ones."""
    from app.models.memory_models import MemoryScore

    user_id = uuid4()
    created = {}
    for label, importance in (("low", 2), ("mid", 5), ("high", 10)):
        write_result = await test_memory_service.create_memory(
            user_id,
            MemoryCreate(
                title=f"Trunc {label}",
                content=f"Distinct body words for truncation test {label} memory entry",
                context="Testing truncation ranking order",
                keywords=[label],
                tags=["ranking"],
                importance=importance,
            ),
        )
        created[label] = write_result.memory

    ranked = [
        (created["low"], MemoryScore(memory_id=created["low"].id, similarity=0.9, rerank_score=0.95)),
        (created["mid"], MemoryScore(memory_id=created["mid"].id, similarity=0.7, rerank_score=0.60)),
        (created["high"], MemoryScore(memory_id=created["high"].id, similarity=0.5, rerank_score=0.20)),
    ]

    async def fake_search_scored(**_kwargs):
        return ranked

    with (
        patch.object(
            test_memory_service.memory_repo,
            "search_scored",
            side_effect=fake_search_scored,
        ),
        patch.object(settings, "MEMORY_MAX_MEMORIES", 2),
    ):
        count_limited = await test_memory_service.query_memory(
            user_id,
            MemoryQueryRequest(
                query="trunc low",
                query_context="count truncation test",
                k=3,
                include_links=False,
            ),
        )

    assert [m.id for m in count_limited.primary_memories] == [
        created["low"].id,
        created["mid"].id,
    ]

    first_tokens = test_memory_service._count_memory_tokens(created["low"])
    with (
        patch.object(
            test_memory_service.memory_repo,
            "search_scored",
            side_effect=fake_search_scored,
        ),
        patch.object(settings, "MEMORY_TOKEN_BUDGET", first_tokens),
    ):
        token_limited = await test_memory_service.query_memory(
            user_id,
            MemoryQueryRequest(
                query="trunc low",
                query_context="token truncation test",
                k=3,
                include_links=False,
            ),
        )

    assert [m.id for m in token_limited.primary_memories] == [created["low"].id]
    assert token_limited.truncated is True


@pytest.mark.asyncio
async def test_truncate_memories_by_budget_defaults_to_importance_for_linked(
    test_memory_service,
):
    """Default truncate_memories_by_budget still prioritises importance (used for linked memories)."""
    user_id = uuid4()
    low = (
        await test_memory_service.create_memory(
            user_id,
            MemoryCreate(
                title="Linked low",
                content="Content low",
                context="Context",
                keywords=["a"],
                tags=["linked"],
                importance=2,
            ),
        )
    ).memory
    high = (
        await test_memory_service.create_memory(
            user_id,
            MemoryCreate(
                title="Linked high",
                content="Content high",
                context="Context",
                keywords=["b"],
                tags=["linked"],
                importance=9,
            ),
        )
    ).memory

    kept, _, _ = await test_memory_service.truncate_memories_by_budget(
        memories=[low, high],
        max_tokens=1000,
        max_count=1,
    )
    assert [m.id for m in kept] == [high.id]


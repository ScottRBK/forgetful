"""Integration tests for strict_project_filter on linked memories (in-memory stubs)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.models.memory_models import MemoryCreate, MemoryQueryRequest, MemoryQueryResult
from app.routes.mcp.tool_adapters import MemoryToolAdapters

PROJECT_A = 101
PROJECT_B = 102


async def _seed_cross_project_linked_memories(service, user_id):
    """Primary in A linked to one neighbor in B and one in A (no auto-link overlap)."""
    primary_data = MemoryCreate(
        title="Strict filter primary",
        content="Primary memory in project A for strict_project_filter tests",
        context="Integration test fixture",
        keywords=["strict-filter-primary-unique"],
        tags=["strict-filter"],
        importance=10,
        project_ids=[PROJECT_A],
    )
    primary = (await service.create_memory(user_id, primary_data)).memory

    linked_b_data = MemoryCreate(
        title="Strict filter linked project B",
        content="Linked neighbor residing only in project B",
        context="Integration test fixture",
        keywords=["strict-filter-linked-b-unique"],
        tags=["strict-filter"],
        importance=8,
        project_ids=[PROJECT_B],
    )
    linked_b = (await service.create_memory(user_id, linked_b_data)).memory

    linked_a_data = MemoryCreate(
        title="Strict filter linked project A",
        content="Linked neighbor also in project A",
        context="Integration test fixture",
        keywords=["strict-filter-linked-a-unique"],
        tags=["strict-filter"],
        importance=7,
        project_ids=[PROJECT_A],
    )
    linked_a = (await service.create_memory(user_id, linked_a_data)).memory

    await service.link_memories(
        user_id=user_id,
        memory_id=primary.id,
        related_ids=[linked_b.id, linked_a.id],
    )
    return primary, linked_a, linked_b


def _linked_ids(result):
    return {lm.memory.id for lm in result.linked_memories}


def _all_memory_ids(result):
    return {m.id for m in result.primary_memories} | _linked_ids(result)


@pytest.mark.asyncio
async def test_strict_project_filter_true_excludes_cross_project_links(test_memory_service):
    """strict_project_filter=True keeps linked neighbors in project A only."""
    user_id = uuid4()
    primary, linked_a, linked_b = await _seed_cross_project_linked_memories(
        test_memory_service, user_id,
    )

    result = await test_memory_service.query_memory(
        user_id,
        MemoryQueryRequest(
            query="strict filter",
            query_context="strict_project_filter integration test",
            k=5,
            project_ids=[PROJECT_A],
            strict_project_filter=True,
            include_links=True,
            max_links_per_primary=5,
        ),
    )

    assert any(m.id == primary.id for m in result.primary_memories)
    all_ids = _all_memory_ids(result)
    assert linked_a.id in all_ids
    assert linked_b.id not in all_ids


@pytest.mark.asyncio
async def test_strict_project_filter_false_includes_cross_project_links(test_memory_service):
    """Default strict_project_filter=False allows linked memories from any project."""
    user_id = uuid4()
    primary, linked_a, linked_b = await _seed_cross_project_linked_memories(
        test_memory_service, user_id,
    )

    result = await test_memory_service.query_memory(
        user_id,
        MemoryQueryRequest(
            query="strict filter",
            query_context="strict_project_filter integration test",
            k=5,
            project_ids=[PROJECT_A],
            strict_project_filter=False,
            include_links=True,
            max_links_per_primary=5,
        ),
    )

    assert any(m.id == primary.id for m in result.primary_memories)
    all_ids = _all_memory_ids(result)
    assert linked_a.id in all_ids
    assert linked_b.id in all_ids


@pytest.mark.asyncio
async def test_strict_project_filter_true_without_project_ids_matches_global_query(
    test_memory_service,
):
    """strict_project_filter=True with no project_ids does not error (global query)."""
    user_id = uuid4()
    primary, linked_a, linked_b = await _seed_cross_project_linked_memories(
        test_memory_service, user_id,
    )

    for project_ids in (None, []):
        result = await test_memory_service.query_memory(
            user_id,
            MemoryQueryRequest(
                query="strict filter",
                query_context="strict_project_filter integration test",
                k=10,
                project_ids=project_ids,
                strict_project_filter=True,
                include_links=True,
                max_links_per_primary=5,
            ),
        )

        all_ids = _all_memory_ids(result)
        assert primary.id in all_ids
        assert linked_a.id in all_ids
        assert linked_b.id in all_ids


@pytest.mark.asyncio
async def test_strict_project_filter_true_with_links_disabled_returns_no_linked(
    test_memory_service,
):
    """include_links off or max_links_per_primary=0 yields no linked memories."""
    user_id = uuid4()
    primary, linked_a, _linked_b = await _seed_cross_project_linked_memories(
        test_memory_service, user_id,
    )

    no_include_links = MemoryQueryRequest(
        query="strict filter",
        query_context="strict_project_filter integration test",
        k=5,
        project_ids=[PROJECT_A],
        strict_project_filter=True,
        include_links=0,
        max_links_per_primary=5,
    )
    result_off = await test_memory_service.query_memory(user_id, no_include_links)

    zero_max_links = MemoryQueryRequest(
        query="strict filter",
        query_context="strict_project_filter integration test",
        k=5,
        project_ids=[PROJECT_A],
        strict_project_filter=True,
        include_links=True,
        max_links_per_primary=0,
    )
    result_zero = await test_memory_service.query_memory(user_id, zero_max_links)

    for result in (result_off, result_zero):
        assert any(m.id == primary.id for m in result.primary_memories)
        assert result.linked_memories == []
        assert linked_a.id not in _linked_ids(result)


@pytest.mark.asyncio
async def test_strict_project_filter_true_includes_shared_project_membership(
    test_memory_service,
):
    """Linked memory tagged with both A and B is kept when filtering links to project A."""
    user_id = uuid4()
    primary_data = MemoryCreate(
        title="Shared membership primary",
        content="Primary in project A",
        context="Integration test fixture",
        keywords=["shared-membership-primary"],
        tags=["strict-filter"],
        importance=10,
        project_ids=[PROJECT_A],
    )
    primary = (await test_memory_service.create_memory(user_id, primary_data)).memory

    shared_data = MemoryCreate(
        title="Shared membership linked",
        content="Linked memory in both projects",
        context="Integration test fixture",
        keywords=["shared-membership-linked"],
        tags=["strict-filter"],
        importance=8,
        project_ids=[PROJECT_A, PROJECT_B],
    )
    shared = (await test_memory_service.create_memory(user_id, shared_data)).memory

    await test_memory_service.link_memories(
        user_id=user_id,
        memory_id=primary.id,
        related_ids=[shared.id],
    )

    result = await test_memory_service.query_memory(
        user_id,
        MemoryQueryRequest(
            query="shared membership",
            query_context="strict_project_filter integration test",
            k=5,
            project_ids=[PROJECT_A],
            strict_project_filter=True,
            include_links=True,
            max_links_per_primary=5,
        ),
    )

    assert shared.id in _all_memory_ids(result)


@pytest.mark.asyncio
async def test_mcp_adapter_passes_strict_project_filter_to_query_request(test_memory_service):
    """MemoryToolAdapters forwards strict_project_filter into MemoryQueryRequest unchanged."""
    adapters = MemoryToolAdapters(
        memory_service=test_memory_service,
        user_service=MagicMock(),
        re_embedding_service=MagicMock(),
    )
    captured: dict[str, bool] = {}

    async def capture_query(user_id, memory_query):
        captured["strict_project_filter"] = memory_query.strict_project_filter
        return MemoryQueryResult(
            query=memory_query.query,
            primary_memories=[],
            linked_memories=[],
            scores=[],
            total_count=0,
            token_count=0,
            truncated=False,
        )

    user_id = uuid4()
    with patch.object(test_memory_service, "query_memory", side_effect=capture_query):
        with patch(
            "app.routes.mcp.tool_adapters.get_user_from_auth",
            new_callable=AsyncMock,
        ) as mock_auth:
            mock_auth.return_value = SimpleNamespace(id=user_id)
            await adapters.query_memory(
                query="adapter passthrough",
                query_context="verify strict_project_filter wiring",
                ctx=MagicMock(),
                strict_project_filter=True,
            )

    assert captured["strict_project_filter"] is True
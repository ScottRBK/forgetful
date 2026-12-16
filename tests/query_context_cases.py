"""Search-context contracts shared by the SQLite and PostgreSQL suites.

`query_context` is required for agents and optional on REST. An agent that supplies it
must see exactly the rerank query it has always seen, and one that omits it or sends
blanks must be told so; a REST caller with no reason to give must still get a search.
"""

import pytest
from fastmcp.exceptions import ToolError

CORPUS = [
    {
        "title": "SQLAlchemy pool_size and max_overflow",
        "content": (
            "QueuePool keeps pool_size connections open and allows max_overflow extra "
            "before raising TimeoutError."
        ),
        "context": "Python connection pool exhaustion symptoms",
        "keywords": ["sqlalchemy", "pool", "exhaustion"],
        "tags": ["database"],
        "importance": 8,
    },
    {
        "title": "Redis cache invalidation on profile write",
        "content": (
            "The profile cache is keyed by user id and invalidated by a delete on the "
            "write path, then repopulated on the next read."
        ),
        "context": "Invalidation contract for the profile cache",
        "keywords": ["redis", "cache", "invalidation"],
        "tags": ["caching"],
        "importance": 8,
    },
    {
        "title": "Webhook retries need exponential backoff",
        "content": (
            "Retrying immediately after a failure amplifies load on a struggling "
            "receiver. Backoff with jitter spreads the retries."
        ),
        "context": "Retry policy for outbound delivery",
        "keywords": ["webhook", "backoff", "retry"],
        "tags": ["reliability"],
        "importance": 8,
    },
]


class RecordingReranker:
    """Rerank adapter that records the query it is asked to score against."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        self.queries.append(query)
        return [(index, float(len(documents) - index)) for index in range(len(documents))]


async def seed_corpus(http_client) -> list[int]:
    ids = []
    for memory in CORPUS:
        response = await http_client.post("/api/v1/memories", json=memory)
        assert response.status_code in (200, 201), response.text
        ids.append(response.json()["id"])
    return ids


class QueryContextCases:
    """Tests run once per backend; fixtures come from the backend's conftest."""

    async def test_rest_search_without_query_context(self, http_client):
        """A search box that has no reason to give still gets a ranking."""
        seeded = await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={"query": "connection pool exhaustion", "k": 2},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["query"] == "connection pool exhaustion"
        assert body["primary_memories"]
        assert {memory["id"] for memory in body["primary_memories"]} <= set(seeded)
        assert len(body["scores"]) == len(body["primary_memories"])

    async def test_rest_search_accepts_blank_query_context(self, http_client):
        """An empty form field is not a reason either, and must not be rejected."""
        await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={"query": "cache invalidation", "query_context": "", "k": 2},
        )

        assert response.status_code == 200, response.text
        assert response.json()["primary_memories"]

    async def test_supplied_query_context_shapes_rerank_query_as_before(
        self, http_client, recording_reranker,
    ):
        """An agent that supplies context sees the same rerank query as before."""
        await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={
                "query": "retry policy",
                "query_context": "Debugging flaky webhook deliveries",
                "k": 2,
            },
        )

        assert response.status_code == 200, response.text
        assert response.json()["scores"][0]["rerank_score"] is not None
        assert recording_reranker.queries == [
            "query: retry policy, context: Debugging flaky webhook deliveries",
        ]

    async def test_omitted_query_context_reranks_the_bare_query(
        self, http_client, recording_reranker,
    ):
        """The omitted case is the pre-existing no-context branch, not a new one."""
        await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={"query": "retry policy", "k": 2},
        )

        assert response.status_code == 200, response.text
        assert response.json()["scores"][0]["rerank_score"] is not None
        assert recording_reranker.queries == ["retry policy"]

    async def test_mcp_query_memory_without_query_context(self, mcp_client):
        """Agents must give a reason, so the MCP tool rejects a search without one."""
        for memory in CORPUS:
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {"tool_name": "create_memory", "arguments": memory},
            )

        with pytest.raises(
            ToolError,
            match="VALIDATION_ERROR: query_context must explain why the search is being performed",
        ):
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {
                    "tool_name": "query_memory",
                    "arguments": {"query": "cache invalidation", "k": 2, "include_links": False},
                },
            )

    async def test_mcp_query_memory_with_query_context(
        self, mcp_client, recording_reranker,
    ):
        """Existing agent callers are untouched: same arguments, same rerank query."""
        for memory in CORPUS:
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {"tool_name": "create_memory", "arguments": memory},
            )

        result = await mcp_client.call_tool(
            "execute_forgetful_tool",
            {
                "tool_name": "query_memory",
                "arguments": {
                    "query": "retry policy",
                    "query_context": "Hardening outbound webhook delivery",
                    "k": 2,
                    "include_links": False,
                },
            },
        )

        assert result.data is not None
        assert recording_reranker.queries == [
            "query: retry policy, context: Hardening outbound webhook delivery",
        ]

    async def test_whitespace_only_context_reranks_the_bare_query(
        self, http_client, recording_reranker,
    ):
        """A context of spaces says nothing, so it must not reach the reranker."""
        await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={"query": "retry policy", "query_context": "   \t\n ", "k": 2},
        )

        assert response.status_code == 200, response.text
        assert recording_reranker.queries == ["retry policy"]

    async def test_whitespace_only_context_via_mcp_is_rejected(
        self, mcp_client, recording_reranker,
    ):
        """A blank value says nothing, and over MCP that is an error rather than a skip."""
        for memory in CORPUS:
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {"tool_name": "create_memory", "arguments": memory},
            )

        with pytest.raises(ToolError, match="VALIDATION_ERROR: query_context"):
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {
                    "tool_name": "query_memory",
                    "arguments": {
                        "query": "retry policy",
                        "query_context": "   \t\n ",
                        "k": 2,
                        "include_links": False,
                    },
                },
            )

        assert recording_reranker.queries == []

    async def test_mcp_query_memory_without_a_reason_fails_one_way_for_every_blank_form(
        self, mcp_client, recording_reranker,
    ):
        """Absent, null, whitespace and a non-string are one failure with one message.

        execute_forgetful_tool passes arguments without annotation checks, so each
        of these forms reaches the adapter guard itself. None of them may surface
        as a missing-argument or attribute error, and none may run a search.
        """
        for memory in CORPUS:
            await mcp_client.call_tool(
                "execute_forgetful_tool",
                {"tool_name": "create_memory", "arguments": memory},
            )

        base_arguments = {
            "query": "cache invalidation",
            "k": 2,
            "include_links": False,
        }
        cases = [
            ("absent", base_arguments),
            ("null", {**base_arguments, "query_context": None}),
            ("whitespace", {**base_arguments, "query_context": "   \t\n "}),
            ("number", {**base_arguments, "query_context": 42}),
        ]
        for label, arguments in cases:
            with pytest.raises(ToolError) as excinfo:
                await mcp_client.call_tool(
                    "execute_forgetful_tool",
                    {"tool_name": "query_memory", "arguments": arguments},
                )
            assert str(excinfo.value) == (
                "VALIDATION_ERROR: query_context must explain why the search is being performed"
            ), label

        assert recording_reranker.queries == []

    async def test_supplied_context_loses_surrounding_whitespace(
        self, http_client, recording_reranker,
    ):
        """A padded but real context still reaches the reranker, without the padding."""
        await seed_corpus(http_client)

        response = await http_client.post(
            "/api/v1/memories/search",
            json={
                "query": "retry policy",
                "query_context": "  Debugging flaky webhook deliveries  ",
                "k": 2,
            },
        )

        assert response.status_code == 200, response.text
        assert recording_reranker.queries == [
            "query: retry policy, context: Debugging flaky webhook deliveries",
        ]

"""The REST write gate, exercised unchanged on SQLite and PostgreSQL.

`REST_WRITES_ENABLED` ships true. REST writes are refused while it is false, before the
handler reads a body or touches a service. MCP is deliberately exempt, and these tests
pin that exemption so it cannot be mistaken for a bug.

The route-coverage test walks the app's own route table rather than a hand-written list,
so a new write route that forgets the guard fails here.
"""

import re

import pytest

from app.config.settings import settings

READ_POSTS = {
    # POST is the verb, but each of these reads: two searches and an export.
    "/api/v1/memories/search",
    "/api/v1/entities/search",
    "/api/v1/skills/{skill_id}/bundle/export",
}

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# The MCP transport endpoint itself. It is deliberately exempt from the gate (see
# app/routes/api/write_guard.py), so the walk must not demand a refusal from it.
# Every other write route, under /api/ or not, must refuse while writes are off.
EXEMPT_PATHS = {"/mcp"}


def write_routes(routes):
    found = []
    for route in routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        # No /api/ prefix skip: a mutating custom_route registered outside /api/
        # has to refuse too. Today the only non-API routes in the table are the
        # GET /health and GET /.well-known endpoints, which carry no write method,
        # and the exempt MCP transport above.
        if path in READ_POSTS or path in EXEMPT_PATHS:
            continue
        for method in methods & WRITE_METHODS:
            found.append((method, path))
    return sorted(found)


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


class TestWriteGate:
    async def test_every_rest_write_route_is_refused(
        self, http_client, registered_routes, monkeypatch,
    ):
        """Every mutating route in the table refuses, not just the sampled ones."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
        routes = write_routes(registered_routes)
        # The inventory guard: if routes stop being discovered, fail rather than pass.
        assert len(routes) >= 50, routes

        refused = []
        for method, path in routes:
            response = await http_client.request(method, concrete(path), json={})
            refused.append((method, path, response.status_code, response.text[:80]))

        not_refused = [row for row in refused if row[2] != 403]
        assert not not_refused, not_refused

    async def test_refusal_states_the_reason(self, http_client, monkeypatch):
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

        response = await http_client.post("/api/v1/memories", json={
            "title": "Should not exist",
            "content": "A refused write must not reach the service",
            "context": "Write gate",
            "keywords": ["gate"],
            "tags": ["gate"],
            "importance": 5,
        })

        assert response.status_code == 403
        assert response.json() == {"error": "Writes are disabled on this instance"}

    async def test_refused_write_leaves_no_row(self, http_client, monkeypatch):
        """No partial write, because the refusal precedes the handler entirely."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
        before = await http_client.get("/api/v1/memories")
        assert before.status_code == 200
        assert before.json()["total"] == 0

        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
        refused = await http_client.post("/api/v1/memories", json={
            "title": "Refused",
            "content": "Content",
            "context": "Write gate",
            "keywords": ["gate"],
            "tags": ["gate"],
            "importance": 5,
        })
        assert refused.status_code == 403

        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
        after = await http_client.get("/api/v1/memories")
        assert after.status_code == 200
        assert after.json()["total"] == 0

    async def test_reads_stay_available_with_rest_writes_disabled(self, http_client, monkeypatch):
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

        for path in ("/api/v1/memories", "/api/v1/projects", "/.well-known"):
            response = await http_client.get(path)
            assert response.status_code == 200, (path, response.text)

    async def test_rest_writes_work_when_enabled(self, http_client, monkeypatch):
        """The control: the same request succeeds once the operator opts in."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)

        response = await http_client.post("/api/v1/memories", json={
            "title": "Allowed",
            "content": "Content",
            "context": "Write gate",
            "keywords": ["gate"],
            "tags": ["gate"],
            "importance": 5,
        })

        assert response.status_code == 201, response.text

    async def test_mcp_write_is_exempt(self, mcp_client, monkeypatch):
        """Agents are the operator's tooling: the gate must not reach them."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

        created = await mcp_client.call_tool(
            "execute_forgetful_tool",
            {
                "tool_name": "create_memory",
                "arguments": {
                    "title": "Created by an agent",
                    "content": "MCP is exempt from the REST write gate",
                    "context": "Write gate exemption",
                    "keywords": ["gate"],
                    "tags": ["gate"],
                    "importance": 5,
                },
            },
        )

        assert created.data is not None
        assert created.data["title"] == "Created by an agent"

    async def test_mcp_lifecycle_write_is_exempt(self, mcp_client, http_client, monkeypatch):
        """The exemption covers every MCP write, not only create."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

        created = await mcp_client.call_tool(
            "execute_forgetful_tool",
            {
                "tool_name": "create_memory",
                "arguments": {
                    "title": "Obsolete me",
                    "content": "An agent will obsolete this",
                    "context": "Write gate exemption",
                    "keywords": ["gate"],
                    "tags": ["gate"],
                    "importance": 5,
                },
            },
        )
        memory_id = created.data["id"]

        obsoleted = await mcp_client.call_tool(
            "execute_forgetful_tool",
            {
                "tool_name": "mark_memory_obsolete",
                "arguments": {"memory_id": memory_id, "reason": "exemption check"},
            },
        )
        assert obsoleted.data is not None

        stored = await http_client.get(f"/api/v1/memories/{memory_id}")
        assert stored.status_code == 200
        assert stored.json()["is_obsolete"] is True


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/memories"),
        ("PUT", "/api/v1/memories/1"),
        ("DELETE", "/api/v1/memories/1"),
        ("POST", "/api/v1/memories/1/links"),
        ("POST", "/api/v1/tasks"),
        ("PUT", "/api/v1/tasks/1"),
        ("POST", "/api/v1/skills"),
        ("POST", "/api/v1/documents"),
        ("DELETE", "/api/v1/files/1"),
        ("POST", "/api/v1/projects"),
        ("POST", "/api/v1/sessions"),
        ("PUT", "/api/v1/sessions/1"),
        ("DELETE", "/api/v1/sessions/1"),
        ("POST", "/api/v1/sessions/1/records"),
    ],
)
async def test_representative_routes_refuse(method, path, http_client, monkeypatch):
    """One case per resource, in addition to the table walk above."""
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

    response = await http_client.request(method, path, json={})

    assert response.status_code == 403, (method, path, response.text)


async def test_session_writes_refused_and_reads_available(
    http_client, registered_routes, monkeypatch,
):
    """Session mutation counts as a write: the four session writes refuse while reads stay."""
    paths = {path for _, path in write_routes(registered_routes)}
    assert "/api/v1/sessions" in paths
    assert "/api/v1/sessions/{session_id}" in paths
    assert "/api/v1/sessions/{session_id}/records" in paths

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
    created = await http_client.post("/api/v1/sessions", json={
        "source": {"namespace": "write-gate", "agent_name": "gate-test"},
        "info": {"sessionId": "write-gate-1", "cwd": "/workspace"},
    })
    assert created.status_code in (200, 201), created.text[:300]
    sid = created.json()["id"]

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
    refused_body = {"error": "Writes are disabled on this instance"}
    # The four session writes: create, update, delete and append-records.
    # Nonexistent ids must still refuse with 403, proving the gate runs before
    # authentication, scope handling and the existence check.
    for method, path in [
        ("POST", "/api/v1/sessions"),
        ("PUT", f"/api/v1/sessions/{sid}"),
        ("DELETE", f"/api/v1/sessions/{sid}"),
        ("POST", f"/api/v1/sessions/{sid}/records"),
        ("PUT", "/api/v1/sessions/2147483647"),
        ("DELETE", "/api/v1/sessions/2147483647"),
        ("POST", "/api/v1/sessions/2147483647/records"),
    ]:
        response = await http_client.request(method, path, json={})
        assert response.status_code == 403, (method, path, response.text[:300])
        assert response.json() == refused_body, (method, path, response.text[:300])

    for path in (
        "/api/v1/sessions",
        f"/api/v1/sessions/{sid}",
        f"/api/v1/sessions/{sid}/records",
        f"/api/v1/sessions/{sid}/turns",
    ):
        response = await http_client.get(path)
        assert response.status_code == 200, (path, response.text[:300])

"""Regression tests proving every protected REST route enforces token scopes (#308)."""

import ast
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from httpx import ASGITransport, AsyncClient

from app.config.settings import settings
from app.middleware.auth import TokenCache
from app.routes.api import (
    activity,
    code_artifacts,
    documents,
    entities,
    files,
    graph,
    memories,
    plans,
    projects,
    sessions,
    skills,
    tasks,
)

API_DIR = Path(__file__).resolve().parents[2] / "app" / "routes" / "api"
PUBLIC_API_MODULES = {"auth.py", "capabilities.py", "health.py"}

TOKENS = {
    "read-all": {
        "client_id": "test",
        "sub": "user-read-all",
        "scope": "read",
    },
    "write-all": {
        "client_id": "test",
        "sub": "user-write-all",
        "scope": "write",
    },
    "write-memories": {
        "client_id": "test",
        "sub": "user-write-memories",
        "scope": "write:memories",
    },
    "read-memories": {
        "client_id": "test",
        "sub": "user-read-memories",
        "scope": "read:memories",
    },
    "write-sessions": {
        "client_id": "test",
        "sub": "user-write-sessions",
        "scope": "write:sessions",
    },
    "wildcard": {
        "client_id": "test",
        "sub": "user-wildcard",
        "scope": "*",
    },
    "unrecognised": {
        "client_id": "test",
        "sub": "user-unrecognised",
        "scope": "openid",
    },
    "no-scope": {
        "client_id": "test",
        "sub": "user-no-scope",
    },
}

# Routes mapped to concrete probe URLs with expected required_scope behavior.
# Every tuple is (method, url, scope_category, action).
PROTECTED_PROBES = [
    # activity (cross-resource read)
    ("GET", "/api/v1/activity", None, "read"),
    ("GET", "/api/v1/activity/memory/1", None, "read"),
    ("GET", "/api/v1/activity/stream", None, "read"),
    # graph (cross-resource read)
    ("GET", "/api/v1/graph", None, "read"),
    ("GET", "/api/v1/graph/memory/1", None, "read"),
    ("GET", "/api/v1/graph/subgraph?node_id=memory_1", None, "read"),
    # memories
    ("GET", "/api/v1/memories", "memories", "read"),
    ("GET", "/api/v1/memories/resolve?q=x", "memories", "read"),
    ("GET", "/api/v1/memories/1", "memories", "read"),
    ("GET", "/api/v1/memories/1/links", "memories", "read"),
    ("POST", "/api/v1/memories/search", "memories", "read"),
    ("POST", "/api/v1/memories", "memories", "write"),
    ("PUT", "/api/v1/memories/1", "memories", "write"),
    ("DELETE", "/api/v1/memories/1", "memories", "write"),
    ("POST", "/api/v1/memories/1/restore", "memories", "write"),
    ("POST", "/api/v1/memories/1/links", "memories", "write"),
    ("DELETE", "/api/v1/memories/1/links/2", "memories", "write"),
    # projects
    ("GET", "/api/v1/projects", "projects", "read"),
    ("POST", "/api/v1/projects", "projects", "write"),
    ("PUT", "/api/v1/projects/1", "projects", "write"),
    ("DELETE", "/api/v1/projects/1", "projects", "write"),
    # entities
    ("GET", "/api/v1/entities", "entities", "read"),
    ("POST", "/api/v1/entities/search", "entities", "read"),
    ("POST", "/api/v1/entities", "entities", "write"),
    ("PUT", "/api/v1/entities/1", "entities", "write"),
    ("DELETE", "/api/v1/entities/1", "entities", "write"),
    # documents
    ("GET", "/api/v1/documents", "documents", "read"),
    ("POST", "/api/v1/documents", "documents", "write"),
    ("DELETE", "/api/v1/documents/1", "documents", "write"),
    # code_artifacts
    ("GET", "/api/v1/code-artifacts", "code_artifacts", "read"),
    ("POST", "/api/v1/code-artifacts", "code_artifacts", "write"),
    ("DELETE", "/api/v1/code-artifacts/1", "code_artifacts", "write"),
    # files
    ("GET", "/api/v1/files", "files", "read"),
    ("POST", "/api/v1/files", "files", "write"),
    ("DELETE", "/api/v1/files/1", "files", "write"),
    # plans
    ("GET", "/api/v1/plans", "plans", "read"),
    ("POST", "/api/v1/plans", "plans", "write"),
    ("DELETE", "/api/v1/plans/1", "plans", "write"),
    # tasks
    ("GET", "/api/v1/tasks", "tasks", "read"),
    ("POST", "/api/v1/tasks", "tasks", "write"),
    ("POST", "/api/v1/tasks/1/claim", "tasks", "write"),
    ("POST", "/api/v1/tasks/1/transition", "tasks", "write"),
    ("POST", "/api/v1/tasks/1/criteria", "tasks", "write"),
    ("PUT", "/api/v1/criteria/1", "tasks", "write"),
    ("DELETE", "/api/v1/criteria/1", "tasks", "write"),
    ("POST", "/api/v1/tasks/1/dependencies", "tasks", "write"),
    ("DELETE", "/api/v1/tasks/1/dependencies/2", "tasks", "write"),
    # skills
    ("GET", "/api/v1/skills", "skills", "read"),
    ("POST", "/api/v1/skills/1/bundle/export", "skills", "read"),
    ("POST", "/api/v1/skills", "skills", "write"),
    ("POST", "/api/v1/skills/bundle/import", "skills", "write"),
    ("DELETE", "/api/v1/skills/1", "skills", "write"),
    # sessions
    ("GET", "/api/v1/sessions", "sessions", "read"),
    ("POST", "/api/v1/sessions", "sessions", "write"),
    ("PUT", "/api/v1/sessions/1", "sessions", "write"),
    ("DELETE", "/api/v1/sessions/1", "sessions", "write"),
]


def test_every_non_public_route_passes_required_scope():
    """Static check: every get_user_from_request call passes required_scope and handles PermissionError."""
    violations = []
    for path in sorted(API_DIR.glob("*.py")):
        if path.name in PUBLIC_API_MODULES or path.name in {
            "__init__.py",
            "list_pagination.py",
            "params.py",
            "write_guard.py",
        }:
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            has_auth_call = False
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id == "get_user_from_request"
                ):
                    has_auth_call = True
                    kw_names = {kw.arg for kw in sub.keywords}
                    if "required_scope" not in kw_names:
                        violations.append(
                            f"{path.name}:{sub.lineno}: missing required_scope=",
                        )
            if has_auth_call:
                caught = {
                    h.type.id
                    for h in node.handlers
                    if isinstance(h.type, ast.Name)
                }
                if "PermissionError" not in caught:
                    violations.append(
                        f"{path.name}:{node.lineno}: missing except PermissionError",
                    )

    assert violations == [], "\n".join(violations)


@pytest.fixture
async def scoped_http_client(test_user_service, monkeypatch):
    """HTTP client with all REST modules registered, StaticTokenVerifier, and stubbed services."""
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
    monkeypatch.setattr(settings, "FORGETFUL_SCOPES", "*")
    monkeypatch.setattr(settings, "TOKEN_CACHE_ENABLED", True)

    mcp = FastMCP("Forgetful-Scope-Test", auth=StaticTokenVerifier(tokens=TOKENS))
    mcp.user_service = test_user_service
    mcp.token_cache = TokenCache()
    empty_model = MagicMock()
    empty_model.model_dump.return_value = {}
    # Stub domain services so authorized requests return non-401/403 without hitting DB.
    mcp.memory_service = AsyncMock()
    mcp.memory_service.list_memories = AsyncMock(return_value=([], 0))
    mcp.memory_service.query_memory = AsyncMock(return_value=empty_model)
    mcp.project_service = AsyncMock()
    mcp.project_service.list_projects = AsyncMock(return_value=[])
    mcp.project_service.create_project = AsyncMock()
    mcp.entity_service = AsyncMock()
    mcp.entity_service.search_entities = AsyncMock(return_value=[])
    mcp.entity_service.list_entities = AsyncMock(return_value=([], 0))
    mcp.entity_service.get_all_entity_relationships = AsyncMock(return_value=[])
    mcp.entity_service.get_all_entity_memory_links = AsyncMock(return_value=[])
    mcp.entity_service.get_all_entity_project_links = AsyncMock(return_value=[])
    mcp.entity_service.get_all_entity_file_links = AsyncMock(return_value=[])
    mcp.document_service = AsyncMock()
    mcp.document_service.list_documents = AsyncMock(return_value=[])
    mcp.code_artifact_service = AsyncMock()
    mcp.code_artifact_service.list_code_artifacts = AsyncMock(return_value=[])
    mcp.file_service = AsyncMock()
    mcp.file_service.list_files = AsyncMock(return_value=[])
    mcp.plan_service = AsyncMock()
    mcp.plan_service.list_plans = AsyncMock(return_value=[])
    mcp.task_service = AsyncMock()
    mcp.task_service.list_tasks_for_user = AsyncMock(return_value=[])
    mcp.skill_service = AsyncMock()
    mcp.skill_service.list_skills = AsyncMock(return_value=[])
    mcp.skill_service.get_all_skill_file_links = AsyncMock(return_value=[])
    mcp.skill_service.get_all_skill_code_artifact_links = AsyncMock(return_value=[])
    mcp.skill_service.get_all_skill_document_links = AsyncMock(return_value=[])
    mcp.skill_service.export_skill_bundle = AsyncMock(return_value=empty_model)
    mcp.session_service = AsyncMock()
    mcp.activity_service = AsyncMock()
    mcp.activity_service.get_activity = AsyncMock(return_value=empty_model)
    mcp.graph_service = AsyncMock()
    mcp.event_bus = None

    for mod in (
        activity,
        code_artifacts,
        documents,
        entities,
        files,
        graph,
        memories,
        plans,
        projects,
        sessions,
        skills,
        tasks,
    ):
        mod.register(mcp)

    transport = ASGITransport(app=mcp.http_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, mcp


@pytest.mark.asyncio
async def test_unrecognised_and_read_only_tokens_cannot_write(scoped_http_client):
    """Unrecognised tokens fail every route with 403; read tokens fail every write with 403."""
    client, _ = scoped_http_client

    for method, url, _cat, action in PROTECTED_PROBES:
        # Unrecognised scope fails closed everywhere.
        resp = await client.request(
            method,
            url,
            headers={"Authorization": "Bearer unrecognised"},
            json={},
        )
        assert resp.status_code == 403, (
            f"unrecognised token got {resp.status_code} on {method} {url}: {resp.text}"
        )

        # Read-only token must be rejected on every write route.
        if action == "write":
            resp = await client.request(
                method,
                url,
                headers={"Authorization": "Bearer read-all"},
                json={},
            )
            assert resp.status_code == 403, (
                f"read-all token got {resp.status_code} on {method} {url}: {resp.text}"
            )


@pytest.mark.asyncio
async def test_scoped_read_and_write_positive_and_cross_category_controls(
    scoped_http_client,
):
    """Valid scopes pass auth/scope checks; mismatched scopes fail with 403."""
    client, _ = scoped_http_client

    # read-all passes read endpoints (including POST search and POST bundle/export).
    resp = await client.get(
        "/api/v1/memories",
        headers={"Authorization": "Bearer read-all"},
    )
    assert resp.status_code == 200

    for method, url in (
        ("POST", "/api/v1/memories/search"),
        ("POST", "/api/v1/entities/search"),
        ("POST", "/api/v1/skills/1/bundle/export"),
        ("GET", "/api/v1/graph"),
        ("GET", "/api/v1/activity"),
    ):
        resp = await client.request(
            method,
            url,
            headers={"Authorization": "Bearer read-all"},
            json={},
        )
        assert resp.status_code not in (401, 403), (
            f"read-all rejected on {method} {url}: {resp.status_code} {resp.text}"
        )

    # read:memories cannot read graph/activity or write memories.
    for method, url in (
        ("GET", "/api/v1/graph"),
        ("GET", "/api/v1/activity"),
        ("GET", "/api/v1/projects"),
        ("POST", "/api/v1/memories"),
    ):
        resp = await client.request(
            method,
            url,
            headers={"Authorization": "Bearer read-memories"},
            json={},
        )
        assert resp.status_code == 403, (
            f"read-memories got {resp.status_code} on {method} {url}"
        )

    # write-all passes non-session write scope check (reaches validation -> 400/422, not 401/403)
    # but is denied on reads and on session writes.
    resp = await client.post(
        "/api/v1/memories",
        headers={"Authorization": "Bearer write-all"},
        json={},
    )
    assert resp.status_code not in (401, 403), f"write-all rejected on POST memories: {resp.status_code}"

    resp = await client.get(
        "/api/v1/memories",
        headers={"Authorization": "Bearer write-all"},
    )
    assert resp.status_code == 403

    for token in ("write-all", "wildcard", "no-scope"):
        resp = await client.post(
            "/api/v1/sessions",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        assert resp.status_code == 403, f"{token} allowed on POST /api/v1/sessions: {resp.status_code}"

    # Explicit write:sessions passes scope check (reaches body validation -> 400, not 403).
    resp = await client.post(
        "/api/v1/sessions",
        headers={"Authorization": "Bearer write-sessions"},
        json={},
    )
    assert resp.status_code not in (401, 403)

    # Category write:memories passes memories write check, denied on projects write.
    resp = await client.post(
        "/api/v1/memories",
        headers={"Authorization": "Bearer write-memories"},
        json={},
    )
    assert resp.status_code not in (401, 403)

    resp = await client.post(
        "/api/v1/projects",
        headers={"Authorization": "Bearer write-memories"},
        json={},
    )
    assert resp.status_code == 403

"""Actual REST and MCP paths over persistent SQLite and production bootstrap."""

import asyncio
import importlib

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from httpx import ASGITransport, AsyncClient
from plan_plugin_helpers import execute_tool, plan_app
from plan_plugin_helpers import plan_runtime as plan_runtime

from app.bootstrap import build_runtime, dispose_runtime
from app.config.settings import settings


async def bounded(operation):
    """A stalled real MCP/REST request fails its test instead of consuming the lane."""
    async with asyncio.timeout(30):
        return await operation


@pytest.fixture
async def policy_app(plan_runtime):
    app = plan_app()
    async with Client(app) as client:
        async with AsyncClient(
            transport=ASGITransport(app=app.http_app(), raise_app_exceptions=False), base_url="http://test",
        ) as http:
            yield app, client, http


async def project(client):
    return await bounded(execute_tool(client, "create_project", {
        "name": "Synthetic plan project", "description": "Transport contracts", "project_type": "development",
    }))


async def test_rest_flat_warnings_errors_and_delete(policy_app):
    _, client, http = policy_app
    pid = (await project(client))["id"]
    for marker, status in [("plain", 201), ("warn", 201), ("blocked", 400), ("error", 503)]:
        response = await bounded(http.post("/api/v1/plans", json={"project_id": pid, "title": marker}))
        assert response.status_code == status
        body = response.json()
        if status == 201:
            assert "plan" not in body and body["title"] == marker
            assert ("plugin_warnings" in body) == (marker == "warn")
        else:
            assert "SYNTHETIC_PRIVATE_ERROR" not in str(body)
    created = await bounded(http.post("/api/v1/plans", json={"project_id": pid, "title": "plain"}))
    path = f"/api/v1/plans/{created.json()['id']}"
    assert (await bounded(http.put(path, json={"title": "blocked"}))).status_code == 400
    assert (await bounded(http.put(path, json={"title": "error"}))).status_code == 503
    warned = await bounded(http.put(path, json={"title": "post_warn"}))
    assert warned.status_code == 200 and len(warned.json()["plugin_warnings"]) == 2
    assert "plugin_warnings" not in (await bounded(http.get(path))).json()
    deleted = await bounded(http.delete(path))
    assert deleted.status_code == 200 and deleted.json()["success"] is True
    assert len(deleted.json()["plugin_warnings"]) == 2
    assert (await bounded(http.delete(path))).status_code == 404


@pytest.mark.parametrize("marker,status", [("blocked", 400), ("error", 503)])
async def test_rest_delete_maps_policy_errors(policy_app, marker, status):
    app, client, http = policy_app
    pid = (await project(client))["id"]
    created = await bounded(http.post("/api/v1/plans", json={"project_id": pid, "title": "plain"}))
    plan_id = created.json()["id"]
    # Seed the marker through the owned repository to target delete, not create policy.
    from app.models.plan_models import PlanUpdate

    # User is the runtime default created through the live transport.
    from app.models.user_models import UserCreate
    user = await app.user_service.get_or_create_user(UserCreate(
        external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME, email=settings.DEFAULT_USER_EMAIL,
    ))
    await app.plan_service.plan_repo.update_plan(user.id, plan_id, PlanUpdate(title=marker))
    response = await bounded(http.delete(f"/api/v1/plans/{plan_id}"))
    assert response.status_code == status
    assert (await bounded(http.get(f"/api/v1/plans/{plan_id}"))).status_code == 200


async def test_mcp_warning_errors_and_reads(policy_app):
    app, client, _ = policy_app
    pid = (await project(client))["id"]
    created = await bounded(execute_tool(client, "create_plan", {"project_id": pid, "title": "warn"}))
    assert created["plugin_warnings"][0]["code"] == "PLAN_POLICY" and "plan" not in created
    with pytest.raises(ToolError, match="PLAN_PLUGIN_REJECTED: Synthetic plan rejected"):
        await bounded(execute_tool(client, "create_plan", {"project_id": pid, "title": "blocked"}))
    with pytest.raises(ToolError, match="PLAN_PLUGIN_UNAVAILABLE: Plan Write Plugin unavailable"):
        await bounded(execute_tool(client, "update_plan", {"plan_id": created["id"], "title": "error"}))
    changed = await bounded(execute_tool(client, "update_plan", {"plan_id": created["id"], "title": "plain"}))
    assert changed["id"] == created["id"] and "plugin_warnings" not in changed
    assert "plugin_warnings" not in await bounded(execute_tool(client, "get_plan", {"plan_id": created["id"]}))
    listing = await bounded(execute_tool(client, "list_plans", {}))
    assert all("plugin_warnings" not in p for p in listing["plans"])


async def test_mcp_delete_returns_flat_warnings(policy_app):
    _, client, _ = policy_app
    pid = (await project(client))["id"]
    created = await bounded(execute_tool(client, "create_plan", {"project_id": pid, "title": "plain"}))
    await bounded(execute_tool(client, "update_plan", {"plan_id": created["id"], "title": "post_warn"}))

    deleted = await bounded(execute_tool(client, "delete_plan", {"plan_id": created["id"]}))
    repeated = await bounded(execute_tool(client, "delete_plan", {"plan_id": created["id"]}))

    assert deleted["success"] is True
    assert [w["code"] for w in deleted["plugin_warnings"]] == ["PLAN_POLICY", "PLAN_AFTER"]
    assert repeated == {"success": False}


@pytest.mark.parametrize("marker,code", [
    ("blocked", "PLAN_PLUGIN_REJECTED"), ("error", "PLAN_PLUGIN_UNAVAILABLE"),
])
async def test_mcp_delete_maps_policy_errors(policy_app, marker, code):
    app, client, http = policy_app
    pid = (await project(client))["id"]
    created = await bounded(execute_tool(client, "create_plan", {"project_id": pid, "title": "plain"}))
    # Seed the marker through the owned repository to target delete, not create policy.
    from app.models.plan_models import PlanUpdate
    from app.models.user_models import UserCreate
    user = await app.user_service.get_or_create_user(UserCreate(
        external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME, email=settings.DEFAULT_USER_EMAIL,
    ))
    await app.plan_service.plan_repo.update_plan(user.id, created["id"], PlanUpdate(title=marker))

    with pytest.raises(ToolError, match=code):
        await bounded(execute_tool(client, "delete_plan", {"plan_id": created["id"]}))

    assert (await bounded(http.get(f"/api/v1/plans/{created['id']}"))).status_code == 200


async def test_scope_and_auth_prevent_dispatch(policy_app, plan_runtime, monkeypatch):
    app, client, http = policy_app
    from app.routes.mcp.scope_resolver import parse_scopes, resolve_permitted_tools
    scope = parse_scopes("read")
    monkeypatch.setattr(app, "_instance_scopes", scope)
    monkeypatch.setattr(app, "_instance_permitted_tools", resolve_permitted_tools(scope, app.registry))
    with pytest.raises(ToolError, match="not permitted under current scopes"):
        await bounded(execute_tool(client, "create_plan", {"project_id": 1, "title": "blocked"}))
    monkeypatch.setattr(app, "auth", object())
    assert (await bounded(http.post("/api/v1/plans", json={"project_id": 1, "title": "blocked"}))).status_code == 401
    assert importlib.import_module(plan_runtime).before_calls == []


async def test_memory_entity_and_plan_plugins_coexist(plan_runtime, monkeypatch):
    from app.models.entity_models import EntityCreate, EntityType
    from app.models.memory_models import MemoryCreate
    from app.models.plan_models import PlanCreate
    from app.models.project_models import ProjectCreate
    from app.models.user_models import UserCreate
    from app.models.write_plugin_models import WriteDecision
    from app.protocols.write_plugin_protocol import EntityPlugin, MemoryPlugin

    calls = []

    async def memory_before(request):
        calls.append("memory")
        return WriteDecision(outcome="allow")

    async def entity_before(request):
        calls.append("entity")
        return WriteDecision(outcome="allow")

    module = importlib.import_module(plan_runtime)
    monkeypatch.setattr(module, "memory_registration", MemoryPlugin(
        before_save={"create": memory_before},
    ), raising=False)
    monkeypatch.setattr(module, "entity_registration", EntityPlugin(
        before_save={"create": entity_before},
    ), raising=False)
    monkeypatch.setattr(settings, "MEMORY_WRITE_PLUGIN", f"{plan_runtime}:memory_registration")
    monkeypatch.setattr(settings, "ENTITY_WRITE_PLUGIN", f"{plan_runtime}:entity_registration")
    runtime = await build_runtime()
    try:
        user = await runtime.services.user.get_or_create_user(UserCreate(
            external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME,
            email=settings.DEFAULT_USER_EMAIL,
        ))
        project = await runtime.services.project.create_project(user.id, ProjectCreate(
            name="Combined plugins", description="Plugin coexistence", project_type="development",
        ))
        await runtime.services.memory.create_memory(user.id, MemoryCreate(
            title="A useful memory", content="A single useful fact", context="Testing writes",
            keywords=["plugins"], tags=["coexistence"],
        ))
        await runtime.services.entity.create_entity(user.id, EntityCreate(
            name="Combined entity", entity_type=EntityType.ORGANIZATION, tags=[],
        ))
        await runtime.services.plan.create_plan(user.id, PlanCreate(
            title="plain", project_id=project.id,
        ))
        assert calls == ["memory", "entity"]
        assert module.loads == 1
        assert [request.operation for request in module.before_calls] == ["create"]
        assert [request.operation for request in module.after_calls] == ["create"]
    finally:
        await dispose_runtime(runtime)


async def test_registration_validated_when_planning_disabled(plan_runtime, monkeypatch):
    monkeypatch.setattr(settings, "PLANNING_ENABLED", False)
    runtime = await build_runtime()
    try:
        assert runtime.services.plan is None and runtime.services.task is None
        module = importlib.import_module(plan_runtime)
        assert module.loads == 1 and module.before_calls == module.after_calls == []
    finally:
        await dispose_runtime(runtime)
    monkeypatch.setattr(settings, "PLAN_WRITE_PLUGIN", "invalid:missing")
    with pytest.raises(ValueError, match="PLAN_WRITE_PLUGIN"):
        await build_runtime()


@pytest.mark.parametrize("path", ["mcp_transition", "rest_transition", "rest_delete", "mcp_delete"])
async def test_task_success_exposes_secondary_rejection_on_wire(policy_app, path):
    app, client, http = policy_app
    pid = (await project(client))["id"]
    plan = await bounded(execute_tool(client, "create_plan", {"project_id": pid, "title": "plain", "status": "active"}))
    target = await bounded(execute_tool(client, "create_task", {"plan_id": plan["id"], "title": "Target"}))
    blocker = await bounded(execute_tool(client, "create_task", {"plan_id": plan["id"], "title": "Blocker"}))
    doing = await bounded(execute_tool(client, "transition_task", {"task_id": target["id"], "state": "doing", "version": target["version"]}))
    if path in ("rest_delete", "mcp_delete"):
        done = await bounded(execute_tool(client, "transition_task", {"task_id": target["id"], "state": "done", "version": doing["version"]}))
        assert done["state"] == "done"
    else:
        assert (await bounded(http.delete(f"/api/v1/tasks/{blocker['id']}"))).status_code == 200
    # Configure the next automatic plan decision through persisted synthetic data.
    from app.models.plan_models import PlanUpdate
    from app.models.user_models import UserCreate
    user = await app.user_service.get_or_create_user(UserCreate(
        external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME, email=settings.DEFAULT_USER_EMAIL,
    ))
    await app.plan_service.plan_repo.update_plan(user.id, plan["id"], PlanUpdate(title="blocked"))
    if path == "mcp_transition":
        payload = await bounded(execute_tool(client, "transition_task", {"task_id": target["id"], "state": "done", "version": doing["version"]}))
    elif path == "rest_transition":
        response = await bounded(http.post(f"/api/v1/tasks/{target['id']}/transition", json={"state": "done", "version": doing["version"]}))
        assert response.status_code == 200
        payload = response.json()
    elif path == "rest_delete":
        response = await bounded(http.delete(f"/api/v1/tasks/{blocker['id']}"))
        assert response.status_code == 200
        payload = response.json()
        assert payload["success"]
    else:
        payload = await bounded(execute_tool(client, "delete_task", {"task_id": blocker["id"]}))
        assert payload["success"]
    assert payload["plugin_warnings"][0]["code"] == "plan_auto_completion_rejected"
    if path not in ("rest_delete", "mcp_delete"):
        assert payload["state"] == "done" and payload["version"] == doing["version"] + 1
    assert (await bounded(http.get(f"/api/v1/plans/{plan['id']}"))).json()["status"] == "active"

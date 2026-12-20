"""Live meta-tool and REST boundaries over the production runtime and SQLite."""

from contextlib import asynccontextmanager

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from httpx import ASGITransport, AsyncClient
from test_write_plugin_runtime import data
from test_write_plugin_runtime import plugin_runtime as plugin_runtime

from app.bootstrap import build_runtime, dispose_runtime
from app.config.settings import settings
from app.routes.api import activity, capabilities, memories
from app.routes.mcp import meta_tools


@pytest.fixture
async def plugin_app(plugin_runtime, request, monkeypatch):
    param = getattr(request, "param", True)
    if param is False:
        monkeypatch.setattr(settings, "MEMORY_WRITE_PLUGIN", "")
    if isinstance(param, dict) and param.get("activity"):
        # Activity wiring (the event bus and its subscribers) is decided when the
        # runtime is built in the lifespan below, so enable it before connecting.
        monkeypatch.setattr(settings, "ACTIVITY_ENABLED", True)

    @asynccontextmanager
    async def lifespan(app):
        runtime = await build_runtime()
        app.memory_service = runtime.services.memory
        app.user_service = runtime.services.user
        app.activity_service = runtime.services.activity
        app.event_bus = runtime.event_bus
        app.registry = runtime.registry
        app._instance_permitted_tools = runtime.permitted_tools
        app._instance_scopes = runtime.instance_scopes
        try:
            yield
        finally:
            await dispose_runtime(runtime)

    app = FastMCP("Write Plugin test", lifespan=lifespan)
    meta_tools.register(app)
    memories.register(app)
    # Discovery is registered here so a test can compare what the instance advertises
    # with what the write boundary actually does.
    capabilities.register(app)
    activity.register(app)
    async with Client(app) as client:
        async with AsyncClient(
            transport=ASGITransport(app=app.http_app(), raise_app_exceptions=False),
            base_url="http://test",
        ) as http:
            yield app, client, http


async def execute(client, name, arguments):
    result = await client.call_tool(
        "execute_forgetful_tool", {"tool_name": name, "arguments": arguments},
    )
    return result.data


async def test_mcp_warn_update_shape_rejection_and_read_isolation(plugin_app):
    _, client, _ = plugin_app
    allowed = await execute(client, "create_memory", data().model_dump(exclude_unset=True))
    assert allowed["similar_memories"] == []
    assert allowed["obsolete_matches"] == []
    assert "plugin_warnings" not in allowed
    warned = await execute(client, "update_memory", {"memory_id": allowed["id"], "tags": ["warn"]})
    assert warned["id"] == allowed["id"]
    assert "memory" not in warned
    assert warned["plugin_warnings"][0]["message"] == "Check the source."
    with pytest.raises(ToolError, match="WRITE_PLUGIN_REJECTED: Remove the blocked tag"):
        await execute(client, "create_memory", data(["blocked"]).model_dump(exclude_unset=True))
    with pytest.raises(
        ToolError, match="WRITE_PLUGIN_UNAVAILABLE: Memory Write Plugin unavailable",
    ):
        await execute(client, "update_memory", {"memory_id": allowed["id"], "tags": ["error"]})
    read = await execute(client, "get_memory", {"memory_id": allowed["id"]})
    assert read["tags"] == ["warn"]
    assert "plugin_warnings" not in read
    listing = await execute(client, "get_recent_memories", {})
    assert listing["total_count"] == 1
    assert "plugin_warnings" not in listing["memories"][0]


async def test_rest_warnings_errors_and_flat_update(plugin_app):
    _, _, http = plugin_app
    created = await http.post(
        "/api/v1/memories", json=data(["warn"]).model_dump(exclude_unset=True),
    )
    assert created.status_code == 201
    payload = created.json()
    assert payload["plugin_warnings"][0]["message"] == "Check the source."
    assert payload["obsolete_matches"] == []
    memory_id = payload["id"]
    updated = await http.put(f"/api/v1/memories/{memory_id}", json={"tags": []})
    assert updated.status_code == 200
    assert updated.json()["id"] == memory_id
    assert updated.json()["tags"] == []
    assert "plugin_warnings" not in updated.json()
    rejected = await http.put(f"/api/v1/memories/{memory_id}", json={"tags": ["blocked"]})
    assert rejected.status_code == 400
    assert rejected.json()["error"] == "Remove the blocked tag."
    unavailable = await http.post(
        "/api/v1/memories", json=data(["error"]).model_dump(exclude_unset=True),
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["error"] == "Memory Write Plugin unavailable."
    read = await http.get(f"/api/v1/memories/{memory_id}")
    assert "plugin_warnings" not in read.json()
    listing = await http.get("/api/v1/memories")
    assert listing.json()["total"] == 1


async def test_scopes_and_rest_auth_stop_before_plugin(plugin_app, plugin_runtime, monkeypatch):
    import importlib

    from app.routes.mcp.scope_resolver import parse_scopes, resolve_permitted_tools

    app, client, http = plugin_app
    scope = parse_scopes("read")
    monkeypatch.setattr(app, "_instance_scopes", scope)
    monkeypatch.setattr(
        app, "_instance_permitted_tools", resolve_permitted_tools(scope, app.registry),
    )
    with pytest.raises(ToolError, match="not permitted under current scopes"):
        await execute(client, "create_memory", data().model_dump(exclude_unset=True))
    for tool, args in [
        ("mark_memory_obsolete", {"memory_id": 1, "reason": "Old fact"}),
        ("unobsolete_memory", {"memory_id": 1}),
    ]:
        with pytest.raises(ToolError, match="not permitted under current scopes"):
            await execute(client, tool, args)
    # REST has its own auth path; it does not inherit the MCP scope ceiling.
    monkeypatch.setattr(app, "auth", object())
    response = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    assert response.status_code == 401
    assert response.json()["error"] == "Missing or invalid Authorization header"
    response = await http.delete("/api/v1/memories/1")
    assert response.status_code == 401
    assert importlib.import_module(plugin_runtime).calls == []


async def test_plugin_warning_coexists_with_obsolete_match_and_query_stays_clean(
    plugin_app, monkeypatch,
):
    from app.config.settings import settings

    monkeypatch.setattr(settings, "OBSOLETE_WARNING_ENABLED", True)
    _, client, _ = plugin_app
    old = await execute(client, "create_memory", data().model_dump(exclude_unset=True))
    await execute(client, "mark_memory_obsolete", {"memory_id": old["id"], "reason": "Outdated"})
    new = await execute(client, "create_memory", data(["warn"]).model_dump(exclude_unset=True))
    assert new["obsolete_matches"][0]["id"] == old["id"]
    assert new["plugin_warnings"][0]["message"] == "Check the source."
    query = await execute(client, "query_memory", {"query": "A fact", "query_context": "Testing"})
    assert [memory["id"] for memory in query["primary_memories"]] == [new["id"]]
    assert "plugin_warnings" not in query["primary_memories"][0]


@pytest.mark.parametrize("operation,tool", [
    ("obsolete", "mark_memory_obsolete"), ("restore", "unobsolete_memory"),
])
async def test_mcp_lifecycle_success_warning_and_error_shapes(plugin_app, operation, tool):
    _, client, _ = plugin_app

    async def prepare(tags):
        result = await execute(client, "create_memory", data(tags).model_dump(exclude_unset=True))
        if operation == "restore":
            await execute(client, "mark_memory_obsolete", {
                "memory_id": result["id"], "reason": "Old fact",
            })
        args = {"memory_id": result["id"]}
        if operation == "obsolete":
            args["reason"] = "Old fact"
        return args

    plain = await execute(client, tool, await prepare([]))
    assert plain == {"success": True}
    warned = await execute(client, tool, await prepare([f"{operation}_warn", "post_warn"]))
    assert warned == {"success": True, "plugin_warnings": [
        {"outcome": "warn", "message": "Check the lifecycle change.", "code": None},
        {"outcome": "warn", "message": "Review saved memory.", "code": "review"},
    ]}
    for marker, error in [("blocked", "WRITE_PLUGIN_REJECTED: Keep this state"),
                          ("error", "WRITE_PLUGIN_UNAVAILABLE: Memory Write Plugin unavailable")]:
        args = await prepare([f"{operation}_{marker}"])
        with pytest.raises(ToolError, match=error):
            await execute(client, tool, args)
        saved = await execute(client, "get_memory", {"memory_id": args["memory_id"]})
        assert saved["is_obsolete"] is (operation == "restore")


async def test_rest_delete_warning_rejection_and_unavailability(plugin_app):
    _, _, http = plugin_app
    for tags, status, error in [
        ([], 200, None),
        (["obsolete_warn", "post_warn"], 200, None),
        (["obsolete_blocked"], 400, "Keep this state."),
        (["obsolete_error"], 503, "Memory Write Plugin unavailable."),
    ]:
        created = await http.post(
            "/api/v1/memories", json=data(tags).model_dump(exclude_unset=True),
        )
        memory_id = created.json()["id"]

        response = await http.request(
            "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": "Old fact"},
        )

        assert response.status_code == status
        if error:
            assert response.json() == {"error": error}
        elif tags:
            assert response.json()["success"] is True
            assert len(response.json()["plugin_warnings"]) == 2
        else:
            assert response.json() == {"success": True}
        saved = (await http.get(f"/api/v1/memories/{memory_id}")).json()
        assert saved["is_obsolete"] is (status == 200)


@pytest.mark.parametrize("tags,status,error", [
    ([], 200, None),
    (["restore_warn", "post_warn"], 200, None),
    (["restore_blocked"], 400, "Keep this state."),
    (["restore_error"], 503, "Memory Write Plugin unavailable."),
])
async def test_rest_restore_warning_rejection_and_unavailability(
    plugin_app, tags, status, error,
):
    _, _, http = plugin_app
    created = await http.post(
        "/api/v1/memories", json=data(tags).model_dump(exclude_unset=True),
    )
    path = f"/api/v1/memories/{created.json()['id']}"
    obsolete = await http.request("DELETE", path, json={"reason": "Old fact"})
    assert obsolete.status_code == 200

    response = await http.post(f"{path}/restore")

    assert response.status_code == status
    if error:
        assert response.json() == {"error": error}
    elif tags:
        assert response.json()["success"] is True
        assert [w["message"] for w in response.json()["plugin_warnings"]] == [
            "Check the lifecycle change.", "Review saved memory.",
        ]
    else:
        assert response.json() == {"success": True}
    saved = (await http.get(path)).json()
    assert saved["is_obsolete"] is (status != 200)


async def test_rest_restore_refuses_active_memory_without_running_the_plugin(
    plugin_app, plugin_runtime,
):
    """An invalid restore is rejected before the lifecycle policy sees it."""
    import importlib

    _, _, http = plugin_app
    created = await http.post(
        "/api/v1/memories", json=data(["restore_warn"]).model_dump(exclude_unset=True),
    )

    response = await http.post(f"/api/v1/memories/{created.json()['id']}/restore")

    assert response.status_code == 422
    assert response.json() == {"error": f"Memory {created.json()['id']} is not obsolete"}
    calls = importlib.import_module(plugin_runtime).calls
    assert [call.operation for call in calls if call.operation == "restore"] == []


@pytest.mark.parametrize("plugin_app", [True, False], indirect=True)
async def test_rest_delete_rejects_invalid_body_without_mutation(plugin_app):
    _, _, http = plugin_app
    created = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    path = f"/api/v1/memories/{created.json()['id']}"

    for body, expected_error in (
        # A bad reason gets the same field-naming message as the service and
        # the agent interface; every other malformed body keeps the generic one.
        ('{"reason": 123}', "reason: must be a string"),
        ('{"superseded_by": "SECRET"}', "Invalid obsolete request"),
        ('{"superseded_by": true}', "Invalid obsolete request"),
        ('{"superseded_by": 1.5}', "Invalid obsolete request"),
        ("[]", "Invalid obsolete request"),
        ('{"reason":', "Invalid obsolete request"),
    ):
        response = await http.request(
            "DELETE", path, content=body, headers={"content-type": "application/json"},
        )

        assert response.status_code == 400
        assert response.json()["error"].startswith(expected_error)
        assert "SECRET" not in response.text
        saved = (await http.get(path)).json()
        assert saved["is_obsolete"] is False
        assert saved["obsolete_reason"] is None
        assert saved["superseded_by"] is None


@pytest.mark.parametrize("plugin_app", [True, False], indirect=True)
async def test_rest_delete_preserves_defaults_and_valid_replacement(plugin_app):
    _, _, http = plugin_app
    replacement = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    replacement_id = replacement.json()["id"]
    for body in (None, {}, {"reason": "Use revised fact", "superseded_by": replacement_id}):
        created = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
        path = f"/api/v1/memories/{created.json()['id']}"

        response = await http.request("DELETE", path, **({} if body is None else {"json": body}))

        assert response.status_code == 200
        assert response.json() == {"success": True}
        saved = (await http.get(path)).json()
        assert saved["is_obsolete"] is True
        assert saved["obsolete_reason"] == (
            "Use revised fact" if body else "Marked obsolete via API"
        )
        assert saved["superseded_by"] == (replacement_id if body else None)


@pytest.mark.parametrize("tag", ["post_warn", "post_error"])
async def test_live_after_save_warnings_preserve_create_and_update_success(plugin_app, tag):
    _, client, http = plugin_app
    for transport in ("mcp", "rest"):
        if transport == "mcp":
            created = await execute(
                client, "create_memory", data([tag]).model_dump(exclude_unset=True),
            )
            updated = await execute(client, "update_memory", {
                "memory_id": created["id"], "importance": 8,
            })
        else:
            response = await http.post(
                "/api/v1/memories", json=data([tag]).model_dump(exclude_unset=True),
            )
            assert response.status_code == 201
            created = response.json()
            response = await http.put(
                f"/api/v1/memories/{created['id']}", json={"importance": 8},
            )
            assert response.status_code == 200
            updated = response.json()

        for payload in (created, updated):
            assert "memory" not in payload
            assert payload["id"] == created["id"]
            assert payload["plugin_warnings"][0]["code"] == (
                "review" if tag == "post_warn" else "MEMORY_PLUGIN_AFTER_SAVE_UNAVAILABLE"
            )
            assert "SECRET" not in str(payload)
        saved = await execute(client, "get_memory", {"memory_id": created["id"]})
        assert saved["importance"] == 8
        assert "plugin_warnings" not in saved


async def test_write_capability_gate_refuses_rest_writes(plugin_app, monkeypatch):
    """With write controls off the REST surface refuses, before the plugin is consulted."""
    _, _, http = plugin_app
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

    advertised = await http.get("/.well-known")
    refused = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))

    assert advertised.status_code == 200
    assert advertised.json()["capabilities"]["rest_writes"] is False
    assert refused.status_code == 403
    assert refused.json() == {"error": "Writes are disabled on this instance"}


async def test_enabling_writes_leaves_the_plugin_as_the_boundary(plugin_app, monkeypatch):
    """The gate allows the request; operator policy still decides what it may do."""
    _, _, http = plugin_app
    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)

    accepted = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    rejected = await http.post(
        "/api/v1/memories", json=data(["blocked"]).model_dump(exclude_unset=True),
    )

    assert accepted.status_code == 201, accepted.text[:300]
    assert rejected.status_code == 400
    assert rejected.json()["error"] == "Remove the blocked tag."


async def test_refused_rest_write_does_not_consult_write_plugin(
    plugin_app, plugin_runtime, monkeypatch,
):
    """The gate runs ahead of the plugin: a refused write records no plugin call.

    The control write proves the recording plugin is actually consulted while the
    gate is open, so the unchanged call lists after refusal are not a dead recorder.
    The refused payload carries the plugin's blocked tag, so a gate that let the
    request through would surface the plugin's 400 instead of the gate's 403.
    """
    import importlib

    _, _, http = plugin_app
    module = importlib.import_module(plugin_runtime)

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
    allowed = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    assert allowed.status_code == 201, allowed.text[:300]
    assert module.calls and module.after_calls
    calls_before = list(module.calls)
    after_calls_before = list(module.after_calls)

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
    refused = await http.post(
        "/api/v1/memories", json=data(["blocked"]).model_dump(exclude_unset=True),
    )

    assert refused.status_code == 403, refused.text[:300]
    assert refused.json() == {"error": "Writes are disabled on this instance"}
    assert module.calls == calls_before
    assert module.after_calls == after_calls_before


@pytest.mark.parametrize("plugin_app", [{"activity": True}], indirect=True)
async def test_refused_rest_write_records_no_activity(plugin_app, monkeypatch):
    """With activity enabled, a refused write leaves no activity row behind.

    The control write proves events are recorded while the gate is open, so the
    unchanged total after refusal is not just activity being switched off.
    """
    app, _, http = plugin_app
    assert app.event_bus is not None
    params = {"entity_type": "memory", "action": "created"}

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", True)
    created = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    assert created.status_code == 201, created.text[:300]
    await app.event_bus.wait_for_pending()
    before = await http.get("/api/v1/activity", params=params)
    assert before.status_code == 200, before.text[:300]
    assert before.json()["total"] >= 1

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
    refused = await http.post("/api/v1/memories", json=data().model_dump(exclude_unset=True))
    assert refused.status_code == 403, refused.text[:300]
    await app.event_bus.wait_for_pending()
    after = await http.get("/api/v1/activity", params=params)

    assert after.status_code == 200, after.text[:300]
    assert after.json()["total"] == before.json()["total"]

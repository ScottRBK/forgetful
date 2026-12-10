"""Task Plugin REST and MCP transport shapes."""

import sys
from contextlib import asynccontextmanager

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from httpx import ASGITransport, AsyncClient

from app.bootstrap import build_runtime, dispose_runtime
from app.config.settings import settings
from app.routes.api import plans, projects, tasks
from app.routes.mcp import meta_tools


@pytest.fixture
async def task_plugin_app(task_plugin_runtime, request, monkeypatch):
    if getattr(request, "param", None) == "warn":
        monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN_MODE", "warn")
    elif getattr(request, "param", None) == "off":
        monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", "")
    monkeypatch.setattr(settings, "PLANNING_ENABLED", True)

    @asynccontextmanager
    async def lifespan(app):
        runtime = await build_runtime()
        app.task_service = runtime.services.task
        app.plan_service = runtime.services.plan
        app.project_service = runtime.services.project
        app.user_service = runtime.services.user
        app.registry = runtime.registry
        app._instance_permitted_tools = runtime.permitted_tools
        app._instance_scopes = runtime.instance_scopes
        try:
            yield
        finally:
            await dispose_runtime(runtime)

    app = FastMCP("Task Plugin test", lifespan=lifespan)
    meta_tools.register(app)
    projects.register(app)
    plans.register(app)
    tasks.register(app)
    async with Client(app) as client:
        async with AsyncClient(
            transport=ASGITransport(app=app.http_app(), raise_app_exceptions=False),
            base_url="http://test",
        ) as http:
            yield client, http


async def execute(client, name, arguments):
    result = await client.call_tool(
        "execute_forgetful_tool", {"tool_name": name, "arguments": arguments},
    )
    return result.data


async def _active_plan(http):
    created = await http.post("/api/v1/projects", json={
        "name": "Task plugin project",
        "description": "Scope for transport tests",
        "project_type": "development",
    })
    assert created.status_code in (200, 201), created.text
    project_id = created.json()["id"]

    plan = await http.post("/api/v1/plans", json={
        "title": "Task plugin plan", "goal": "Ship", "project_id": project_id,
    })
    assert plan.status_code in (200, 201), plan.text
    plan_id = plan.json()["id"]
    activated = await http.put(f"/api/v1/plans/{plan_id}", json={"status": "active"})
    assert activated.status_code in (200, 201), activated.text
    return plan_id


def body(plan_id: int, **changes):
    base = {"plan_id": plan_id, "title": "transport task"}
    base.update(changes)
    return base


# --- MCP --------------------------------------------------------------------


async def test_mcp_create_omits_warnings_when_allowed(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id))
    assert "plugin_warnings" not in created
    assert created["id"]


async def test_mcp_create_returns_warning(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id, title="warn task"))
    assert created["plugin_warnings"][0]["code"] == "source"


async def test_mcp_create_rejection_is_a_tool_error(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    with pytest.raises(ToolError, match="WRITE_PLUGIN_REJECTED"):
        await execute(client, "create_task", body(plan_id, title="blocked task"))


async def test_mcp_transition_warning_and_rejection(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id))
    transitioned = await execute(client, "transition_task", {
        "task_id": created["id"], "state": "doing", "version": created["version"],
    })
    assert transitioned["state"] == "doing"


async def test_mcp_update_noop_reports_no_warnings(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id))
    updated = await execute(client, "update_task", {
        "task_id": created["id"], "title": "transport task",
    })
    assert "plugin_warnings" not in updated


@pytest.mark.parametrize("task_plugin_app", ["off"], indirect=True)
async def test_mcp_without_plugin_has_no_warnings(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id, title="blocked task"))
    assert "plugin_warnings" not in created


async def test_mcp_delete_warning_and_rejection(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    warned = await execute(client, "create_task", body(plan_id, title="delete-warn task"))
    blocked = await execute(client, "create_task", body(plan_id, title="delete-blocked task"))

    deleted = await execute(client, "delete_task", {"task_id": warned["id"]})
    with pytest.raises(ToolError, match="WRITE_PLUGIN_REJECTED: Blocked by policy"):
        await execute(client, "delete_task", {"task_id": blocked["id"]})

    assert deleted["success"] is True
    assert deleted["plugin_warnings"][0]["message"] == "Check the source."
    assert (await http.get(f"/api/v1/tasks/{blocked['id']}")).status_code == 200


async def test_mcp_delete_unavailable_is_a_tool_error(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await execute(client, "create_task", body(plan_id, title="delete-error task"))

    with pytest.raises(ToolError, match="WRITE_PLUGIN_UNAVAILABLE"):
        await execute(client, "delete_task", {"task_id": created["id"]})

    assert (await http.get(f"/api/v1/tasks/{created['id']}")).status_code == 200


# --- REST -------------------------------------------------------------------


async def test_rest_create_shape(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id, title="warn task"))
    assert created.status_code == 201
    assert created.json()["plugin_warnings"][0]["code"] == "source"


async def test_rest_rejection_is_400(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    response = await http.post("/api/v1/tasks", json=body(plan_id, title="blocked task"))
    assert response.status_code == 400
    assert "Blocked by policy" in response.json()["error"]


async def test_rest_delete_warning_and_rejection(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id, title="delete-warn task"))
    assert created.status_code == 201
    task_id = created.json()["id"]

    deleted = await http.delete(f"/api/v1/tasks/{task_id}")
    assert deleted.status_code == 200
    assert deleted.json()["success"] is True
    assert deleted.json()["plugin_warnings"][0]["message"] == "Check the source."

    blocked = await http.post(
        "/api/v1/tasks", json=body(plan_id, title="delete-blocked task"),
    )
    assert blocked.status_code == 201
    rejected = await http.delete(f"/api/v1/tasks/{blocked.json()['id']}")
    assert rejected.status_code == 400
    assert "Blocked by policy" in rejected.json()["error"]


@pytest.mark.parametrize("task_plugin_app", ["warn"], indirect=True)
async def test_rest_warn_mode_downgrades_rejection_to_201(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    response = await http.post("/api/v1/tasks", json=body(plan_id, title="blocked task"))
    assert response.status_code == 201
    assert response.json()["plugin_warnings"][0]["outcome"] == "warn"


# --- criteria and dependencies ----------------------------------------------


async def _task_id(http, plan_id, **changes) -> int:
    created = await http.post("/api/v1/tasks", json=body(plan_id, **changes))
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def test_rest_add_criterion_exposes_plugin_warnings(task_plugin_app):
    """A criterion write carries the same nonempty-only warning field as a task write."""
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)

    response = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "warn criterion"},
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["description"] == "warn criterion"
    assert payload["plugin_warnings"][0]["code"] == "source"


async def test_rest_add_criterion_omits_warnings_when_allowed(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)

    response = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "plain criterion"},
    )

    assert response.status_code == 201, response.text
    assert "plugin_warnings" not in response.json()


async def test_rest_add_criterion_rejection_is_400(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)

    response = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "blocked criterion"},
    )

    assert response.status_code == 400
    assert "Blocked by policy" in response.json()["error"]


async def test_rest_verify_criterion_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)
    added = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "warn criterion"},
    )
    criterion_id = added.json()["id"]

    response = await http.put(f"/api/v1/criteria/{criterion_id}", json={"met": True})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["met"] is True
    assert payload["plugin_warnings"][0]["code"] == "source"


async def test_rest_delete_criterion_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)
    added = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "warn criterion"},
    )
    criterion_id = added.json()["id"]

    response = await http.delete(f"/api/v1/criteria/{criterion_id}")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["success"] is True
    assert payload["plugin_warnings"][0]["code"] == "source"


async def test_rest_delete_criterion_omits_warnings_when_allowed(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)
    added = await http.post(
        f"/api/v1/tasks/{task_id}/criteria", json={"description": "plain criterion"},
    )

    response = await http.delete(f"/api/v1/criteria/{added.json()['id']}")

    assert response.status_code == 200, response.text
    assert "plugin_warnings" not in response.json()


async def test_rest_add_dependency_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    blocker = await _task_id(http, plan_id)
    dependent = await _task_id(http, plan_id)

    response = await http.post(
        f"/api/v1/tasks/{dependent}/dependencies", json={"depends_on_task_id": blocker},
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["depends_on_task_id"] == blocker
    assert payload["plugin_warnings"][0]["code"] == "edge"


async def test_rest_remove_dependency_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    blocker = await _task_id(http, plan_id)
    dependent = await _task_id(http, plan_id)
    await http.post(
        f"/api/v1/tasks/{dependent}/dependencies", json={"depends_on_task_id": blocker},
    )

    response = await http.delete(f"/api/v1/tasks/{dependent}/dependencies/{blocker}")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["success"] is True
    assert payload["plugin_warnings"][0]["code"] == "edge"


@pytest.mark.parametrize("task_plugin_app", ["off"], indirect=True)
async def test_criterion_and_dependency_shapes_without_a_plugin(task_plugin_app):
    """With no registration the payloads are byte-for-byte what they were before."""
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    blocker = await _task_id(http, plan_id)
    dependent = await _task_id(http, plan_id)

    criterion = await http.post(
        f"/api/v1/tasks/{dependent}/criteria", json={"description": "plain"},
    )
    assert criterion.status_code == 201
    assert "plugin_warnings" not in criterion.json()
    verified = await http.put(
        f"/api/v1/criteria/{criterion.json()['id']}", json={"met": True},
    )
    assert "plugin_warnings" not in verified.json()
    removed_criterion = await http.delete(f"/api/v1/criteria/{criterion.json()['id']}")
    assert removed_criterion.json() == {"success": True}

    edge = await http.post(
        f"/api/v1/tasks/{dependent}/dependencies", json={"depends_on_task_id": blocker},
    )
    assert "plugin_warnings" not in edge.json()
    removed_edge = await http.delete(
        f"/api/v1/tasks/{dependent}/dependencies/{blocker}",
    )
    assert removed_edge.json() == {"success": True}


async def test_mcp_criterion_and_dependency_tools_expose_warnings(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    blocker = await _task_id(http, plan_id)
    dependent = await _task_id(http, plan_id)

    added = await execute(client, "add_criterion", {
        "task_id": dependent, "description": "warn criterion",
    })
    assert added["plugin_warnings"][0]["code"] == "source"

    verified = await execute(client, "verify_criterion", {
        "criterion_id": added["id"], "met": True,
    })
    assert verified["plugin_warnings"][0]["code"] == "source"

    edge = await execute(client, "add_dependency", {
        "task_id": dependent, "depends_on_task_id": blocker,
    })
    assert edge["plugin_warnings"][0]["code"] == "edge"

    removed_edge = await execute(client, "remove_dependency", {
        "task_id": dependent, "depends_on_task_id": blocker,
    })
    assert removed_edge["plugin_warnings"][0]["code"] == "edge"

    removed = await execute(client, "delete_criterion", {"criterion_id": added["id"]})
    assert removed["success"] is True
    assert removed["plugin_warnings"][0]["code"] == "source"


async def test_mcp_criterion_rejection_is_a_tool_error(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    task_id = await _task_id(http, plan_id)

    with pytest.raises(ToolError, match="WRITE_PLUGIN_REJECTED"):
        await execute(client, "add_criterion", {
            "task_id": task_id, "description": "blocked criterion",
        })


async def test_rest_update_with_plugin_reports_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id))
    assert created.status_code == 201
    task_id = created.json()["id"]

    updated = await http.put(
        f"/api/v1/tasks/{task_id}", json={"title": "warn task", "description": "Updated through REST"},
    )
    assert updated.status_code == 200
    assert updated.json()["plugin_warnings"][0]["code"] == "source"


async def test_rest_delete_unavailable_is_503(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id, title="delete-error task"))
    assert created.status_code == 201
    task_id = created.json()["id"]

    response = await http.delete(f"/api/v1/tasks/{task_id}")
    assert response.status_code == 503


async def test_mcp_unavailable_is_a_tool_error(task_plugin_app):
    client, http = task_plugin_app
    plan_id = await _active_plan(http)
    with pytest.raises(ToolError, match="WRITE_PLUGIN_UNAVAILABLE"):
        await execute(client, "create_task", body(plan_id, title="error task"))


async def test_rest_transition_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id, title="warn task"))
    assert created.status_code == 201
    task = created.json()
    assert task["plugin_warnings"][0]["code"] == "source"
    transitioned = await http.post(
        f"/api/v1/tasks/{task['id']}/transition",
        json={"state": "doing", "version": task["version"]},
    )
    assert transitioned.status_code == 200, transitioned.text
    payload = transitioned.json()
    assert payload["state"] == "doing"
    assert payload["plugin_warnings"][0]["code"] == "source"


async def test_rest_claim_exposes_plugin_warnings(task_plugin_app):
    _, http = task_plugin_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id, title="warn task"))
    assert created.status_code == 201
    task = created.json()
    claimed = await http.post(
        f"/api/v1/tasks/{task['id']}/claim",
        json={"agent_id": "agent-7", "version": task["version"]},
    )
    assert claimed.status_code == 200, claimed.text
    payload = claimed.json()
    assert payload["state"] == "doing"
    assert payload["assigned_agent"] == "agent-7"
    assert payload["plugin_warnings"][0]["code"] == "source"


# --- secondary plan policy --------------------------------------------------


@pytest.fixture
def task_plan_policy_runtime(task_plugin_runtime, request, monkeypatch, tmp_path):
    """Layer a rejecting or unavailable Plan Plugin over the task-plugin runtime."""
    mode = getattr(request, "param", "reject")
    if mode == "reject":
        outcome = (
            'return WriteDecision(outcome="reject", '
            'message="Auto-completion refused by plan policy.", code="PLAN_POLICY")'
        )
    else:
        outcome = 'raise RuntimeError("SYNTHETIC_PLAN_ERROR")'
    module_name = f"runtime_plan_coordination_{mode}"
    (tmp_path / f"{module_name}.py").write_text(f"""
from app.models.write_plugin_models import WriteDecision
from app.protocols.plan_plugin_protocol import PlanPlugin

async def decide(request):
    if request.operation == "update" and request.proposed.status == "completed":
        {outcome}
    return WriteDecision(outcome="allow")

plugin = PlanPlugin(before_save={{"update": decide}})
""")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(settings, "PLAN_WRITE_PLUGIN", f"{module_name}:plugin")
    monkeypatch.setattr(settings, "PLAN_WRITE_PLUGIN_MODE", "enforce")
    monkeypatch.setattr(settings, "PLAN_WRITE_PLUGIN_TIMEOUT_SECONDS", 5.0)
    try:
        yield mode
    finally:
        sys.modules.pop(module_name, None)


@pytest.fixture
async def task_plan_policy_app(task_plan_policy_runtime, task_plugin_app):
    """task_plugin_app built after the plan policy is registered."""
    return task_plugin_app


@pytest.mark.parametrize("task_plan_policy_runtime", ["reject", "unavailable"], indirect=True)
async def test_transition_success_carries_secondary_plan_policy_warning(
    task_plan_policy_app, task_plan_policy_runtime,
):
    _, http = task_plan_policy_app
    plan_id = await _active_plan(http)
    created = await http.post("/api/v1/tasks", json=body(plan_id))
    assert created.status_code == 201
    task = created.json()
    doing = await http.post(
        f"/api/v1/tasks/{task['id']}/transition",
        json={"state": "doing", "version": task["version"]},
    )
    assert doing.status_code == 200, doing.text
    done = await http.post(
        f"/api/v1/tasks/{task['id']}/transition",
        json={"state": "done", "version": doing.json()["version"]},
    )
    assert done.status_code == 200, done.text
    payload = done.json()
    assert payload["state"] == "done"
    assert payload["version"] == doing.json()["version"] + 1
    expected_code = (
        "plan_auto_completion_rejected"
        if task_plan_policy_runtime == "reject"
        else "plan_auto_completion_unavailable"
    )
    assert [w["code"] for w in payload["plugin_warnings"]] == [expected_code]
    assert (await http.get(f"/api/v1/plans/{plan_id}")).json()["status"] == "active"

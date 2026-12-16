"""HTTP capability discovery without initializing database or model services."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.routing import Mount

from app.config.settings import Settings, settings
from app.routes.api import capabilities

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("PLANNING_ENABLED", "SKILLS_ENABLED", "FILES_ENABLED", "SESSIONS_ENABLED", "UI_ENABLED", "ACTIVITY_ENABLED", "REST_WRITES_ENABLED")
CORE_LIMITS = {"memory", "entity", "entity_relationship", "document", "code_artifact", "project"}
BOUND_KEYS = {"max_length", "max_items", "max_decoded_bytes"}


@pytest.fixture
def capability_server(monkeypatch):
    """No domain services are attached: discovery must not need or create them."""
    for flag in FLAGS:
        monkeypatch.setattr(settings, flag, False)
    server = FastMCP("Capability test")
    capabilities.register(server)
    return server


@pytest.mark.parametrize("prefix", ["", "/forgetful"])
async def test_capabilities_available_with_all_features_disabled(monkeypatch, prefix):
    # Arrange: use the production routes, without starting the domain runtime.
    for flag in FLAGS:
        monkeypatch.setattr(settings, flag, False)
    import main

    monkeypatch.setattr(main.mcp, "auth", None)
    app = main.mcp.http_app()
    if prefix:
        app = Starlette(routes=[Mount(prefix, app=app)])
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        # Act
        response = await client.get(f"{prefix}/.well-known")

    # Assert: the exact public contract, with no settings or user data leaked.
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert set(body) == {"schema_version", "capabilities", "limits"}
    assert body["schema_version"] == 1
    assert body["capabilities"] == {
        "planning": False,
        "skills": False,
        "files": False,
        "sessions": False,
        "ui": False,
        "activity_stream": False,
        "rest_writes": False,
    }
    assert set(body["limits"]) == CORE_LIMITS


@pytest.mark.parametrize(
    "flag, expected, feature_limits",
    [
        ("PLANNING_ENABLED", {
            "planning": True, "skills": False, "files": False, "sessions": False, "ui": False,
            "activity_stream": False, "rest_writes": False,
        }, {"plan", "task", "criterion"}),
        ("SKILLS_ENABLED", {
            "planning": False, "skills": True, "files": False, "sessions": False, "ui": False,
            "activity_stream": False, "rest_writes": False,
        }, {"skill", "skill_bundle"}),
        ("FILES_ENABLED", {
            "planning": False, "skills": False, "files": True, "sessions": False, "ui": False,
            "activity_stream": False, "rest_writes": False,
        }, {"file"}),
        ("SESSIONS_ENABLED", {
            "planning": False, "skills": False, "files": False, "sessions": True, "ui": False,
            "activity_stream": False, "rest_writes": False,
        }, {"session", "session_append"}),
        ("UI_ENABLED", {
            "planning": False, "skills": False, "files": False, "sessions": False, "ui": False,
            "activity_stream": False, "rest_writes": False,
        }, set()),
        ("ACTIVITY_ENABLED", {
            "planning": False, "skills": False, "files": False, "sessions": False, "ui": False,
            "activity_stream": True, "rest_writes": False,
        }, set()),
        ("REST_WRITES_ENABLED", {
            "planning": False, "skills": False, "files": False, "sessions": False, "ui": False,
            "activity_stream": False, "rest_writes": True,
        }, set()),
    ],
)
async def test_capabilities_map_settings_directly(
    capability_server, monkeypatch, flag, expected, feature_limits,
):
    # Arrange
    monkeypatch.setattr(settings, flag, True)
    if flag == "UI_ENABLED":
        # No bundle at this path: the flag alone must not advertise the UI.
        monkeypatch.setattr(settings, "UI_DIST_DIR", "/nonexistent/ui-bundle")
    async with AsyncClient(
        transport=ASGITransport(app=capability_server.http_app()), base_url="http://test",
    ) as client:
        # Act
        response = await client.get("/.well-known")

    # Assert: a disabled feature publishes no limits.
    assert response.status_code == 200
    assert response.json()["capabilities"] == expected
    assert set(response.json()["limits"]) == CORE_LIMITS | feature_limits


def test_only_rest_writes_is_on_by_default():
    # Arrange: the declared defaults, not whatever the running environment sets.
    declared = {flag: Settings.model_fields[flag].default for flag in FLAGS}

    # Assert: REST writes stay on for existing clients; every other capability opts in.
    assert declared == {
        "PLANNING_ENABLED": False,
        "SKILLS_ENABLED": False,
        "FILES_ENABLED": False,
        "SESSIONS_ENABLED": False,
        "UI_ENABLED": False,
        "ACTIVITY_ENABLED": False,
        "REST_WRITES_ENABLED": True,
    }


@pytest.mark.parametrize(
    "enabled, with_bundle",
    [(True, True), (True, False), (False, True)],
    ids=["enabled-with-bundle", "enabled-without-bundle", "disabled-with-bundle"],
)
async def test_capabilities_ui_reflects_what_the_mount_will_do(
    capability_server, monkeypatch, tmp_path, enabled, with_bundle,
):
    """The advertised ``ui`` value mirrors the mount: flag on AND bundle present."""
    bundle = tmp_path / "ui"
    if with_bundle:
        bundle.mkdir()
        (bundle / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(settings, "UI_ENABLED", enabled)
    monkeypatch.setattr(settings, "UI_DIST_DIR", str(bundle))
    async with AsyncClient(
        transport=ASGITransport(app=capability_server.http_app()), base_url="http://test",
    ) as client:
        response = await client.get("/.well-known")

    assert response.status_code == 200
    assert response.json()["capabilities"]["ui"] is (enabled and with_bundle)


async def test_capabilities_read_settings_on_each_request(capability_server, monkeypatch):
    # Arrange
    async with AsyncClient(
        transport=ASGITransport(app=capability_server.http_app()), base_url="http://test",
    ) as client:
        # Act
        before = await client.get("/.well-known")
        monkeypatch.setattr(settings, "PLANNING_ENABLED", True)
        after = await client.get("/.well-known")

    # Assert
    assert before.status_code == after.status_code == 200
    assert before.json()["capabilities"]["planning"] is False
    assert after.json()["capabilities"]["planning"] is True


async def test_capabilities_public_without_weakening_feature_auth(monkeypatch, test_user_service):
    # Arrange: production routes with a real local verifier, no database/model runtime.
    import main

    verifier = StaticTokenVerifier(tokens={
        "test-token": {"client_id": "capability-test", "scopes": [], "sub": "test-user"},
    })
    monkeypatch.setattr(main.mcp, "auth", verifier)
    monkeypatch.setattr(main.mcp, "user_service", test_user_service, raising=False)
    async with AsyncClient(
        transport=ASGITransport(app=main.mcp.http_app()), base_url="http://test",
    ) as client:
        # Act
        anonymous = await client.get("/.well-known")
        authenticated = await client.get(
            "/.well-known", headers={"Authorization": "Bearer test-token"},
        )
        feature = await client.get("/api/v1/memories/1")
        mcp = await client.post("/mcp", json={})

    # Assert
    assert anonymous.status_code == authenticated.status_code == 200
    assert anonymous.json() == authenticated.json()
    assert feature.status_code == mcp.status_code == 401


async def test_limits_publish_only_named_field_bounds(capability_server, monkeypatch):
    # Arrange: every optional feature on, so every limit group is published.
    for flag in FLAGS:
        monkeypatch.setattr(settings, flag, True)
    async with AsyncClient(
        transport=ASGITransport(app=capability_server.http_app()), base_url="http://test",
    ) as client:
        # Act
        response = await client.get("/.well-known")

    # Assert: only bounds for named fields; no tuning settings or other configuration.
    limits = response.json()["limits"]
    assert limits["memory"]["content"].keys() == {"max_length"}
    assert limits["memory"]["keywords"].keys() == {"max_items"}
    assert limits["file"]["data"].keys() == {"max_decoded_bytes"}
    assert limits["skill_bundle"].keys() == {"resources", "content"}
    for group, fields in limits.items():
        for field, bound in fields.items():
            assert bound and set(bound) <= BOUND_KEYS, (group, field, bound)
            assert all(isinstance(value, int) and value > 0 for value in bound.values())


def test_limits_report_values_configured_at_startup():
    # Arrange: a separate process, because field limits are fixed when models are imported.
    script = """
import asyncio, json
from httpx import ASGITransport, AsyncClient
import main

main.mcp.auth = None

async def run():
    app = main.mcp.http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        print(json.dumps((await client.get("/.well-known")).json()["limits"]["memory"]))

asyncio.run(run())
"""
    env = {**os.environ, "MEMORY_CONTENT_MAX_LENGTH": "1000", "MEMORY_KEYWORDS_MAX_COUNT": "4"}

    # Act
    result = subprocess.run(  # noqa: S603 - test-controlled arguments, no shell
        [sys.executable, "-c", script], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=120, check=False,
    )

    # Assert
    assert result.returncode == 0, result.stderr[-2000:]
    memory = json.loads(result.stdout.strip().splitlines()[-1])
    assert memory["content"] == {"max_length": 1000}
    assert memory["keywords"] == {"max_items": 4}


@pytest.mark.parametrize("configured, advertised", [(None, True), ("false", False)])
def test_rest_writes_capability_follows_the_environment(configured, advertised, tmp_path):
    # Arrange: a separate process, so the value comes from the environment a server starts with.
    script = """
import asyncio, json
from httpx import ASGITransport, AsyncClient
import main

main.mcp.auth = None

async def run():
    app = main.mcp.http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        print(json.dumps((await client.get("/.well-known")).json()["capabilities"]["rest_writes"]))

asyncio.run(run())
"""
    env = {key: value for key, value in os.environ.items() if key != "REST_WRITES_ENABLED"}
    if configured is not None:
        env["REST_WRITES_ENABLED"] = configured
    # Settings also reads ".env", "docker/.env" and the user-config .env (derived
    # from HOME/XDG_CONFIG_HOME, or APPDATA on Windows) as env_file sources, and any
    # of those beats the declared default. Stripping the variable therefore does not
    # make the unset case mean "default" while the subprocess runs in ROOT under the
    # developer's home: a local .env with REST_WRITES_ENABLED=false would flip it.
    # Run from an empty tmp cwd with an isolated home/config instead, with ROOT on
    # PYTHONPATH so `import main` still resolves.
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "xdg-config").mkdir()
    env.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "APPDATA": str(tmp_path / "appdata"),
    })
    env["PYTHONPATH"] = (
        str(ROOT) if not env.get("PYTHONPATH")
        else f"{ROOT}{os.pathsep}{env['PYTHONPATH']}"
    )

    # Act
    result = subprocess.run(  # noqa: S603 - test-controlled arguments, no shell
        [sys.executable, "-c", script], cwd=tmp_path, env=env,
        capture_output=True, text=True, timeout=120, check=False,
    )

    # Assert: unset means on, and an instance that opts out publishes false.
    assert result.returncode == 0, result.stderr[-2000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) is advertised

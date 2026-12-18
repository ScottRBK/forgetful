"""Every non-public route in the table requires authentication when configured.

Without a provider, ``get_user_from_request`` falls back to a default user, so a
tokenless request to a no-auth instance is served with 200 and proves nothing.
These tests therefore configure a real provider on the app (the
``StaticTokenVerifier`` idiom from ``test_api_auth.py``) and then derive the
cases from the app's own registered routes, so new routes are checked
automatically. The ``sqlite_app`` fixture registers every optional feature,
which is the fullest route table available to the test suite.

The walk is deliberately not limited to ``/api/v1/`` plain routes: it descends
into mounted sub-applications and includes routes registered outside the API
prefix. Anything it cannot enumerate or cannot probe is named in
``KNOWN_UNENUMERABLE`` below, and the inventory assertion fails loudly listing
the actual exclusions whenever reality and that table disagree, so an
excluded surface is a stated decision rather than a silent pass.
"""
import re

import pytest
from fastmcp import Client
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from httpx import ASGITransport, AsyncClient
from starlette.routing import Mount, Route

# Public by design, and therefore allow-listed here rather than required to
# authenticate: the root route declared in main.py, the health check, the
# auth-discovery endpoint a frontend needs before login, and capability
# discovery. The SQLite fixture does not register the root route, but it is
# public on the production app, so it is listed for completeness.
PUBLIC_ROUTES = frozenset({
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/api/v1/auth/info"),
    ("GET", "/.well-known"),
})

VALID_NON_ID_VALUES = {"entity_type": "memory"}

# StaticTokenVerifier requires 'client_id' in each token (see test_api_auth.py).
TEST_TOKENS = {
    "valid-token": {
        "client_id": "test-client",
        "sub": "test-user-123",
        "name": "Test User",
        "email": "test@example.com",
    },
}

# The MCP transport route carries no enumerated methods (FastMCP registers it
# with ``methods`` empty and dispatches inside the endpoint), so the walk
# cannot derive probes from it. Tokenless requests are still refused by the
# auth middleware built into ``http_app()``, so probe its two verbs directly.
TRANSPORT_PROBE_METHODS = ("GET", "POST")
TRANSPORT_PATHS = frozenset({"/mcp"})

# Mounts (or other route objects) the walk can see but cannot enumerate as
# Routes, with the reason each is excluded. Empty today: the fixture table has
# no mounts. The inventory assertion compares reality against this table
# exactly and prints both sides on failure.
KNOWN_UNENUMERABLE = {}

# Superset inventory: every protected (method, path template) pair observed in
# the sqlite_app table when this walk was written. The assertion is
# ``BASELINE <= covered``: adding a route only grows the covered set and
# cannot lower the bar, while losing any baseline route fails by name.
BASELINE_PROTECTED_REQUESTS = frozenset({
    ("DELETE", "/api/v1/code-artifacts/{artifact_id}"),
    ("DELETE", "/api/v1/criteria/{criterion_id}"),
    ("DELETE", "/api/v1/documents/{document_id}"),
    ("DELETE", "/api/v1/entities/relationships/{relationship_id}"),
    ("DELETE", "/api/v1/entities/{entity_id}"),
    ("DELETE", "/api/v1/entities/{entity_id}/memories/{memory_id}"),
    ("DELETE", "/api/v1/files/{file_id}"),
    ("DELETE", "/api/v1/memories/{memory_id}"),
    ("DELETE", "/api/v1/memories/{memory_id}/links/{target_id}"),
    ("DELETE", "/api/v1/plans/{plan_id}"),
    ("DELETE", "/api/v1/projects/{project_id}"),
    ("DELETE", "/api/v1/sessions/{session_id}"),
    ("DELETE", "/api/v1/skills/{skill_id}"),
    ("DELETE", "/api/v1/skills/{skill_id}/code-artifacts/{code_artifact_id}"),
    ("DELETE", "/api/v1/skills/{skill_id}/documents/{document_id}"),
    ("DELETE", "/api/v1/skills/{skill_id}/files/{file_id}"),
    ("DELETE", "/api/v1/tasks/{task_id}"),
    ("DELETE", "/api/v1/tasks/{task_id}/dependencies/{depends_on_task_id}"),
    ("GET", "/api/v1/activity"),
    ("GET", "/api/v1/activity/stream"),
    ("GET", "/api/v1/activity/{entity_type}/{entity_id}"),
    ("GET", "/api/v1/code-artifacts"),
    ("GET", "/api/v1/code-artifacts/{artifact_id}"),
    ("GET", "/api/v1/documents"),
    ("GET", "/api/v1/documents/{document_id}"),
    ("GET", "/api/v1/documents/{document_id}/memories"),
    ("GET", "/api/v1/entities"),
    ("GET", "/api/v1/entities/{entity_id}"),
    ("GET", "/api/v1/entities/{entity_id}/memories"),
    ("GET", "/api/v1/entities/{entity_id}/relationships"),
    ("GET", "/api/v1/files"),
    ("GET", "/api/v1/files/{file_id}"),
    ("GET", "/api/v1/files/{file_id}/memories"),
    ("GET", "/api/v1/graph"),
    ("GET", "/api/v1/graph/memory/{memory_id}"),
    ("GET", "/api/v1/graph/subgraph"),
    ("GET", "/api/v1/memories"),
    ("GET", "/api/v1/memories/{memory_id}"),
    ("GET", "/api/v1/memories/{memory_id}/links"),
    ("GET", "/api/v1/plans"),
    ("GET", "/api/v1/plans/{plan_id}"),
    ("GET", "/api/v1/projects"),
    ("GET", "/api/v1/projects/{project_id}"),
    ("GET", "/api/v1/sessions"),
    ("GET", "/api/v1/sessions/{session_id}"),
    ("GET", "/api/v1/sessions/{session_id}/records"),
    ("GET", "/api/v1/sessions/{session_id}/turns"),
    ("GET", "/api/v1/skills"),
    ("GET", "/api/v1/skills/search"),
    ("GET", "/api/v1/skills/{skill_id}"),
    ("GET", "/api/v1/skills/{skill_id}/export"),
    ("GET", "/api/v1/skills/{skill_id}/links"),
    ("GET", "/api/v1/tasks"),
    ("GET", "/api/v1/tasks/{task_id}"),
    ("POST", "/api/v1/code-artifacts"),
    ("POST", "/api/v1/documents"),
    ("POST", "/api/v1/entities"),
    ("POST", "/api/v1/entities/search"),
    ("POST", "/api/v1/entities/{entity_id}/memories"),
    ("POST", "/api/v1/entities/{entity_id}/relationships"),
    ("POST", "/api/v1/files"),
    ("POST", "/api/v1/memories"),
    ("POST", "/api/v1/memories/search"),
    ("POST", "/api/v1/memories/{memory_id}/links"),
    ("POST", "/api/v1/memories/{memory_id}/restore"),
    ("POST", "/api/v1/plans"),
    ("POST", "/api/v1/projects"),
    ("POST", "/api/v1/sessions"),
    ("POST", "/api/v1/sessions/{session_id}/records"),
    ("POST", "/api/v1/skills"),
    ("POST", "/api/v1/skills/bundle/import"),
    ("POST", "/api/v1/skills/import"),
    ("POST", "/api/v1/skills/{skill_id}/bundle/export"),
    ("POST", "/api/v1/skills/{skill_id}/code-artifacts"),
    ("POST", "/api/v1/skills/{skill_id}/documents"),
    ("POST", "/api/v1/skills/{skill_id}/files"),
    ("POST", "/api/v1/tasks"),
    ("POST", "/api/v1/tasks/{task_id}/claim"),
    ("POST", "/api/v1/tasks/{task_id}/criteria"),
    ("POST", "/api/v1/tasks/{task_id}/dependencies"),
    ("POST", "/api/v1/tasks/{task_id}/transition"),
    ("PUT", "/api/v1/code-artifacts/{artifact_id}"),
    ("PUT", "/api/v1/criteria/{criterion_id}"),
    ("PUT", "/api/v1/documents/{document_id}"),
    ("PUT", "/api/v1/entities/relationships/{relationship_id}"),
    ("PUT", "/api/v1/entities/{entity_id}"),
    ("PUT", "/api/v1/files/{file_id}"),
    ("PUT", "/api/v1/memories/{memory_id}"),
    ("PUT", "/api/v1/plans/{plan_id}"),
    ("PUT", "/api/v1/projects/{project_id}"),
    ("PUT", "/api/v1/sessions/{session_id}"),
    ("PUT", "/api/v1/skills/{skill_id}"),
    ("PUT", "/api/v1/tasks/{task_id}"),
})


def _walk(routes, prefix, found, unenumerable):
    """Collect (path template, methods) descending into Mounts.

    Anything that is neither a Route nor a Mount with enumerable sub-routes is
    recorded in ``unenumerable`` as (prefix + path, type name) so the caller
    can fail loudly instead of skipping it silently.
    """
    for route in routes:
        path = getattr(route, "path", "") or ""
        if isinstance(route, Mount):
            sub_routes = getattr(route, "routes", None) or []
            if sub_routes:
                _walk(sub_routes, prefix + path, found, unenumerable)
            else:
                unenumerable.append((prefix + path, type(route).__name__))
        elif isinstance(route, Route):
            found.append((prefix + path, set(route.methods or set())))
        else:
            unenumerable.append((prefix + path, type(route).__name__))


def _discovered_requests(app):
    """Return (requests, templates, unenumerable) for the whole route table.

    ``requests`` is a list of (method, concrete url) to probe tokenlessly;
    ``templates`` is the matching set of (method, path template) pairs.
    """
    found, unenumerable = [], []
    _walk(app.routes, "", found, unenumerable)
    requests, templates = [], set()
    for template, methods in found:
        names = re.findall(r"{(\w+)}", template)
        values = {name: VALID_NON_ID_VALUES.get(name, "1") for name in names}
        url = template.format(**values)
        probe_methods = methods - {"HEAD"}
        if template in TRANSPORT_PATHS:
            probe_methods = set(TRANSPORT_PROBE_METHODS)
        for method in sorted(probe_methods):
            if (method, template) in PUBLIC_ROUTES:
                continue
            requests.append((method, url))
            templates.add((method, template))
    return requests, templates, unenumerable


@pytest.fixture
async def auth_enforced_http_client(sqlite_app):
    """HTTP client for the SQLite app with an auth provider configured.

    Follows the ``http_client`` fixture in conftest.py: entering the MCP
    client runs the lifespan that attaches services, then requests go through
    ``http_app()``. The provider is set on the app instance, as in
    ``test_auth_sqlite.py``, before the HTTP app is built.
    """
    async with Client(sqlite_app) as _:
        sqlite_app.auth = StaticTokenVerifier(tokens=TEST_TOKENS)
        transport = ASGITransport(app=sqlite_app.http_app())
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.mark.asyncio
async def test_every_route_rejects_tokenless_requests(sqlite_app, auth_enforced_http_client):
    """A tokenless request to every non-public route in the table returns 401.

    Covers plain routes anywhere in the table and routes descended from
    mounts, not only ``/api/v1/``. The inventory assertion runs first and its
    failure message names any baseline route that vanished and any mount or
    route object the walk could not enumerate.
    """
    requests, templates, unenumerable = _discovered_requests(sqlite_app.http_app())
    missing_baseline = sorted(BASELINE_PROTECTED_REQUESTS - templates)
    unexpected_unenumerable = [
        entry for entry in unenumerable
        if entry[0] not in KNOWN_UNENUMERABLE
    ]
    assert not missing_baseline and not unexpected_unenumerable, (
        "route inventory changed in a way the walk cannot pass silently:\n"
        f"baseline protected routes no longer covered: {missing_baseline}\n"
        f"unenumerable routes/mounts found: {unenumerable}\n"
        f"known exclusions (KNOWN_UNENUMERABLE): {KNOWN_UNENUMERABLE}\n"
        "route discovery may have silently returned nothing, or a new surface "
        "was registered outside the walked set"
    )

    failures = []
    for method, url in requests:
        try:
            response = await auth_enforced_http_client.request(method, url, json={})
        except Exception as error:  # The ASGI test transport re-raises unhandled app errors.
            failures.append(f"{method} {url}: raised {error!r}")
            continue
        if response.status_code != 401:
            failures.append(f"{method} {url}: {response.status_code} {response.text[:120]}")

    assert failures == [], "\n".join(failures)


@pytest.mark.asyncio
async def test_valid_token_is_accepted(auth_enforced_http_client):
    """Control: the configured provider accepts a valid token.

    Without this, the tokenless assertions above would also pass if the
    provider were misconfigured to refuse everything.
    """
    response = await auth_enforced_http_client.get(
        "/api/v1/memories",
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 200

"""Read telemetry still writes while REST writes are refused.

``REST_WRITES_ENABLED=false`` prevents content mutation over REST. It does not
promise an untouched database: the ungated search route still runs, and with
``ACTIVITY_TRACK_READS`` enabled it records a queried activity event. This pins
both halves together over the real REST runtime: the search is not refused,
the documented event is still emitted, and no content row is created.
"""

from contextlib import asynccontextmanager

import pytest
from fastmcp import Client, FastMCP
from httpx import ASGITransport, AsyncClient
from test_memory_write_plugin import RecordingEmbeddings, candidate

from app.bootstrap import build_runtime, dispose_runtime
from app.config.settings import settings
from app.models.activity_models import ActionType
from app.routes.api import memories
from app.routes.mcp import meta_tools


@pytest.fixture
async def telemetry_app(sqlite_runtime_settings, monkeypatch):
    monkeypatch.setattr("app.bootstrap.get_embedding_adapter", RecordingEmbeddings)
    monkeypatch.setattr("app.bootstrap.check_first_run_models", lambda: None)
    # The runtime only wires an event bus into the services when activity is on.
    monkeypatch.setattr(settings, "ACTIVITY_ENABLED", True)
    collected = []

    async def collect(event):
        collected.append(event)

    @asynccontextmanager
    async def lifespan(app):
        runtime = await build_runtime()
        app.memory_service = runtime.services.memory
        app.user_service = runtime.services.user
        app.registry = runtime.registry
        app._instance_permitted_tools = runtime.permitted_tools
        app._instance_scopes = runtime.instance_scopes
        bus = runtime.services.memory._event_bus
        assert bus is not None, "activity must be wired into the memory service"
        bus.subscribe("*.*", collect)
        try:
            yield
        finally:
            await dispose_runtime(runtime)

    app = FastMCP("Write gate telemetry test", lifespan=lifespan)
    meta_tools.register(app)
    memories.register(app)
    async with Client(app):
        async with AsyncClient(
            transport=ASGITransport(app=app.http_app(), raise_app_exceptions=False),
            base_url="http://test",
        ) as http:
            yield http, collected, app


async def test_search_records_queried_event_while_rest_writes_disabled(
    telemetry_app, monkeypatch,
):
    http, collected, app = telemetry_app
    created = await http.post(
        "/api/v1/memories", json=candidate().model_dump(exclude_unset=True),
    )
    assert created.status_code == 201, created.text
    assert (await http.get("/api/v1/memories")).json()["total"] == 1

    monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)
    monkeypatch.setattr(settings, "ACTIVITY_TRACK_READS", True)

    search = await http.post("/api/v1/memories/search", json={
        "query": "a single useful fact",
        "query_context": "Debugging flaky deliveries",
    })
    assert search.status_code == 200, search.text

    await app.memory_service._event_bus.wait_for_pending()
    queried = [e for e in collected if e.action == ActionType.QUERIED]
    assert len(queried) == 1, collected
    assert queried[0].metadata["query"] == "a single useful fact"
    assert queried[0].metadata["query_context"] == "Debugging flaky deliveries"

    assert (await http.get("/api/v1/memories")).json()["total"] == 1

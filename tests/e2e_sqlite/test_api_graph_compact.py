"""Tests for the opt-in compact graph projection (?projection=compact).

The default paginated response must be unchanged; compact mode returns
one bounded whole-graph response with slim node/edge payloads and, when
the bound bites, a sampled flag with per-type totals.
"""
import pytest

from app.config.settings import settings
from app.routes.api.graph import _sample_graph_nodes


async def _memory(http_client, title, importance=7, project_ids=None):
    payload = {
        "title": title,
        "content": f"Content for {title}",
        "context": "Compact graph test",
        "keywords": [title.lower().replace(" ", "_")],
        "tags": ["compact-test"],
        "importance": importance,
    }
    if project_ids is not None:
        payload["project_ids"] = project_ids
    resp = await http_client.post("/api/v1/memories", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


async def _entity(http_client, name):
    resp = await http_client.post("/api/v1/entities", json={
        "name": name,
        "entity_type": "Organization",
        "notes": "entity notes that must not reach the compact payload",
        "tags": ["compact-test"],
    })
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


async def _project(http_client, name):
    resp = await http_client.post("/api/v1/projects", json={
        "name": name,
        "description": "Project for compact graph test",
        "project_type": "development",
    })
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_compact_shape_and_meta(http_client):
    project_id = await _project(http_client, "Compact Project")
    mem1 = await _memory(http_client, "Compact Memory One", importance=8)
    mem2 = await _memory(http_client, "Compact Memory Two", importance=3)
    await http_client.post(f"/api/v1/memories/{mem1}/links", json={"related_ids": [mem2]})
    ent1 = await _entity(http_client, "Compact Entity One")
    ent2 = await _entity(http_client, "Compact Entity Two")
    await http_client.post(f"/api/v1/entities/{ent1}/relationships", json={
        "target_entity_id": ent2,
        "relationship_type": "works_at",
        "strength": 0.9,
        "confidence": 0.95,
    })
    plan_resp = await http_client.post("/api/v1/plans", json={
        "title": "Compact Plan", "project_id": project_id, "goal": "Goal",
    })
    assert plan_resp.status_code in (200, 201), plan_resp.text
    plan_id = plan_resp.json()["id"]
    task_resp = await http_client.post("/api/v1/tasks", json={
        "title": "Compact Task", "plan_id": plan_id,
    })
    assert task_resp.status_code in (200, 201), task_resp.text
    task_id = task_resp.json()["id"]

    response = await http_client.get(
        "/api/v1/graph?projection=compact"
        "&node_types=memory,entity,project,plan,task",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    meta = data["meta"]
    assert meta["projection"] == "compact"
    assert meta["sampled"] is False
    assert meta["truncated"] is False
    assert meta["has_more"] is False
    assert meta["nodes_total"] == len(data["nodes"])
    assert meta["edges_total"] == len(data["edges"])
    assert meta["totals"]["memory"] == 2
    assert meta["totals"]["entity"] == 2
    assert meta["totals"]["project"] == 1
    assert meta["totals"]["plan"] == 1
    assert meta["totals"]["task"] == 1
    assert meta["total_memory_count"] == 2

    by_id = {n["id"]: n for n in data["nodes"]}
    # Painted/scope fields survive; detail-panel fields do not.
    for mem_id, importance in ((mem1, 8), (mem2, 3)):
        mdata = by_id[f"memory_{mem_id}"]["data"]
        assert mdata["importance"] == importance
        assert mdata["is_obsolete"] is False
        assert mdata["project_ids"] == []
        assert mdata["updated_at"]
    assert by_id[f"entity_{ent1}"]["data"] == {"project_ids": []}
    assert by_id[f"entity_{ent1}"]["label"] == "Compact Entity One"
    assert by_id[f"plan_{plan_id}"]["data"] == {"project_id": project_id}
    assert by_id[f"task_{task_id}"]["data"] == {"plan_id": plan_id}
    assert by_id[f"project_{project_id}"]["data"] == {}

    rel_edges = [e for e in data["edges"] if e["type"] == "entity_relationship"]
    assert len(rel_edges) == 1
    assert rel_edges[0]["data"] == {"relationship_type": "works_at"}
    link_edges = [e for e in data["edges"] if e["type"] == "memory_link"]
    assert len(link_edges) >= 1
    assert "data" not in link_edges[0]


@pytest.mark.asyncio
async def test_default_response_unchanged_without_projection(http_client):
    mem_id = await _memory(http_client, "Default Shape Memory", importance=6)
    response = await http_client.get("/api/v1/graph?node_types=memory")
    assert response.status_code == 200, response.text
    data = response.json()
    assert "projection" not in data["meta"]
    assert "sampled" not in data["meta"]
    assert "totals" not in data["meta"]
    node = next(n for n in data["nodes"] if n["id"] == f"memory_{mem_id}")
    # The fat default payload is untouched by the opt-in branch.
    assert node["data"]["tags"] == ["compact-test"]
    assert node["data"]["title"] == "Default Shape Memory"
    assert "created_at" in node["data"]


@pytest.mark.asyncio
async def test_compact_rejects_bad_params(http_client):
    bad_projection = await http_client.get("/api/v1/graph?projection=slim")
    assert bad_projection.status_code == 400
    zero_cap = await http_client.get("/api/v1/graph?projection=compact&max_nodes=0")
    assert zero_cap.status_code == 400
    text_cap = await http_client.get("/api/v1/graph?projection=compact&max_nodes=abc")
    assert text_cap.status_code == 400


@pytest.mark.asyncio
async def test_compact_sampling_is_bounded_and_honest(http_client):
    project_id = await _project(http_client, "Sampling Project")
    center = await _memory(http_client, "Sampling Center Memory")
    leaves = [
        await _memory(http_client, f"Sampling Leaf {i}") for i in range(11)
    ]
    for leaf in leaves:
        await http_client.post(
            f"/api/v1/memories/{center}/links", json={"related_ids": [leaf]},
        )
    entity_id = await _entity(http_client, "Sampling Rare Entity")
    await http_client.post(f"/api/v1/entities/{entity_id}/memories", json={
        "memory_id": leaves[0],
    })

    response = await http_client.get(
        "/api/v1/graph?projection=compact&max_nodes=6"
        "&node_types=memory,entity,project",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    meta = data["meta"]
    assert len(data["nodes"]) <= 6
    assert meta["sampled"] is True
    assert meta["truncated"] is True
    assert meta["has_more"] is True
    assert meta["nodes_total"] == 14
    assert meta["totals"]["memory"] == 12
    assert meta["totals"]["entity"] == 1
    assert meta["totals"]["project"] == 1
    assert meta["memory_count"] == len(
        [n for n in data["nodes"] if n["type"] == "memory"],
    )
    returned_ids = {n["id"] for n in data["nodes"]}
    # Project anchor, rare-type outlier and the degree hub all survive.
    assert f"project_{project_id}" in returned_ids
    assert f"entity_{entity_id}" in returned_ids
    assert f"memory_{center}" in returned_ids
    # Edges are induced on the returned node set.
    for edge in data["edges"]:
        assert edge["source"] in returned_ids
        assert edge["target"] in returned_ids


@pytest.mark.asyncio
async def test_compact_project_filter_scopes_memories(http_client):
    p1 = await _project(http_client, "Filter Project One")
    p2 = await _project(http_client, "Filter Project Two")
    keep = await _memory(http_client, "Kept Project Memory", project_ids=[p1])
    await _memory(http_client, "Dropped Project Memory", project_ids=[p2])

    response = await http_client.get(
        f"/api/v1/graph?projection=compact&project_id={p1}&node_types=memory,project",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    memory_ids = {n["id"] for n in data["nodes"] if n["type"] == "memory"}
    assert memory_ids == {f"memory_{keep}"}
    assert data["meta"]["totals"]["memory"] == 1
    assert data["meta"]["total_memory_count"] == 1


def test_sampler_respects_cap_and_keeps_hub_and_rare_type():
    nodes = (
        [{"id": "project_1", "type": "project", "label": "P", "data": {}}]
        + [{"id": f"memory_{i}", "type": "memory", "label": f"M{i}", "data": {}}
           for i in range(1, 21)]
        + [{"id": "skill_1", "type": "skill", "label": "S", "data": {}}]
    )
    edges = [
        {"id": f"e{i}", "source": "memory_1", "target": f"memory_{i}", "type": "memory_link"}
        for i in range(2, 21)
    ] + [
        {"id": "e_proj", "source": "project_1", "target": "memory_1", "type": "memory_project"},
        {"id": "e_skill", "source": "skill_1", "target": "memory_20", "type": "memory_skill"},
    ]
    kept, kept_edges, sampled = _sample_graph_nodes(nodes, edges, 5)
    assert sampled is True
    assert len(kept) == 5
    kept_ids = {n["id"] for n in kept}
    assert "project_1" in kept_ids
    assert "memory_1" in kept_ids  # hub
    assert "skill_1" in kept_ids  # rare type floor
    for edge in kept_edges:
        assert edge["source"] in kept_ids and edge["target"] in kept_ids
    # Deterministic: same input, same selection, same order.
    kept2, kept_edges2, _ = _sample_graph_nodes(nodes, edges, 5)
    assert [n["id"] for n in kept] == [n["id"] for n in kept2]
    assert [e["id"] for e in kept_edges] == [e["id"] for e in kept_edges2]


def test_sampler_noop_under_cap():
    nodes = [{"id": "memory_1", "type": "memory", "label": "M", "data": {}}]
    kept, kept_edges, sampled = _sample_graph_nodes(nodes, [], 10)
    assert kept == nodes
    assert kept_edges == []
    assert sampled is False


async def _document(http_client, title, project_id):
    resp = await http_client.post("/api/v1/documents", json={
        "title": title,
        "description": f"Document {title}",
        "content": f"Content of {title}",
        "document_type": "markdown",
        "tags": ["compact-test"],
        "project_id": project_id,
    })
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_compact_project_scope_covers_every_collection(http_client):
    """Project scoping on the compact path covers every project-owned
    collection, not just memories, and collection_limits totals are
    the scoped totals."""
    project_a = await _project(http_client, "ScopeAll Project A")
    project_b = await _project(http_client, "ScopeAll Project B")
    png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhQGA"
           "WjR9RAU/0gAAAABJRU5ErkJggg==")

    async def seed(project_id, tag):
        ids = {}
        ids["memory"] = await _memory(
            http_client, f"ScopeAll Memory {tag}", project_ids=[project_id],
        )
        ids["document"] = await _document(http_client, f"ScopeAll Doc {tag}", project_id)
        resp = await http_client.post("/api/v1/code-artifacts", json={
            "title": f"ScopeAll Artifact {tag}", "description": "d", "code": "x = 1",
            "language": "python", "project_id": project_id,
        })
        assert resp.status_code in (200, 201), resp.text
        ids["code_artifact"] = resp.json()["id"]
        resp = await http_client.post("/api/v1/files", json={
            "filename": f"scopeall-{tag}.png", "description": "d", "data": png,
            "mime_type": "image/png", "project_id": project_id,
        })
        assert resp.status_code in (200, 201), resp.text
        ids["file"] = resp.json()["id"]
        resp = await http_client.post("/api/v1/skills", json={
            "name": f"scopeall-skill-{tag}", "description": "d",
            "content": "# steps", "project_id": project_id,
        })
        assert resp.status_code in (200, 201), resp.text
        ids["skill"] = resp.json()["id"]
        resp = await http_client.post("/api/v1/plans", json={
            "title": f"ScopeAll Plan {tag}", "project_id": project_id, "goal": "g",
        })
        assert resp.status_code in (200, 201), resp.text
        ids["plan"] = resp.json()["id"]
        resp = await http_client.post("/api/v1/tasks", json={
            "title": f"ScopeAll Task {tag}", "plan_id": ids["plan"],
        })
        assert resp.status_code in (200, 201), resp.text
        ids["task"] = resp.json()["id"]
        return ids

    keep = await seed(project_a, "a")
    await seed(project_b, "b")

    response = await http_client.get(
        f"/api/v1/graph?projection=compact&project_id={project_a}"
        "&node_types=memory,document,code_artifact,file,skill,plan,task",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    for node_type, expected_id in keep.items():
        returned = {
            int(n["id"].rsplit("_", 1)[1])
            for n in data["nodes"] if n["type"] == node_type
        }
        assert returned == {expected_id}, (node_type, returned)
        assert data["meta"]["collection_limits"]["totals"][node_type] == 1
        assert data["meta"]["totals"][node_type] == 1
    assert data["meta"]["collection_limits"]["truncated"] is False
    assert data["meta"]["truncated"] is False


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_compact_honours_collection_bounds_and_project_scope(
    http_client, monkeypatch,
):
    """Bounds x projection: a corpus larger than GRAPH_COLLECTION_LIMIT
    must come back truncated in meta (not silently), scoped to the
    project, and never above the per-type bound even with a generous
    max_nodes."""
    monkeypatch.setattr(settings, "GRAPH_COLLECTION_LIMIT", 5)
    project_a = await _project(http_client, "Bounds Project A")
    project_b = await _project(http_client, "Bounds Project B")
    docs_a = [await _document(http_client, f"Bounds Doc A{i}", project_a)
              for i in range(9)]
    await _document(http_client, "Bounds Doc B0", project_b)

    response = await http_client.get(
        f"/api/v1/graph?projection=compact&project_id={project_a}"
        "&node_types=document,project&max_nodes=1000",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    meta = data["meta"]
    returned_docs = [n for n in data["nodes"] if n["type"] == "document"]
    # Per-type bound honoured despite the generous max_nodes.
    assert len(returned_docs) == 5
    assert len(data["nodes"]) <= 1000
    assert {int(n["id"].split("_", 1)[1]) for n in returned_docs} <= set(docs_a)
    # Truncation reported honestly, with the true scoped total.
    assert meta["collection_limits"]["mode"] == "bounded"
    assert meta["collection_limits"]["limit_per_type"] == 5
    assert meta["collection_limits"]["truncated"] is True
    assert meta["collection_limits"]["truncated_types"] == ["document"]
    assert meta["collection_limits"]["totals"]["document"] == 9
    assert meta["totals"]["document"] == 9
    assert meta["truncated"] is True
    assert meta["sampled"] is False
    assert meta["has_more"] is True


async def test_compact_matches_default_sets(http_client):
    """The narrow compact assembly returns the same node and edge sets
    as the default paginated assembly for the same corpus (single
    page covering every memory), with compact totals matching the
    default per-type counts."""
    await _project(http_client, "Parity Project")
    mem1 = await _memory(http_client, "Parity Memory One", importance=9)
    mem2 = await _memory(http_client, "Parity Memory Two", importance=4)
    await http_client.post(f"/api/v1/memories/{mem1}/links", json={"related_ids": [mem2]})
    ent1 = await _entity(http_client, "Parity Entity One")
    await http_client.post(f"/api/v1/entities/{ent1}/memories", json={"memory_id": mem1})

    types = "memory,entity,project"
    default = await http_client.get(f"/api/v1/graph?node_types={types}&limit=100")
    compact = await http_client.get(f"/api/v1/graph?projection=compact&node_types={types}")
    assert default.status_code == 200, default.text
    assert compact.status_code == 200, compact.text
    d, c = default.json(), compact.json()
    assert {n["id"] for n in c["nodes"]} == {n["id"] for n in d["nodes"]}
    assert {e["id"] for e in c["edges"]} == {e["id"] for e in d["edges"]}
    assert c["meta"]["totals"]["memory"] == d["meta"]["memory_count"]
    assert c["meta"]["totals"]["entity"] == d["meta"]["entity_count"]
    assert c["meta"]["totals"]["project"] == d["meta"]["project_count"]


@pytest.mark.asyncio
async def test_obsolete_filter_modes(http_client):
    """obsolete=active|all|obsolete applies on both graph paths, the
    legacy include_obsolete=true maps to all, and a bad value is 400."""
    active = await _memory(http_client, "Filter Active Memory")
    gone = await _memory(http_client, "Filter Obsolete Memory")
    resp = await http_client.request(
        "DELETE", f"/api/v1/memories/{gone}", json={"reason": "superseded by newer"},
    )
    assert resp.status_code == 200, resp.text

    modes = [
        ("", {active}),
        ("&obsolete=active", {active}),
        ("&obsolete=all", {active, gone}),
        ("&obsolete=obsolete", {gone}),
        ("&include_obsolete=true", {active, gone}),
    ]
    for prefix in ("/api/v1/graph?projection=compact&", "/api/v1/graph?"):
        for suffix, expected in modes:
            r = await http_client.get(f"{prefix}node_types=memory{suffix}")
            assert r.status_code == 200, (prefix, suffix, r.text)
            ids = {n["id"] for n in r.json()["nodes"]}
            assert ids == {f"memory_{i}" for i in expected}, (prefix, suffix, ids)

    for prefix in ("/api/v1/graph?projection=compact&", "/api/v1/graph?"):
        r = await http_client.get(f"{prefix}node_types=memory&obsolete=all")
        node = next(n for n in r.json()["nodes"] if n["id"] == f"memory_{gone}")
        assert node["data"]["is_obsolete"] is True
        assert node["data"]["obsolete_reason"] == "superseded by newer"
        assert node["data"]["obsoleted_at"]
        bad = await http_client.get(f"{prefix}node_types=memory&obsolete=bogus")
        assert bad.status_code == 400


@pytest.mark.asyncio
async def test_subgraph_obsolete_filter_modes(http_client):
    """Both subgraph endpoints filter obsolete neighbours/traversal by
    the same obsolete modes; the explicit centre node is always
    returned, and an invalid value is 400."""
    center = await _memory(http_client, "Subgraph Center Memory")
    gone = await _memory(http_client, "Subgraph Obsolete Memory")
    other = await _memory(http_client, "Subgraph Active Neighbour")
    await http_client.post(
        f"/api/v1/memories/{center}/links", json={"related_ids": [gone, other]},
    )
    resp = await http_client.request(
        "DELETE", f"/api/v1/memories/{gone}", json={"reason": "superseded"},
    )
    assert resp.status_code == 200, resp.text

    cases = [
        ("", {center, other}),
        ("&obsolete=active", {center, other}),
        ("&obsolete=all", {center, other, gone}),
        ("&obsolete=obsolete", {center, gone}),
        ("&include_obsolete=true", {center, other, gone}),
    ]
    for suffix, expected in cases:
        r = await http_client.get(f"/api/v1/graph/memory/{center}?depth=1{suffix}")
        assert r.status_code == 200, (suffix, r.text)
        ids = {
            int(n["id"].rsplit("_", 1)[1])
            for n in r.json()["nodes"] if n["type"] == "memory"
        }
        assert ids == expected, suffix
    bad = await http_client.get(f"/api/v1/graph/memory/{center}?obsolete=bogus")
    assert bad.status_code == 400

    for suffix, expected in cases:
        r = await http_client.get(
            f"/api/v1/graph/subgraph?node_id=memory_{center}&depth=1"
            f"&node_types=memory{suffix}",
        )
        assert r.status_code == 200, (suffix, r.text)
        ids = {
            int(n["id"].rsplit("_", 1)[1])
            for n in r.json()["nodes"] if n["type"] == "memory"
        }
        assert ids == expected, suffix
    bad = await http_client.get(
        f"/api/v1/graph/subgraph?node_id=memory_{center}&obsolete=bogus",
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_paginated_memory_node_fields(http_client):
    """Paginated memory nodes carry updated_at and project scope fields
    alongside the obsolete fields."""
    project_id = await _project(http_client, "Fields Project")
    mem = await _memory(http_client, "Fields Memory", project_ids=[project_id])
    r = await http_client.get("/api/v1/graph?node_types=memory")
    assert r.status_code == 200, r.text
    node = next(n for n in r.json()["nodes"] if n["id"] == f"memory_{mem}")
    assert node["data"]["updated_at"]
    assert node["data"]["project_ids"] == [project_id]
    assert node["data"]["is_obsolete"] is False

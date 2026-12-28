"""Obsolete filter contract for the search endpoints, on SQLite and PostgreSQL.

The graph overview, subgraphs and memory list learned the tri-state
``obsolete`` filter (active by default, all, obsolete only, with the legacy
``include_obsolete=true`` mapping to all and any other value returning 400)
in the #310 parity work. These cases pin the same contract on the search
surface the canvas reaches: semantic/hybrid memory search, in both its
body and query-string shapes, its linked-neighbour expansion, and entity
search (entities carry no obsolete state, so valid modes return the same
entities and only validation applies there).
"""

import pytest

from app.config.settings import settings


async def _create_memory(http_client, title, content):
    response = await http_client.post("/api/v1/memories", json={
        "title": title, "content": content,
        "context": "search obsolete contract", "keywords": ["searchable"],
        "tags": ["test"], "importance": 5,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _mark_obsolete(http_client, memory_id):
    response = await http_client.request(
        "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": "old"},
    )
    assert response.status_code == 200, response.text


async def _seed_active_and_gone(http_client, stem, token):
    active = await _create_memory(
        http_client, f"{stem} Active", f"{token} searchable topic active.",
    )
    gone = await _create_memory(
        http_client, f"{stem} Gone", f"{token} searchable topic gone.",
    )
    await _mark_obsolete(http_client, gone)
    return active, gone


class TestMemorySearchObsoleteContract:
    """POST /memories/search and POST /entities/search honour obsolete."""

    @pytest.mark.asyncio
    async def test_search_obsolete_query_param_modes(self, http_client):
        active, gone = await _seed_active_and_gone(
            http_client, "QpSearch", "qpsearchtoken",
        )
        base = {"query": "qpsearchtoken searchable topic", "k": 10, "include_links": 0}
        cases = [
            ("", {active}),
            ("?obsolete=active", {active}),
            ("?obsolete=all", {active, gone}),
            ("?obsolete=obsolete", {gone}),
            ("?include_obsolete=true", {active, gone}),
        ]
        for suffix, expected in cases:
            resp = await http_client.post(f"/api/v1/memories/search{suffix}", json=base)
            assert resp.status_code == 200, (suffix, resp.text)
            ids = {m["id"] for m in resp.json()["primary_memories"]}
            assert ids == expected, suffix
        # A bogus query value is rejected, like every other surface.
        bad = await http_client.post(
            "/api/v1/memories/search?obsolete=bogus", json=base,
        )
        assert bad.status_code == 400

        # Body wins over the query string when both are supplied.
        resp = await http_client.post(
            "/api/v1/memories/search?obsolete=all",
            json={**base, "obsolete": "active"},
        )
        assert resp.status_code == 200, resp.text
        assert {m["id"] for m in resp.json()["primary_memories"]} == {active}

    @pytest.mark.asyncio
    async def test_search_linked_neighbours_obsolete_modes(self, http_client):
        active_primary = await _create_memory(
            http_client, "LinkSearch Primary",
            "Zqxlinkprobe kettle maintenance topic uniquealpha.",
        )
        active_neighbour = await _create_memory(
            http_client, "LinkSearch Neighbour Active",
            "Garden watering notes for tomato beds in spring.",
        )
        gone_neighbour = await _create_memory(
            http_client, "LinkSearch Neighbour Gone",
            "Bicycle gear tuning notes for winter riding.",
        )
        resp = await http_client.post(
            f"/api/v1/memories/{active_primary}/links",
            json={"related_ids": [active_neighbour, gone_neighbour]},
        )
        assert resp.status_code == 200, resp.text
        await _mark_obsolete(http_client, gone_neighbour)

        base = {
            "query": "zqxlinkprobe kettle maintenance", "k": 1,
            "include_links": 1, "max_links_per_primary": 5,
        }
        cases = [
            ({}, {active_neighbour}),
            ({"obsolete": "all"}, {active_neighbour, gone_neighbour}),
            ({"include_obsolete": True}, {active_neighbour, gone_neighbour}),
        ]
        for extra, expected_linked in cases:
            resp = await http_client.post(
                "/api/v1/memories/search", json={**base, **extra},
            )
            assert resp.status_code == 200, (extra, resp.text)
            body = resp.json()
            assert {m["id"] for m in body["primary_memories"]} == {active_primary}, extra
            linked = {lm["memory"]["id"] for lm in body["linked_memories"]}
            assert linked == expected_linked, extra

        # Obsolete-only: an obsolete primary's neighbours are filtered too.
        gone_primary = await _create_memory(
            http_client, "LinkSearch Gone Primary",
            "Zqxlinkprobe2 trombone polishing topic uniquebeta.",
        )
        gone_neighbour2 = await _create_memory(
            http_client, "LinkSearch Gone Neighbour",
            "Violin rosin dusting notes for autumn concerts.",
        )
        active_neighbour2 = await _create_memory(
            http_client, "LinkSearch Active Neighbour Two",
            "Sourdough starter feeding notes for weekend baking.",
        )
        resp = await http_client.post(
            f"/api/v1/memories/{gone_primary}/links",
            json={"related_ids": [gone_neighbour2, active_neighbour2]},
        )
        assert resp.status_code == 200, resp.text
        await _mark_obsolete(http_client, gone_primary)
        await _mark_obsolete(http_client, gone_neighbour2)

        resp = await http_client.post("/api/v1/memories/search", json={
            "query": "zqxlinkprobe2 trombone polishing", "k": 1,
            "include_links": 1, "max_links_per_primary": 5,
            "obsolete": "obsolete",
        })
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert {m["id"] for m in body["primary_memories"]} == {gone_primary}
        assert {lm["memory"]["id"] for lm in body["linked_memories"]} == {gone_neighbour2}

    @pytest.mark.asyncio
    async def test_hybrid_search_obsolete_modes(self, http_client, monkeypatch):
        monkeypatch.setattr(settings, "HYBRID_SEARCH_ENABLED", True)
        monkeypatch.setattr(settings, "RERANKING_ENABLED", False)
        active = await _create_memory(
            http_client, "HybridSearch Active",
            "Delivery pipeline PAYPROBE9 identifier active notes.",
        )
        gone = await _create_memory(
            http_client, "HybridSearch Gone",
            "Delivery pipeline PAYPROBE9 identifier gone notes.",
        )
        await _mark_obsolete(http_client, gone)
        base = {"query": "PAYPROBE9", "k": 10, "include_links": 0}
        cases = [
            ({}, {active}),
            ({"obsolete": "active"}, {active}),
            ({"obsolete": "all"}, {active, gone}),
            ({"obsolete": "obsolete"}, {gone}),
            ({"include_obsolete": True}, {active, gone}),
        ]
        for extra, expected in cases:
            resp = await http_client.post(
                "/api/v1/memories/search", json={**base, **extra},
            )
            assert resp.status_code == 200, (extra, resp.text)
            body = resp.json()
            ids = {m["id"] for m in body["primary_memories"]}
            assert ids == expected, extra
            if gone in expected:
                # The identifier matched through the keyword leg, not dense alone.
                gone_score = next(s for s in body["scores"] if s["memory_id"] == gone)
                assert gone_score.get("keyword_rank") is not None, extra
        bad = await http_client.post(
            "/api/v1/memories/search", json={**base, "obsolete": "bogus"},
        )
        assert bad.status_code == 400

    @pytest.mark.asyncio
    async def test_entity_search_obsolete_modes(self, http_client):
        created = await http_client.post("/api/v1/entities", json={
            "name": "Obsolete Search Entity Zinc", "entity_type": "Organization",
        })
        assert created.status_code == 201, created.text

        # Entities carry no obsolete state: every valid mode returns them,
        # in the body shape and the query-string shape alike.
        body_cases = [
            {},
            {"obsolete": "active"},
            {"obsolete": "all"},
            {"obsolete": "obsolete"},
            {"include_obsolete": True},
        ]
        for extra in body_cases:
            resp = await http_client.post(
                "/api/v1/entities/search",
                json={"query": "Obsolete Search Entity Zinc", **extra},
            )
            assert resp.status_code == 200, (extra, resp.text)
            names = {e["name"] for e in resp.json()["entities"]}
            assert "Obsolete Search Entity Zinc" in names, extra
        for suffix in ["?obsolete=all", "?obsolete=obsolete", "?include_obsolete=true"]:
            resp = await http_client.post(
                f"/api/v1/entities/search{suffix}",
                json={"query": "Obsolete Search Entity Zinc"},
            )
            assert resp.status_code == 200, (suffix, resp.text)
            names = {e["name"] for e in resp.json()["entities"]}
            assert "Obsolete Search Entity Zinc" in names, suffix

        # Invalid values are rejected in either shape.
        bad_body = await http_client.post(
            "/api/v1/entities/search",
            json={"query": "Obsolete Search Entity Zinc", "obsolete": "bogus"},
        )
        assert bad_body.status_code == 400, bad_body.text
        bad_query = await http_client.post(
            "/api/v1/entities/search?obsolete=bogus",
            json={"query": "Obsolete Search Entity Zinc"},
        )
        assert bad_query.status_code == 400, bad_query.text

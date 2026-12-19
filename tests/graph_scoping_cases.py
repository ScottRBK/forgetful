"""Graph project scoping, exercised unchanged against SQLite and PostgreSQL.

``project_id`` on ``GET /api/v1/graph`` used to filter only memories. Every
other collection was fetched for the whole account, so a project-scoped
graph transferred every document, code artifact, file, skill, plan and
task the caller owned. These tests pin the scoped result per type while
memories keep their existing filtering behaviour.
"""

import pytest

from app.config.settings import settings

TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhQGAWjR9awAAAABJRU5ErkJggg=="
)


async def _create_project(http_client, name: str) -> int:
    response = await http_client.post("/api/v1/projects", json={
        "name": name,
        "description": f"Project {name} for graph scoping test",
        "project_type": "development",
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_document(http_client, title: str, project_id: int) -> int:
    response = await http_client.post("/api/v1/documents", json={
        "title": title,
        "description": f"Document {title}",
        "content": f"Content of {title}",
        "document_type": "markdown",
        "tags": ["graph-scoping-test"],
        "project_id": project_id,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_code_artifact(http_client, title: str, project_id: int) -> int:
    response = await http_client.post("/api/v1/code-artifacts", json={
        "title": title,
        "description": f"Artifact {title}",
        "code": "x = 1",
        "language": "python",
        "project_id": project_id,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_file(http_client, filename: str, project_id: int) -> int:
    response = await http_client.post("/api/v1/files", json={
        "filename": filename,
        "description": f"File {filename}",
        "data": TINY_PNG_BASE64,
        "mime_type": "image/png",
        "project_id": project_id,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_skill(http_client, name: str, project_id: int) -> int:
    response = await http_client.post("/api/v1/skills", json={
        "name": name,
        "description": f"Skill {name}",
        "content": f"# {name}\n\nSteps.",
        "project_id": project_id,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _create_plan_with_task(http_client, title: str, project_id: int) -> tuple[int, int]:
    plan_response = await http_client.post("/api/v1/plans", json={
        "project_id": project_id,
        "title": title,
        "goal": f"Goal of {title}",
    })
    assert plan_response.status_code == 201, plan_response.text
    plan_id = plan_response.json()["id"]

    task_response = await http_client.post("/api/v1/tasks", json={
        "title": f"{title} task",
        "plan_id": plan_id,
    })
    assert task_response.status_code == 201, task_response.text
    return plan_id, task_response.json()["id"]


async def _create_memory(http_client, title: str, project_id: int) -> int:
    response = await http_client.post("/api/v1/memories", json={
        "title": title,
        "content": f"Content of {title}",
        "context": "Graph project scoping test",
        "keywords": ["graph-scoping"],
        "tags": ["graph-scoping-test"],
        "importance": 5,
        "project_ids": [project_id],
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _node_ids(data: dict, node_type: str) -> list[int]:
    return sorted(
        node["data"]["id"] for node in data["nodes"] if node["type"] == node_type
    )


class TestGraphProjectScopingContract:
    """project_id scopes documents, code artifacts, files, skills, plans and tasks."""

    async def _seed_two_projects(self, http_client) -> dict:
        project_a = await _create_project(http_client, "GraphScopeA")
        project_b = await _create_project(http_client, "GraphScopeB")
        return {
            "project_a": project_a,
            "project_b": project_b,
            "documents_a": [
                await _create_document(http_client, "Scope Doc A1", project_a),
                await _create_document(http_client, "Scope Doc A2", project_a),
            ],
            "document_b": await _create_document(http_client, "Scope Doc B1", project_b),
            "artifact_a": await _create_code_artifact(http_client, "Scope Art A", project_a),
            "artifact_b": await _create_code_artifact(http_client, "Scope Art B", project_b),
            "file_a": await _create_file(http_client, "scope-a.png", project_a),
            "file_b": await _create_file(http_client, "scope-b.png", project_b),
            "skill_a": await _create_skill(http_client, "graph-scope-skill-a", project_a),
            "skill_b": await _create_skill(http_client, "graph-scope-skill-b", project_b),
            "memory_a": await _create_memory(http_client, "Scope Mem A", project_a),
            "memory_b": await _create_memory(http_client, "Scope Mem B", project_b),
        }

    async def test_project_id_scopes_every_non_memory_collection(self, http_client):
        ids = await self._seed_two_projects(http_client)
        plan_a, task_a = await _create_plan_with_task(http_client, "Scope Plan A", ids["project_a"])
        plan_b, task_b = await _create_plan_with_task(http_client, "Scope Plan B", ids["project_b"])

        response = await http_client.get(f"/api/v1/graph?project_id={ids['project_a']}")

        assert response.status_code == 200, response.text
        data = response.json()
        assert _node_ids(data, "document") == sorted(ids["documents_a"])
        assert _node_ids(data, "code_artifact") == [ids["artifact_a"]]
        assert _node_ids(data, "file") == [ids["file_a"]]
        assert _node_ids(data, "skill") == [ids["skill_a"]]
        assert _node_ids(data, "plan") == [plan_a]
        assert _node_ids(data, "task") == [task_a]
        # Memory filtering is unchanged: only the scoped project's memory.
        assert _node_ids(data, "memory") == [ids["memory_a"]]

    async def test_project_id_scopes_tasks_when_plans_not_requested(self, http_client):
        ids = await self._seed_two_projects(http_client)
        plan_a, task_a = await _create_plan_with_task(http_client, "Scope Plan A", ids["project_a"])
        await _create_plan_with_task(http_client, "Scope Plan B", ids["project_b"])

        response = await http_client.get(
            f"/api/v1/graph?project_id={ids['project_a']}&node_types=memory,task",
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert _node_ids(data, "plan") == []
        assert _node_ids(data, "task") == [task_a]

    async def test_unscoped_graph_still_returns_everything(self, http_client):
        ids = await self._seed_two_projects(http_client)
        plan_a, task_a = await _create_plan_with_task(http_client, "Scope Plan A", ids["project_a"])
        plan_b, task_b = await _create_plan_with_task(http_client, "Scope Plan B", ids["project_b"])

        response = await http_client.get("/api/v1/graph")

        assert response.status_code == 200, response.text
        data = response.json()
        assert _node_ids(data, "document") == sorted(
            [*ids["documents_a"], ids["document_b"]],
        )
        assert _node_ids(data, "code_artifact") == sorted([ids["artifact_a"], ids["artifact_b"]])
        assert _node_ids(data, "file") == sorted([ids["file_a"], ids["file_b"]])
        assert _node_ids(data, "skill") == sorted([ids["skill_a"], ids["skill_b"]])
        assert _node_ids(data, "plan") == sorted([plan_a, plan_b])
        assert _node_ids(data, "task") == sorted([task_a, task_b])
        assert _node_ids(data, "memory") == sorted([ids["memory_a"], ids["memory_b"]])


class TestGraphCollectionBoundsContract:
    """Non-memory collections are bounded, with totals and truncation reported.

    ``unbounded=true`` is the opt-out that preserves the previous full
    result behaviour, and the response names the mode either way so a
    caller can tell a complete answer from a capped one.
    """

    async def test_graph_collection_limit_default_is_configured(self):
        assert settings.GRAPH_COLLECTION_LIMIT == 2000

    async def test_bounded_collections_report_totals_and_truncation(
        self, http_client, monkeypatch,
    ):
        monkeypatch.setattr(settings, "GRAPH_COLLECTION_LIMIT", 2)
        project_id = await _create_project(http_client, "GraphBoundA")
        document_ids = [
            await _create_document(http_client, f"Bound Doc {i}", project_id)
            for i in range(3)
        ]
        for i in range(3):
            entity_response = await http_client.post("/api/v1/entities", json={
                "name": f"Bound Entity {i}",
                "entity_type": "Organization",
                "notes": "Graph bounds test",
            })
            assert entity_response.status_code == 201, entity_response.text

        response = await http_client.get(
            f"/api/v1/graph?project_id={project_id}&node_types=memory,entity,document",
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert len(_node_ids(data, "document")) == 2
        assert set(_node_ids(data, "document")) <= set(document_ids)
        assert len(_node_ids(data, "entity")) == 2
        limits = data["meta"]["collection_limits"]
        assert limits["mode"] == "bounded"
        assert limits["limit_per_type"] == 2
        assert limits["totals"]["document"] == 3
        assert limits["totals"]["entity"] == 3
        assert limits["truncated"] is True
        assert "document" in limits["truncated_types"]
        assert "entity" in limits["truncated_types"]

    async def test_unbounded_opt_out_returns_everything_and_names_the_mode(
        self, http_client, monkeypatch,
    ):
        monkeypatch.setattr(settings, "GRAPH_COLLECTION_LIMIT", 2)
        project_id = await _create_project(http_client, "GraphBoundB")
        document_ids = [
            await _create_document(http_client, f"Unbounded Doc {i}", project_id)
            for i in range(3)
        ]

        response = await http_client.get(
            f"/api/v1/graph?project_id={project_id}&node_types=document&unbounded=true",
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert _node_ids(data, "document") == sorted(document_ids)
        limits = data["meta"]["collection_limits"]
        assert limits["mode"] == "unbounded"
        assert limits["limit_per_type"] is None
        assert limits["totals"]["document"] == 3
        assert limits["truncated"] is False
        assert limits["truncated_types"] == []

    async def test_bounded_complete_result_reports_not_truncated(
        self, http_client, monkeypatch,
    ):
        monkeypatch.setattr(settings, "GRAPH_COLLECTION_LIMIT", 2)
        project_id = await _create_project(http_client, "GraphBoundC")
        document_id = await _create_document(http_client, "Only Doc", project_id)

        response = await http_client.get(
            f"/api/v1/graph?project_id={project_id}&node_types=document",
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert _node_ids(data, "document") == [document_id]
        limits = data["meta"]["collection_limits"]
        assert limits["totals"]["document"] == 1
        assert limits["truncated"] is False


async def _create_plain_memory(http_client, title: str) -> int:
    response = await http_client.post("/api/v1/memories", json={
        "title": title,
        "content": f"Content of {title}",
        "context": "Obsolete reason validation test",
        "keywords": ["obsolete-reason"],
        "tags": ["obsolete-reason-test"],
        "importance": 5,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _mcp_call(mcp_client, tool_name, arguments):
    return await mcp_client.call_tool(
        "execute_forgetful_tool", {"tool_name": tool_name, "arguments": arguments},
    )


class TestMarkObsoleteReasonContract:
    """A null or non-string obsolete reason is one validation message naming
    the field, on both the REST and agent paths, and never reaches storage.
    Validation runs before the not-found lookup so the caller hears about
    the bad field first on either surface.
    """

    async def test_rest_null_or_non_string_reason_is_400_naming_reason(self, http_client):
        for bad_reason in (None, 123):
            memory_id = await _create_plain_memory(http_client, f"REST reason {bad_reason!r}")

            response = await http_client.request(
                "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": bad_reason},
            )

            assert response.status_code == 400, response.text
            assert "reason" in response.json()["error"]
            stored = await http_client.get(f"/api/v1/memories/{memory_id}")
            assert stored.json()["is_obsolete"] is False

    async def test_rest_nonexistent_memory_with_valid_reason_is_404(self, http_client):
        response = await http_client.request(
            "DELETE", "/api/v1/memories/999999", json={"reason": "a reason"},
        )

        assert response.status_code == 404, response.text
        assert response.json() == {"error": "Memory not found"}

    async def test_rest_nonexistent_with_invalid_reason_validates_first(self, http_client):
        response = await http_client.request(
            "DELETE", "/api/v1/memories/999999", json={"reason": None},
        )

        assert response.status_code == 400, response.text
        assert "reason" in response.json()["error"]

    async def test_rest_valid_string_reason_still_obsoletes(self, http_client):
        memory_id = await _create_plain_memory(http_client, "REST valid reason")

        response = await http_client.request(
            "DELETE", f"/api/v1/memories/{memory_id}", json={"reason": "superseded"},
        )

        assert response.status_code == 200, response.text
        stored = await http_client.get(f"/api/v1/memories/{memory_id}")
        assert stored.json()["is_obsolete"] is True
        assert stored.json()["obsolete_reason"] == "superseded"

    async def test_mcp_null_or_non_string_reason_names_reason_and_keeps_record(
        self, http_client, mcp_client,
    ):
        for bad_reason in (None, 123):
            memory_id = await _create_plain_memory(http_client, f"MCP reason {bad_reason!r}")

            with pytest.raises(Exception) as exc_info:
                await _mcp_call(mcp_client, "mark_memory_obsolete", {
                    "memory_id": memory_id, "reason": bad_reason,
                })

            assert "reason" in str(exc_info.value)
            stored = await http_client.get(f"/api/v1/memories/{memory_id}")
            assert stored.json()["is_obsolete"] is False

    async def test_mcp_nonexistent_with_invalid_reason_validates_before_not_found(
        self, mcp_client,
    ):
        with pytest.raises(Exception) as exc_info:
            await _mcp_call(mcp_client, "mark_memory_obsolete", {
                "memory_id": 999999, "reason": None,
            })

        assert "reason" in str(exc_info.value)
        assert "not found" not in str(exc_info.value).lower()

    async def test_mcp_valid_string_reason_still_obsoletes(self, http_client, mcp_client):
        memory_id = await _create_plain_memory(http_client, "MCP valid reason")

        result = await _mcp_call(mcp_client, "mark_memory_obsolete", {
            "memory_id": memory_id, "reason": "outdated approach",
        })

        assert result.data["success"] is True
        stored = await http_client.get(f"/api/v1/memories/{memory_id}")
        assert stored.json()["is_obsolete"] is True
        assert stored.json()["obsolete_reason"] == "outdated approach"

    async def test_mcp_nonexistent_with_valid_reason_reports_not_found(self, mcp_client):
        with pytest.raises(Exception) as exc_info:
            await _mcp_call(mcp_client, "mark_memory_obsolete", {
                "memory_id": 999999, "reason": "a reason",
            })

        assert "not found" in str(exc_info.value).lower()

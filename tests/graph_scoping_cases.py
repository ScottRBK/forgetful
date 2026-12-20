"""Graph project scoping, exercised unchanged against SQLite and PostgreSQL.

``project_id`` on ``GET /api/v1/graph`` used to filter only memories. Every
other collection was fetched for the whole account, so a project-scoped
graph transferred every document, code artifact, file, skill, plan and
task the caller owned. These tests pin the scoped result per type while
memories keep their existing filtering behaviour.
"""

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

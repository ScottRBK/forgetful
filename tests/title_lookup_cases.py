"""Id to title resolution for memories and tasks.

Exercised unchanged against SQLite and PostgreSQL. Every lookup is scoped to the
caller, so ids that are missing or owned by another user are omitted rather than
reported: a distinct error would disclose that they exist.
"""

from contextlib import contextmanager

from app.config.settings import settings


@contextmanager
def acting_as_other(monkeypatch):
    """Create rows owned by a second user through the same HTTP surface."""
    with monkeypatch.context() as patch:
        patch.setattr(settings, "DEFAULT_USER_ID", "title-lookup-other-owner")
        patch.setattr(settings, "DEFAULT_USER_EMAIL", "other@example.test")
        yield


async def create_memory(http_client, title: str) -> dict:
    response = await http_client.post("/api/v1/memories", json={
        "title": title,
        "content": f"{title} content",
        "context": "title lookup contract",
        "keywords": ["lookup"],
        "tags": ["lookup"],
        "importance": 5,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def create_plan(http_client, title: str) -> int:
    project = await http_client.post("/api/v1/projects", json={
        "name": f"{title} project",
        "description": "title lookup contract",
        "project_type": "development",
    })
    assert project.status_code == 201, project.text
    plan = await http_client.post("/api/v1/plans", json={
        "project_id": project.json()["id"],
        "title": title,
    })
    assert plan.status_code == 201, plan.text
    return plan.json()["id"]


async def create_task(http_client, plan_id: int, title: str) -> dict:
    response = await http_client.post("/api/v1/tasks", json={
        "plan_id": plan_id,
        "title": title,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def resolve_memories(http_client, ids: str) -> dict:
    response = await http_client.get("/api/v1/memories/resolve", params={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


async def resolve_tasks(http_client, ids: str) -> dict:
    response = await http_client.get("/api/v1/tasks/resolve", params={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


class TestMemoryTitleLookupContract:
    async def test_resolves_requested_ids_to_titles(self, http_client):
        first = await create_memory(http_client, "First resolved")
        await create_memory(http_client, "Not requested")
        third = await create_memory(http_client, "Third resolved")

        data = await resolve_memories(http_client, f"{first['id']},{third['id']}")

        assert data["memories"] == [
            {"id": first["id"], "title": "First resolved"},
            {"id": third["id"], "title": "Third resolved"},
        ]

    async def test_omits_ids_the_caller_cannot_read(self, http_client, monkeypatch):
        mine = await create_memory(http_client, "Mine")
        with acting_as_other(monkeypatch):
            theirs = await create_memory(http_client, "Theirs")

        data = await resolve_memories(http_client, f"{mine['id']},{theirs['id']}")

        assert data["memories"] == [{"id": mine["id"], "title": "Mine"}]

    async def test_ids_that_match_nothing_return_an_empty_list(self, http_client):
        await create_memory(http_client, "Present")

        data = await resolve_memories(http_client, "999999")

        assert data["memories"] == []

    async def test_obsolete_memories_still_resolve(self, http_client):
        """A reference to a soft-deleted memory still has a title to render."""
        memory = await create_memory(http_client, "Soft deleted")
        delete = await http_client.delete(f"/api/v1/memories/{memory['id']}")
        assert delete.status_code == 200, delete.text

        data = await resolve_memories(http_client, str(memory["id"]))

        assert data["memories"] == [{"id": memory["id"], "title": "Soft deleted"}]

    async def test_omitted_ids_param_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/memories/resolve")

        assert response.status_code == 400
        assert response.json()["error"] == "ids query param is required"

    async def test_malformed_ids_is_rejected(self, http_client):
        for value in ("abc", "1,,2", ""):
            response = await http_client.get("/api/v1/memories/resolve", params={"ids": value})
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be a comma-separated list of integers"
            )

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get("/api/v1/memories/resolve", params={"ids": too_many})

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"


class TestTaskTitleLookupContract:
    async def test_resolves_dependency_ids_across_plans(self, http_client):
        first_plan = await create_plan(http_client, "Lookup first plan")
        second_plan = await create_plan(http_client, "Lookup second plan")
        wanted = await create_task(http_client, first_plan, "First dependency")
        also_wanted = await create_task(http_client, second_plan, "Second dependency")

        data = await resolve_tasks(http_client, f"{wanted['id']},{also_wanted['id']}")

        assert data["tasks"] == [
            {"id": wanted["id"], "title": "First dependency"},
            {"id": also_wanted["id"], "title": "Second dependency"},
        ]

    async def test_omits_tasks_the_caller_cannot_read(self, http_client, monkeypatch):
        plan_id = await create_plan(http_client, "Lookup mine")
        mine = await create_task(http_client, plan_id, "Mine task")
        with acting_as_other(monkeypatch):
            other_plan = await create_plan(http_client, "Lookup theirs")
            theirs = await create_task(http_client, other_plan, "Their task")

        data = await resolve_tasks(http_client, f"{mine['id']},{theirs['id']}")

        assert data["tasks"] == [{"id": mine["id"], "title": "Mine task"}]

    async def test_ids_that_match_nothing_return_an_empty_list(self, http_client):
        plan_id = await create_plan(http_client, "Lookup populated")
        await create_task(http_client, plan_id, "Present task")

        data = await resolve_tasks(http_client, "999999")

        assert data["tasks"] == []

    async def test_omitted_ids_param_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/tasks/resolve")

        assert response.status_code == 400
        assert response.json()["error"] == "ids query param is required"

    async def test_single_task_route_is_unaffected(self, http_client):
        plan_id = await create_plan(http_client, "Lookup unaffected")
        task = await create_task(http_client, plan_id, "Unchanged route")

        response = await http_client.get(f"/api/v1/tasks/{task['id']}")

        assert response.status_code == 200
        assert response.json()["title"] == "Unchanged route"

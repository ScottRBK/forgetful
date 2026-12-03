"""Explicit id filtering for the memory and task REST lists.

Exercised unchanged against SQLite and PostgreSQL. The filter is additive: it
narrows the page the list endpoint already returns, so ownership, paging and
ordering keep their existing behaviour. Ids the caller cannot read are omitted
rather than reported, because a distinct error would disclose that they exist.
"""

from contextlib import contextmanager

from app.config.settings import settings


@contextmanager
def acting_as_other(monkeypatch):
    """Create rows owned by a second user through the same HTTP surface.

    Authentication is disabled in these test apps, so flipping the default user
    switches the owner of everything created inside the block.
    """
    with monkeypatch.context() as patch:
        patch.setattr(settings, "DEFAULT_USER_ID", "id-filter-other-owner")
        patch.setattr(settings, "DEFAULT_USER_EMAIL", "other@example.test")
        yield


async def create_memory(http_client, title: str) -> dict:
    response = await http_client.post("/api/v1/memories", json={
        "title": title,
        "content": f"{title} content",
        "context": "id filter contract",
        "keywords": ["id-filter"],
        "tags": ["id-filter"],
        "importance": 5,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def create_plan(http_client, title: str) -> int:
    project = await http_client.post("/api/v1/projects", json={
        "name": f"{title} project",
        "description": "id filter contract",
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


async def list_memories(http_client, **params) -> dict:
    response = await http_client.get("/api/v1/memories", params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def list_tasks(http_client, **params) -> dict:
    response = await http_client.get("/api/v1/tasks", params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return response.json()


class TestMemoryIdFilterContract:
    async def test_ids_returns_only_the_requested_memories(self, http_client):
        first = await create_memory(http_client, "First requested")
        second = await create_memory(http_client, "Not requested")
        third = await create_memory(http_client, "Third requested")

        data = await list_memories(http_client, ids=f"{first['id']},{third['id']}")

        assert [memory["title"] for memory in data["memories"]] == [
            "Third requested",
            "First requested",
        ]
        assert data["total"] == 2
        assert second["id"] not in [memory["id"] for memory in data["memories"]]

    async def test_ids_omits_memories_the_caller_cannot_read(self, http_client, monkeypatch):
        mine = await create_memory(http_client, "Mine")
        unrequested = await create_memory(http_client, "Mine but not requested")
        with acting_as_other(monkeypatch):
            theirs = await create_memory(http_client, "Theirs")

        data = await list_memories(http_client, ids=f"{mine['id']},{theirs['id']}")

        returned = [memory["id"] for memory in data["memories"]]
        assert returned == [mine["id"]]
        assert unrequested["id"] not in returned
        assert data["total"] == 1

    async def test_ids_that_match_nothing_return_an_empty_page(self, http_client):
        await create_memory(http_client, "Present")

        data = await list_memories(http_client, ids="999999")

        assert data["memories"] == []
        assert data["total"] == 0

    async def test_ids_is_paged_like_the_unfiltered_list(self, http_client):
        memories = [
            await create_memory(http_client, f"Paged {index}") for index in range(3)
        ]
        ids = ",".join(str(memory["id"]) for memory in memories)

        data = await list_memories(http_client, ids=ids, limit=1)

        assert len(data["memories"]) == 1
        assert data["total"] == 3
        assert data["limit"] == 1

    async def test_malformed_ids_is_rejected(self, http_client):
        for value in ("abc", "1,,2", ""):
            response = await http_client.get("/api/v1/memories", params={"ids": value})
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be a comma-separated list of integers"
            )

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get("/api/v1/memories", params={"ids": too_many})

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"


class TestTaskIdFilterContract:
    async def test_ids_returns_tasks_across_plans_without_a_plan_id(self, http_client):
        first_plan = await create_plan(http_client, "First plan")
        second_plan = await create_plan(http_client, "Second plan")
        wanted = await create_task(http_client, first_plan, "Wanted from first plan")
        await create_task(http_client, first_plan, "Unwanted")
        also_wanted = await create_task(http_client, second_plan, "Wanted from second plan")

        data = await list_tasks(http_client, ids=f"{wanted['id']},{also_wanted['id']}")

        assert sorted(task["id"] for task in data["tasks"]) == sorted(
            [wanted["id"], also_wanted["id"]],
        )
        assert data["total"] == 2

    async def test_ids_omits_tasks_the_caller_cannot_read(self, http_client, monkeypatch):
        plan_id = await create_plan(http_client, "Mine plan")
        mine = await create_task(http_client, plan_id, "Mine task")
        unrequested = await create_task(http_client, plan_id, "Mine but not requested")
        with acting_as_other(monkeypatch):
            other_plan = await create_plan(http_client, "Their plan")
            theirs = await create_task(http_client, other_plan, "Their task")

        data = await list_tasks(http_client, ids=f"{mine['id']},{theirs['id']}")

        returned = [task["id"] for task in data["tasks"]]
        assert returned == [mine["id"]]
        assert unrequested["id"] not in returned
        assert data["total"] == 1

    async def test_ids_that_match_nothing_return_an_empty_page(self, http_client):
        plan_id = await create_plan(http_client, "Populated plan")
        await create_task(http_client, plan_id, "Present task")

        data = await list_tasks(http_client, ids="999999")

        assert data["tasks"] == []
        assert data["total"] == 0

    async def test_ids_narrows_a_plan_scoped_page(self, http_client):
        plan_id = await create_plan(http_client, "Both plan")
        wanted = await create_task(http_client, plan_id, "Wanted")
        await create_task(http_client, plan_id, "Unwanted")

        data = await list_tasks(http_client, plan_id=plan_id, ids=str(wanted["id"]))

        assert [task["id"] for task in data["tasks"]] == [wanted["id"]]
        assert data["total"] == 1

    async def test_neither_plan_id_nor_ids_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/tasks")

        assert response.status_code == 400
        assert response.json()["error"] == "plan_id query param is required"

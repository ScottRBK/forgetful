"""Id to title resolution for memories, tasks, documents, code artifacts and files.

Exercised unchanged against SQLite and PostgreSQL. Every lookup is scoped to the
caller, so ids that are missing or owned by another user are omitted rather than
reported: a distinct error would disclose that they exist.
"""

import base64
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


async def create_document(http_client, title: str) -> dict:
    response = await http_client.post("/api/v1/documents", json={
        "title": title,
        "description": f"{title} description",
        "content": f"{title} content for title lookup contract.",
        "document_type": "text",
        "tags": ["lookup"],
    })
    assert response.status_code == 201, response.text
    return response.json()


async def create_code_artifact(http_client, title: str) -> dict:
    response = await http_client.post("/api/v1/code-artifacts", json={
        "title": title,
        "description": f"{title} description",
        "code": "def lookup():\n    return 1",
        "language": "python",
        "tags": ["lookup"],
    })
    assert response.status_code == 201, response.text
    return response.json()


async def create_file(http_client, filename: str) -> dict:
    response = await http_client.post("/api/v1/files", json={
        "filename": filename,
        "description": f"{filename} description",
        "data": base64.b64encode(b"title lookup contract").decode("utf-8"),
        "mime_type": "text/plain",
        "tags": ["lookup"],
    })
    assert response.status_code == 201, response.text
    return response.json()


async def resolve_documents(http_client, ids: str) -> dict:
    response = await http_client.get("/api/v1/documents/resolve", params={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


async def resolve_code_artifacts(http_client, ids: str) -> dict:
    response = await http_client.get("/api/v1/code-artifacts/resolve", params={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


async def resolve_files(http_client, ids: str) -> dict:
    response = await http_client.get("/api/v1/files/resolve", params={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


class TestMemoryTitleLookupContract:
    async def test_resolves_requested_ids_to_titles_in_request_order(self, http_client):
        first = await create_memory(http_client, "First resolved")
        await create_memory(http_client, "Not requested")
        third = await create_memory(http_client, "Third resolved")

        # Requested in reverse creation order, so this fails if the results
        # come back in database order instead of the requested order.
        data = await resolve_memories(http_client, f"{third['id']},{first['id']}")

        assert data["memories"] == [
            {"id": third["id"], "title": "Third resolved"},
            {"id": first["id"], "title": "First resolved"},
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

    async def test_exactly_one_hundred_ids_succeed(self, http_client):
        """The boundary itself is in range: clients batch at 100 and treat 400 as unavailable."""
        first = await create_memory(http_client, "Batch first")
        second = await create_memory(http_client, "Batch second")
        filler = ",".join(str(index) for index in range(900000, 900098))
        ids = f"{first['id']},{second['id']},{filler}"
        assert len(ids.split(",")) == 100

        response = await http_client.get("/api/v1/memories/resolve", params={"ids": ids})

        assert response.status_code == 200, response.text
        assert response.json()["memories"] == [
            {"id": first["id"], "title": "Batch first"},
            {"id": second["id"], "title": "Batch second"},
        ]

    async def test_repeated_id_in_list_is_returned_twice(self, http_client):
        """ids=2,1,2 resolves in place, twice: duplicates are preserved, not deduplicated."""
        first = await create_memory(http_client, "Repeat one")
        second = await create_memory(http_client, "Repeat two")

        data = await resolve_memories(
            http_client, f"{second['id']},{first['id']},{second['id']}",
        )

        assert data["memories"] == [
            {"id": second["id"], "title": "Repeat two"},
            {"id": first["id"], "title": "Repeat one"},
            {"id": second["id"], "title": "Repeat two"},
        ]

    async def test_resolve_routes_stay_available_with_writes_disabled(
        self, http_client, monkeypatch,
    ):
        """Resolve routes are GETs: the REST write gate must not refuse them."""
        monkeypatch.setattr(settings, "REST_WRITES_ENABLED", False)

        for path in (
            "/api/v1/memories/resolve",
            "/api/v1/tasks/resolve",
            "/api/v1/documents/resolve",
            "/api/v1/code-artifacts/resolve",
            "/api/v1/files/resolve",
        ):
            response = await http_client.get(path, params={"ids": "1"})
            assert response.status_code == 200, (path, response.text)

    async def test_out_of_range_ids_are_rejected(self, http_client):
        # The largest possible id is in range and simply matches nothing; one
        # past it, and any non-positive value, is rejected before the service
        # call instead of reaching the database driver as an overflow.
        in_range = await http_client.get(
            "/api/v1/memories/resolve", params={"ids": "2147483647"},
        )
        assert in_range.status_code == 200, in_range.text
        assert in_range.json() == {"memories": []}

        for value in ("2147483648", "999999999999999999999999", "0", "-1"):
            response = await http_client.get(
                "/api/v1/memories/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be between 1 and 2147483647"
            )

    async def test_repeated_ids_param_combines_all_occurrences(self, http_client):
        first = await create_memory(http_client, "First repeated")
        third = await create_memory(http_client, "Third repeated")

        response = await http_client.get(
            "/api/v1/memories/resolve",
            params=[("ids", str(third["id"])), ("ids", str(first["id"]))],
        )

        assert response.status_code == 200, response.text
        assert response.json()["memories"] == [
            {"id": third["id"], "title": "Third repeated"},
            {"id": first["id"], "title": "First repeated"},
        ]

    async def test_repeated_ids_param_values_count_together_towards_the_limit(
        self, http_client,
    ):
        first_occurrence = ",".join(str(index) for index in range(1, 61))
        second_occurrence = ",".join(str(index) for index in range(61, 102))

        response = await http_client.get(
            "/api/v1/memories/resolve",
            params=[("ids", first_occurrence), ("ids", second_occurrence)],
        )

        assert response.status_code == 400, response.text
        assert response.json()["error"] == "ids accepts at most 100 values"


class TestTaskTitleLookupContract:
    async def test_resolves_owned_task_ids_from_several_plans(self, http_client):
        first_plan = await create_plan(http_client, "Lookup first plan")
        second_plan = await create_plan(http_client, "Lookup second plan")
        wanted = await create_task(http_client, first_plan, "First plan task")
        also_wanted = await create_task(http_client, second_plan, "Second plan task")

        # Requested in reverse creation order, so this fails if the results
        # come back in database order instead of the requested order.
        data = await resolve_tasks(http_client, f"{also_wanted['id']},{wanted['id']}")

        assert data["tasks"] == [
            {"id": also_wanted["id"], "title": "Second plan task"},
            {"id": wanted["id"], "title": "First plan task"},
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

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get("/api/v1/tasks/resolve", params={"ids": too_many})

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"

    async def test_out_of_range_ids_are_rejected(self, http_client):
        in_range = await http_client.get(
            "/api/v1/tasks/resolve", params={"ids": "2147483647"},
        )
        assert in_range.status_code == 200, in_range.text
        assert in_range.json() == {"tasks": []}

        for value in ("2147483648", "999999999999999999999999", "0", "-1"):
            response = await http_client.get(
                "/api/v1/tasks/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be between 1 and 2147483647"
            )

    async def test_repeated_ids_param_combines_all_occurrences(self, http_client):
        first_plan = await create_plan(http_client, "Repeated first plan")
        second_plan = await create_plan(http_client, "Repeated second plan")
        wanted = await create_task(http_client, first_plan, "First repeated task")
        also_wanted = await create_task(http_client, second_plan, "Second repeated task")

        response = await http_client.get(
            "/api/v1/tasks/resolve",
            params=[("ids", str(also_wanted["id"])), ("ids", str(wanted["id"]))],
        )

        assert response.status_code == 200, response.text
        assert response.json()["tasks"] == [
            {"id": also_wanted["id"], "title": "Second repeated task"},
            {"id": wanted["id"], "title": "First repeated task"},
        ]

    async def test_single_task_route_is_unaffected(self, http_client):
        plan_id = await create_plan(http_client, "Lookup unaffected")
        task = await create_task(http_client, plan_id, "Unchanged route")

        response = await http_client.get(f"/api/v1/tasks/{task['id']}")

        assert response.status_code == 200
        assert response.json()["title"] == "Unchanged route"


class TestDocumentTitleLookupContract:
    async def test_resolves_requested_ids_to_titles_in_request_order(self, http_client):
        first = await create_document(http_client, "First resolved doc")
        await create_document(http_client, "Not requested doc")
        third = await create_document(http_client, "Third resolved doc")

        data = await resolve_documents(http_client, f"{third['id']},{first['id']}")

        assert data["documents"] == [
            {"id": third["id"], "title": "Third resolved doc"},
            {"id": first["id"], "title": "First resolved doc"},
        ]

    async def test_omits_ids_the_caller_cannot_read(self, http_client, monkeypatch):
        mine = await create_document(http_client, "Mine doc")
        with acting_as_other(monkeypatch):
            theirs = await create_document(http_client, "Theirs doc")

        data = await resolve_documents(http_client, f"{mine['id']},{theirs['id']},999999")

        assert data["documents"] == [{"id": mine["id"], "title": "Mine doc"}]

    async def test_ids_that_match_nothing_return_an_empty_list(self, http_client):
        await create_document(http_client, "Present doc")

        data = await resolve_documents(http_client, "999999")

        assert data["documents"] == []

    async def test_foreign_and_missing_ids_are_indistinguishable(self, http_client, monkeypatch):
        with acting_as_other(monkeypatch):
            theirs = await create_document(http_client, "Theirs doc")

        foreign_only = await http_client.get(
            "/api/v1/documents/resolve", params={"ids": str(theirs["id"])},
        )
        missing_only = await http_client.get(
            "/api/v1/documents/resolve", params={"ids": "999999"},
        )

        assert foreign_only.status_code == 200, foreign_only.text
        assert missing_only.status_code == 200, missing_only.text
        assert foreign_only.json() == {"documents": []}
        assert missing_only.json() == {"documents": []}
        assert foreign_only.json() == missing_only.json()

    async def test_returns_only_id_and_title(self, http_client):
        first = await create_document(http_client, "Minimal doc")

        data = await resolve_documents(http_client, str(first["id"]))

        assert data["documents"] == [{"id": first["id"], "title": "Minimal doc"}]
        assert set(data["documents"][0].keys()) == {"id", "title"}

    async def test_omitted_ids_param_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/documents/resolve")

        assert response.status_code == 400
        assert response.json()["error"] == "ids query param is required"

    async def test_empty_ids_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/documents/resolve", params={"ids": ""})

        assert response.status_code == 400
        assert response.json()["error"] == (
            "Invalid value for 'ids': must be a comma-separated list of integers"
        )

    async def test_malformed_ids_is_rejected(self, http_client):
        for value in ("abc", "1,,2"):
            response = await http_client.get(
                "/api/v1/documents/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be a comma-separated list of integers"
            )

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get(
            "/api/v1/documents/resolve", params={"ids": too_many},
        )

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"

    async def test_out_of_range_ids_are_rejected(self, http_client):
        in_range = await http_client.get(
            "/api/v1/documents/resolve", params={"ids": "2147483647"},
        )
        assert in_range.status_code == 200, in_range.text
        assert in_range.json() == {"documents": []}

        for value in ("2147483648", "999999999999999999999999", "0", "-1"):
            response = await http_client.get(
                "/api/v1/documents/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be between 1 and 2147483647"
            )

    async def test_repeated_ids_param_combines_all_occurrences(self, http_client):
        first = await create_document(http_client, "First repeated doc")
        third = await create_document(http_client, "Third repeated doc")

        response = await http_client.get(
            "/api/v1/documents/resolve",
            params=[("ids", str(third["id"])), ("ids", str(first["id"]))],
        )

        assert response.status_code == 200, response.text
        assert response.json()["documents"] == [
            {"id": third["id"], "title": "Third repeated doc"},
            {"id": first["id"], "title": "First repeated doc"},
        ]


class TestCodeArtifactTitleLookupContract:
    async def test_resolves_requested_ids_to_titles_in_request_order(self, http_client):
        first = await create_code_artifact(http_client, "First resolved artifact")
        await create_code_artifact(http_client, "Not requested artifact")
        third = await create_code_artifact(http_client, "Third resolved artifact")

        data = await resolve_code_artifacts(http_client, f"{third['id']},{first['id']}")

        assert data["code_artifacts"] == [
            {"id": third["id"], "title": "Third resolved artifact"},
            {"id": first["id"], "title": "First resolved artifact"},
        ]

    async def test_omits_ids_the_caller_cannot_read(self, http_client, monkeypatch):
        mine = await create_code_artifact(http_client, "Mine artifact")
        with acting_as_other(monkeypatch):
            theirs = await create_code_artifact(http_client, "Theirs artifact")

        data = await resolve_code_artifacts(
            http_client, f"{mine['id']},{theirs['id']},999999",
        )

        assert data["code_artifacts"] == [{"id": mine["id"], "title": "Mine artifact"}]

    async def test_ids_that_match_nothing_return_an_empty_list(self, http_client):
        await create_code_artifact(http_client, "Present artifact")

        data = await resolve_code_artifacts(http_client, "999999")

        assert data["code_artifacts"] == []

    async def test_foreign_and_missing_ids_are_indistinguishable(self, http_client, monkeypatch):
        with acting_as_other(monkeypatch):
            theirs = await create_code_artifact(http_client, "Theirs artifact")

        foreign_only = await http_client.get(
            "/api/v1/code-artifacts/resolve", params={"ids": str(theirs["id"])},
        )
        missing_only = await http_client.get(
            "/api/v1/code-artifacts/resolve", params={"ids": "999999"},
        )

        assert foreign_only.status_code == 200, foreign_only.text
        assert missing_only.status_code == 200, missing_only.text
        assert foreign_only.json() == {"code_artifacts": []}
        assert missing_only.json() == {"code_artifacts": []}
        assert foreign_only.json() == missing_only.json()

    async def test_returns_only_id_and_title(self, http_client):
        first = await create_code_artifact(http_client, "Minimal artifact")

        data = await resolve_code_artifacts(http_client, str(first["id"]))

        assert data["code_artifacts"] == [{"id": first["id"], "title": "Minimal artifact"}]
        assert set(data["code_artifacts"][0].keys()) == {"id", "title"}

    async def test_omitted_ids_param_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/code-artifacts/resolve")

        assert response.status_code == 400
        assert response.json()["error"] == "ids query param is required"

    async def test_empty_ids_is_rejected(self, http_client):
        response = await http_client.get(
            "/api/v1/code-artifacts/resolve", params={"ids": ""},
        )

        assert response.status_code == 400
        assert response.json()["error"] == (
            "Invalid value for 'ids': must be a comma-separated list of integers"
        )

    async def test_malformed_ids_is_rejected(self, http_client):
        for value in ("abc", "1,,2"):
            response = await http_client.get(
                "/api/v1/code-artifacts/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be a comma-separated list of integers"
            )

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get(
            "/api/v1/code-artifacts/resolve", params={"ids": too_many},
        )

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"

    async def test_out_of_range_ids_are_rejected(self, http_client):
        in_range = await http_client.get(
            "/api/v1/code-artifacts/resolve", params={"ids": "2147483647"},
        )
        assert in_range.status_code == 200, in_range.text
        assert in_range.json() == {"code_artifacts": []}

        for value in ("2147483648", "999999999999999999999999", "0", "-1"):
            response = await http_client.get(
                "/api/v1/code-artifacts/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be between 1 and 2147483647"
            )

    async def test_repeated_ids_param_combines_all_occurrences(self, http_client):
        first = await create_code_artifact(http_client, "First repeated artifact")
        third = await create_code_artifact(http_client, "Third repeated artifact")

        response = await http_client.get(
            "/api/v1/code-artifacts/resolve",
            params=[("ids", str(third["id"])), ("ids", str(first["id"]))],
        )

        assert response.status_code == 200, response.text
        assert response.json()["code_artifacts"] == [
            {"id": third["id"], "title": "Third repeated artifact"},
            {"id": first["id"], "title": "First repeated artifact"},
        ]


class TestFileTitleLookupContract:
    async def test_resolves_requested_ids_to_titles_in_request_order(self, http_client):
        first = await create_file(http_client, "first.txt")
        await create_file(http_client, "not-requested.txt")
        third = await create_file(http_client, "third.txt")

        data = await resolve_files(http_client, f"{third['id']},{first['id']}")

        assert data["files"] == [
            {"id": third["id"], "title": "third.txt"},
            {"id": first["id"], "title": "first.txt"},
        ]

    async def test_title_is_the_filename(self, http_client):
        created = await create_file(http_client, "diagram.png")

        data = await resolve_files(http_client, str(created["id"]))

        assert data["files"] == [{"id": created["id"], "title": "diagram.png"}]
        assert created["filename"] == "diagram.png"

    async def test_omits_ids_the_caller_cannot_read(self, http_client, monkeypatch):
        mine = await create_file(http_client, "mine.txt")
        with acting_as_other(monkeypatch):
            theirs = await create_file(http_client, "theirs.txt")

        data = await resolve_files(http_client, f"{mine['id']},{theirs['id']},999999")

        assert data["files"] == [{"id": mine["id"], "title": "mine.txt"}]

    async def test_ids_that_match_nothing_return_an_empty_list(self, http_client):
        await create_file(http_client, "present.txt")

        data = await resolve_files(http_client, "999999")

        assert data["files"] == []

    async def test_foreign_and_missing_ids_are_indistinguishable(self, http_client, monkeypatch):
        with acting_as_other(monkeypatch):
            theirs = await create_file(http_client, "theirs.txt")

        foreign_only = await http_client.get(
            "/api/v1/files/resolve", params={"ids": str(theirs["id"])},
        )
        missing_only = await http_client.get(
            "/api/v1/files/resolve", params={"ids": "999999"},
        )

        assert foreign_only.status_code == 200, foreign_only.text
        assert missing_only.status_code == 200, missing_only.text
        assert foreign_only.json() == {"files": []}
        assert missing_only.json() == {"files": []}
        assert foreign_only.json() == missing_only.json()

    async def test_returns_only_id_and_title_without_bytes(self, http_client):
        created = await create_file(http_client, "minimal.txt")

        data = await resolve_files(http_client, str(created["id"]))

        assert data["files"] == [{"id": created["id"], "title": "minimal.txt"}]
        assert set(data["files"][0].keys()) == {"id", "title"}

    async def test_omitted_ids_param_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/files/resolve")

        assert response.status_code == 400
        assert response.json()["error"] == "ids query param is required"

    async def test_empty_ids_is_rejected(self, http_client):
        response = await http_client.get("/api/v1/files/resolve", params={"ids": ""})

        assert response.status_code == 400
        assert response.json()["error"] == (
            "Invalid value for 'ids': must be a comma-separated list of integers"
        )

    async def test_malformed_ids_is_rejected(self, http_client):
        for value in ("abc", "1,,2"):
            response = await http_client.get(
                "/api/v1/files/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be a comma-separated list of integers"
            )

    async def test_ids_accepts_at_most_one_hundred_values(self, http_client):
        too_many = ",".join(str(index) for index in range(101))

        response = await http_client.get(
            "/api/v1/files/resolve", params={"ids": too_many},
        )

        assert response.status_code == 400
        assert response.json()["error"] == "ids accepts at most 100 values"

    async def test_out_of_range_ids_are_rejected(self, http_client):
        in_range = await http_client.get(
            "/api/v1/files/resolve", params={"ids": "2147483647"},
        )
        assert in_range.status_code == 200, in_range.text
        assert in_range.json() == {"files": []}

        for value in ("2147483648", "999999999999999999999999", "0", "-1"):
            response = await http_client.get(
                "/api/v1/files/resolve", params={"ids": value},
            )
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"] == (
                "Invalid value for 'ids': must be between 1 and 2147483647"
            )

    async def test_repeated_ids_param_combines_all_occurrences(self, http_client):
        first = await create_file(http_client, "first-repeated.txt")
        third = await create_file(http_client, "third-repeated.txt")

        response = await http_client.get(
            "/api/v1/files/resolve",
            params=[("ids", str(third["id"])), ("ids", str(first["id"]))],
        )

        assert response.status_code == 200, response.text
        assert response.json()["files"] == [
            {"id": third["id"], "title": "third-repeated.txt"},
            {"id": first["id"], "title": "first-repeated.txt"},
        ]

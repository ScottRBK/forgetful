"""A blank search reason must not reach the persisted activity trail.

Runs against PostgreSQL with read tracking on, so the assertion is on the row an
activity subscriber writes rather than on the in-process event. Each test starts
from an empty activity log, so the searched event is the only one there.
"""

import pytest

from tests.query_context_cases import seed_corpus

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]

SETTINGS_OVERRIDE = {
    "ACTIVITY_ENABLED": True,
    "ACTIVITY_TRACK_READS": True,
    "MEMORY_NUM_AUTO_LINK": 0,
}


async def only_queried_event(http_client) -> dict:
    response = await http_client.get(
        "/api/v1/activity",
        params={"entity_type": "memory", "action": "queried"},
    )
    assert response.status_code == 200, response.text
    events = response.json()["events"]
    assert len(events) == 1, events
    return events[0]


class TestQueryContextActivity:
    async def test_whitespace_only_context_is_stored_as_absent(
        self, http_client, wait_for_events,
    ):
        await seed_corpus(http_client)

        search = await http_client.post(
            "/api/v1/memories/search",
            json={"query": "retry policy", "query_context": "   \t ", "k": 2},
        )
        assert search.status_code == 200, search.text
        await wait_for_events()

        event = await only_queried_event(http_client)
        assert event["metadata"]["query"] == "retry policy"
        assert event["metadata"]["query_context"] is None

    async def test_supplied_context_is_stored_without_padding(
        self, http_client, wait_for_events,
    ):
        await seed_corpus(http_client)

        search = await http_client.post(
            "/api/v1/memories/search",
            json={
                "query": "cache invalidation",
                "query_context": "  Checking the invalidation contract  ",
                "k": 2,
            },
        )
        assert search.status_code == 200, search.text
        await wait_for_events()

        event = await only_queried_event(http_client)
        assert event["metadata"]["query"] == "cache invalidation"
        assert event["metadata"]["query_context"] == "Checking the invalidation contract"

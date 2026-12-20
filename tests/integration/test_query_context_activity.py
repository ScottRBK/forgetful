"""What the activity trail records as the reason for a search.

A search that had no reason to give must not leave a blank one behind. The
normalisation lives on the request model, so this asserts the emitted event
rather than the database row: the same payload is what an activity subscriber
persists.
"""

from uuid import uuid4

import pytest

from app.config.settings import settings
from app.models.activity_models import ActionType
from app.models.memory_models import MemoryCreate, MemoryQueryRequest


@pytest.fixture
def tracking_reads(monkeypatch):
    monkeypatch.setattr(settings, "ACTIVITY_TRACK_READS", True)


async def seed(service, user_id):
    await service.create_memory(
        user_id=user_id,
        memory_data=MemoryCreate(
            title="Webhook retries need exponential backoff",
            content="Retrying immediately after a failure amplifies load.",
            context="Retry policy for outbound delivery",
            keywords=["webhook", "backoff"],
            tags=["reliability"],
            importance=8,
        ),
    )


def queried_event(event_bus):
    events = [e for e in event_bus.collected_events if e.action == ActionType.QUERIED]
    assert len(events) == 1, events
    return events[0]


@pytest.mark.asyncio
async def test_whitespace_only_context_is_recorded_as_absent(
    test_memory_service_with_event_bus, tracking_reads,
):
    """A blank context must not be stored as though the caller gave a reason."""
    service, event_bus = test_memory_service_with_event_bus
    user_id = uuid4()
    await seed(service, user_id)

    await service.query_memory(
        user_id=user_id,
        memory_query=MemoryQueryRequest(query="retry policy", query_context=" \t\n "),
    )

    event = queried_event(event_bus)
    assert event.metadata["query_context"] is None
    assert event.metadata["query"] == "retry policy"


@pytest.mark.asyncio
async def test_supplied_context_is_recorded_without_surrounding_whitespace(
    test_memory_service_with_event_bus, tracking_reads,
):
    """A real reason is still recorded, so the fix cannot hide one."""
    service, event_bus = test_memory_service_with_event_bus
    user_id = uuid4()
    await seed(service, user_id)

    await service.query_memory(
        user_id=user_id,
        memory_query=MemoryQueryRequest(
            query="retry policy",
            query_context="  Debugging flaky webhook deliveries  ",
        ),
    )

    event = queried_event(event_bus)
    assert event.metadata["query_context"] == "Debugging flaky webhook deliveries"

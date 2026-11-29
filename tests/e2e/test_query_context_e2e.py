"""Optional search context over the PostgreSQL backend."""

import pytest

from app.config.settings import settings
from tests.query_context_cases import QueryContextCases, RecordingReranker

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture
def recording_reranker(postgres_app, monkeypatch):
    """Swap in a recorder so the rerank query string can be asserted directly."""
    monkeypatch.setattr(settings, "RERANKING_ENABLED", True)
    monkeypatch.setattr(settings, "MEMORY_NUM_AUTO_LINK", 0)
    repo = postgres_app.memory_service.memory_repo
    original = repo.rerank_adapter
    recorder = RecordingReranker()
    repo.rerank_adapter = recorder
    try:
        yield recorder
    finally:
        repo.rerank_adapter = original


class TestQueryContextE2E(QueryContextCases):
    pass

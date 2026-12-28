"""Integration tests for the query-side embedding instruction setting.

These run against an in-memory SQLite stack with recording adapters. They prove
both halves of the asymmetry: the embedder receives the composed text and the
reranker receives the raw query.
"""

import hashlib
import random
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.config.settings import Settings, settings
from app.models.memory_models import Memory, MemoryCreate
from app.protocols.embedding_protocol import EmbeddingsAdapter
from app.repositories.sqlite.memory_repository import SqliteMemoryRepository
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.services.re_embedding_service import ReEmbeddingService
from app.utils.embedding_helpers import build_embedding_text

INSTRUCTION = "Instruct: Retrieve memories relevant to the query\nQuery: {query}"


class RecordingEmbeddings(EmbeddingsAdapter):
    """Record every text handed to the provider.

    Query composition is inherited from the protocol, so recording
    ``generate_embedding`` shows exactly what a real adapter would send.
    """

    def __init__(self, dimensions: int = 384):
        self.dimensions = dimensions
        self.texts: list[str] = []

    async def generate_embedding(self, text: str) -> list[float]:
        self.texts.append(text)
        seed = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        vector = [rng.random() for _ in range(self.dimensions)]
        magnitude = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / magnitude for value in vector]


class RecordingReranker:
    def __init__(self):
        self.queries: list[str] = []

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        self.queries.append(query)
        return [(index, 1.0 - index * 0.01) for index in range(len(documents))]


async def _create_user(db_adapter, user_id):
    now = datetime.now(UTC).isoformat()
    async with db_adapter.system_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, external_id, name, email, created_at, updated_at) "
                "VALUES (:id, :external_id, :name, :email, :created_at, :updated_at)",
            ),
            {
                "id": str(user_id),
                "external_id": f"ext-{user_id}",
                "name": "Query Instruction User",
                "email": "query-instruction@example.com",
                "created_at": now,
                "updated_at": now,
            },
        )


@pytest.fixture
async def search_stack(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE", "SQLite")
    monkeypatch.setattr(settings, "SQLITE_MEMORY", True)
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 384)
    monkeypatch.setattr(settings, "HYBRID_SEARCH_ENABLED", False)
    monkeypatch.setattr(settings, "RERANKING_ENABLED", True)
    monkeypatch.setattr(settings, "DENSE_SEARCH_CANDIDATES", 10)

    db_adapter = SqliteDatabaseAdapter()
    await db_adapter.init_db()
    embeddings = RecordingEmbeddings()
    reranker = RecordingReranker()
    repo = SqliteMemoryRepository(
        db_adapter=db_adapter,
        embedding_adapter=embeddings,
        rerank_adapter=reranker,
    )

    user_id = uuid4()
    await _create_user(db_adapter, user_id)
    for index in range(3):
        await repo.create_memory(
            user_id=user_id,
            memory=MemoryCreate(
                title=f"Memory {index}",
                content=f"Filler content number {index} about databases and caches.",
                context="query instruction test",
                keywords=["database"],
                tags=["test"],
                importance=7,
            ),
        )

    # Document embeddings happened during setup; only search calls remain.
    embeddings.texts.clear()

    try:
        yield repo, embeddings, reranker, user_id
    finally:
        try:
            await db_adapter.dispose()
        except Exception:  # noqa: BLE001 - in-memory teardown is best effort
            pass


async def _search(repo, user_id, query: str):
    return await repo.search_scored(
        user_id=user_id,
        query=query,
        query_context="",
        k=1,
        importance_threshold=None,
        project_ids=None,
        exclude_ids=None,
    )


@pytest.mark.asyncio
async def test_embedder_receives_composed_query(search_stack, monkeypatch):
    repo, embeddings, _reranker, user_id = search_stack
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)

    await _search(repo, user_id, "database caching")

    # The stub must exercise the protocol's composition, not its own copy.
    assert "generate_query_embedding" not in RecordingEmbeddings.__dict__
    assert embeddings.texts == [INSTRUCTION.replace("{query}", "database caching")]


@pytest.mark.asyncio
async def test_reranker_receives_raw_query(search_stack, monkeypatch):
    repo, embeddings, reranker, user_id = search_stack
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)

    await _search(repo, user_id, "database caching")

    assert embeddings.texts == [INSTRUCTION.replace("{query}", "database caching")]
    assert reranker.queries == ["database caching"]


@pytest.mark.asyncio
async def test_empty_instruction_keeps_todays_query_text(search_stack, monkeypatch):
    repo, embeddings, reranker, user_id = search_stack
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", "")

    await _search(repo, user_id, "  database caching  ")

    # The embedder has always received the stripped query, the reranker the raw one.
    assert embeddings.texts == ["database caching"]
    assert reranker.queries == ["  database caching  "]


@pytest.mark.asyncio
async def test_query_with_braces_is_substituted_literally(search_stack, monkeypatch):
    repo, embeddings, reranker, user_id = search_stack
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)
    query = "keep {query} and {braces}"

    await _search(repo, user_id, query)

    assert embeddings.texts == [INSTRUCTION.replace("{query}", query)]
    assert reranker.queries == [query]


def test_settings_reject_template_without_placeholder():
    with pytest.raises(ValidationError, match=r"\{query\}"):
        Settings(EMBEDDING_QUERY_INSTRUCTION="Instruct: search only")


@pytest.mark.asyncio
async def test_missing_placeholder_fails_before_embedding(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", "Instruct: search only")
    embeddings = RecordingEmbeddings()

    with pytest.raises(ValueError, match=r"\{query\}"):
        await _search_missing_placeholder(embeddings)

    assert embeddings.texts == []


async def _search_missing_placeholder(embeddings):
    from app.utils.embedding_helpers import generate_query_embedding

    return await generate_query_embedding(embeddings, text="database caching")


def _make_memory(memory_id: int = 1) -> Memory:
    return Memory(
        id=memory_id,
        title="Test memory",
        content="Content that is re-embedded",
        context="re-embedding test",
        keywords=["test"],
        tags=["test"],
        importance=7,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_re_embedding_never_applies_query_instruction(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)

    memory = _make_memory()
    repo = AsyncMock()
    repo.count_all_memories.return_value = 1
    repo.get_memories_for_reembedding.side_effect = [[memory], []]
    repo.validate_embedding_count.return_value = True
    repo.validate_embedding_dimensions.return_value = True
    repo.validate_search_works.return_value = True
    embeddings = RecordingEmbeddings()

    await ReEmbeddingService(repo, embeddings, batch_size=20).re_embed_all()

    assert embeddings.texts == [build_embedding_text(memory)]
    assert all(not value.startswith("Instruct:") for value in embeddings.texts)


# --- Structural adapters: the Protocol is satisfied without inheriting it ----


class StructuralEmbeddings:
    """Only ``generate_embedding`` exists: no query method, no inheritance."""

    def __init__(self, dimensions: int = 384):
        self.dimensions = dimensions
        self.texts: list[str] = []

    async def generate_embedding(self, text: str) -> list[float]:
        self.texts.append(text)
        seed = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        vector = [rng.random() for _ in range(self.dimensions)]
        magnitude = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / magnitude for value in vector]


class OwnQueryEmbeddings(StructuralEmbeddings):
    """Exposes its own query method, which must win over configured composition."""

    def __init__(self, dimensions: int = 384):
        super().__init__(dimensions)
        self.query_texts: list[str] = []

    async def generate_query_embedding(self, text: str) -> list[float]:
        self.query_texts.append(text)
        return await self.generate_embedding(f"OWN:{text}")


@pytest.fixture
async def structural_stack(search_stack, monkeypatch):
    """Same database and corpus as ``search_stack``, structural adapter swapped in.

    Document rows were embedded by the recording adapter; swapping the adapter only
    changes what the next search sends, which is the behaviour under test.
    """
    repo, _old, reranker, user_id = search_stack
    structural = StructuralEmbeddings()
    repo.embedding_adapter = structural
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)
    try:
        yield repo, structural, reranker, user_id
    finally:
        repo.embedding_adapter = _old


@pytest.mark.asyncio
async def test_structural_adapter_searches_and_gets_the_instruction(structural_stack):
    """No inheritance, no query method, still composition rather than AttributeError."""
    repo, embeddings, reranker, user_id = structural_stack
    assert EmbeddingsAdapter not in type(embeddings).__mro__
    assert not hasattr(embeddings, "generate_query_embedding")

    results = await _search(repo, user_id, "database caching")

    assert results
    assert embeddings.texts == [INSTRUCTION.replace("{query}", "database caching")]
    assert reranker.queries == ["database caching"]


@pytest.mark.asyncio
async def test_adapter_own_query_method_wins_over_configuration(search_stack, monkeypatch):
    """An adapter that supplies its own query embedding is used unchanged."""
    repo, _old, _reranker, user_id = search_stack
    own = OwnQueryEmbeddings()
    repo.embedding_adapter = own
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)
    try:
        await _search(repo, user_id, "database caching")
    finally:
        repo.embedding_adapter = _old

    assert own.query_texts == ["database caching"]
    assert own.texts == ["OWN:database caching"]
    assert not INSTRUCTION.split("{query}")[0].strip().endswith(own.texts[0])


@pytest.mark.asyncio
async def test_structural_adapter_skill_search_applies_instruction(
    search_stack, monkeypatch,
):
    """The skill search path composes through the same helper, not the adapter."""
    from app.models.skill_models import SkillCreate
    from app.repositories.sqlite.skill_repository import SqliteSkillRepository

    repo, _old, _reranker, user_id = search_stack
    skill_repo = SqliteSkillRepository(
        db_adapter=repo.db_adapter,
        embedding_adapter=_old,
        rerank_adapter=_reranker,
    )
    await skill_repo.create_skill(
        user_id=user_id,
        skill_data=SkillCreate(
            name="cache-tuning", description="Tune cache behaviour",
            content="# Cache tuning\nSteps here.", tags=["cache"],
        ),
    )

    structural = StructuralEmbeddings()
    skill_repo.embedding_adapter = structural
    monkeypatch.setattr(settings, "EMBEDDING_QUERY_INSTRUCTION", INSTRUCTION)

    results = await skill_repo.search_skills(user_id=user_id, query="cache tuning")

    assert results
    assert structural.texts == [INSTRUCTION.replace("{query}", "cache tuning")]

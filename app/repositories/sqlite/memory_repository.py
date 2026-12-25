"""Memory repository for SQLite data access operations with sqlite-vec integration
"""
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import sqlite_vec
from sqlalchemy import bindparam, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, NoResultFound, SQLAlchemyError
from sqlalchemy.orm import aliased, selectinload

from app.config.logging_config import logging
from app.config.settings import settings
from app.exceptions import NotFoundError
from app.models.graph_models import GraphProjectionEntry
from app.models.memory_models import (
    Memory,
    MemoryCreate,
    MemoryScore,
    MemoryTitleEntry,
    MemoryUpdate,
)
from app.protocols.embedding_protocol import EmbeddingsAdapter
from app.repositories.embeddings.reranker_adapter import RerankAdapter
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import (
    CodeArtifactsTable,
    DocumentsTable,
    FilesTable,
    MemoryLinkTable,
    MemoryTable,
    ProjectsTable,
    SkillsTable,
    memory_code_artifact_association,
    memory_document_association,
    memory_file_association,
    memory_project_association,
    memory_skill_association,
)
from app.utils.embedding_helpers import (
    build_contextual_query,
    build_embedding_text,
    build_memory_text,
    generate_query_embedding,
)
from app.utils.keyword_query import (
    build_keyword_query,
    is_identifier_query,
    to_fts5_match,
)
from app.utils.rank_fusion import TieBreak, reciprocal_rank_fusion
from app.utils.text_folding import fold_ascii

logger = logging.getLogger(__name__)


class SqliteMemoryRepository:
    """Repository for Memory entity operations in SQLite with sqlite-vec integration

    Key differences from Postgres:
    - Embeddings stored in separate vec_memories virtual table
    - Vector similarity search uses sqlite-vec's vec_distance_cosine()
    - UUIDs stored as strings
    - No RLS - user isolation via WHERE clauses
    """

    def __init__(
            self,
            db_adapter: SqliteDatabaseAdapter,
            embedding_adapter: EmbeddingsAdapter,
            rerank_adapter: RerankAdapter | None = None,
    ):
        self.db_adapter = db_adapter
        self.embedding_adapter = embedding_adapter
        self.rerank_adapter = rerank_adapter

    @staticmethod
    def _memory_search_selectinloads():
        return (
            selectinload(MemoryTable.linked_memories),
            selectinload(MemoryTable.linking_memories),
            selectinload(MemoryTable.projects),
            selectinload(MemoryTable.code_artifacts),
            selectinload(MemoryTable.documents),
            selectinload(MemoryTable.files),
        )

    async def search(
        self,
        user_id: UUID,
        query: str,
        query_context: str | None,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[Memory]:
        """Search by vector similarity, then optionally rerank candidates."""
        return [memory for memory, _ in await self.search_scored(
            user_id=user_id,
            query=query,
            query_context=query_context,
            k=k,
            importance_threshold=importance_threshold,
            project_ids=project_ids,
            exclude_ids=exclude_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )]

    async def search_scored(
        self,
        user_id: UUID,
        query: str,
        query_context: str | None,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[Memory, MemoryScore]]:
        """Search by vector similarity, then optionally rerank candidates (with scores)."""
        if settings.HYBRID_SEARCH_ENABLED:
            return await self._hybrid_search_scored(
                user_id=user_id,
                query=query,
                query_context=query_context,
                k=k,
                importance_threshold=importance_threshold,
                project_ids=project_ids,
                exclude_ids=exclude_ids,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )

        if settings.RERANKING_ENABLED:
            candidates_to_return = settings.DENSE_SEARCH_CANDIDATES
        else:
            candidates_to_return = k

        dense_candidates = await self.semantic_search_scored(
            user_id=user_id,
            query=query,
            k=candidates_to_return,
            importance_threshold=importance_threshold,
            project_ids=project_ids,
            exclude_ids=exclude_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )

        if not dense_candidates or not settings.RERANKING_ENABLED or len(dense_candidates) <= k:
            return [
                (m, MemoryScore(memory_id=m.id, similarity=1.0 - d))
                for m, d in dense_candidates
            ]

        documents = []
        for memory, _distance in dense_candidates:
            memory_text = build_memory_text(memory)
            documents.append(memory_text)

        # The query instruction is embedding-only; rerankers receive the raw query.
        if query_context:
            rerank_query = build_contextual_query(query=query, context=query_context)
        else:
            rerank_query = query

        ranked = await self.rerank_adapter.rerank(query=rerank_query, documents=documents)

        return [
            (
                dense_candidates[idx][0],
                MemoryScore(
                    memory_id=dense_candidates[idx][0].id,
                    similarity=1.0 - dense_candidates[idx][1],
                    rerank_score=float(score),
                ),
            )
            for idx, score in ranked[:k]
        ]

    async def _hybrid_search_scored(
        self,
        user_id: UUID,
        query: str,
        query_context: str | None,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[Memory, MemoryScore]]:
        query_text = query.strip()
        embeddings = await self._generate_query_embeddings(query_text)
        embedding_bytes = sqlite_vec.serialize_float32(embeddings)

        dense_k = max(k, settings.DENSE_SEARCH_CANDIDATES)
        sparse_k = max(k, settings.SPARSE_SEARCH_CANDIDATES)

        dense_candidates = await self._dense_scored(
            user_id=user_id,
            embedding_bytes=embedding_bytes,
            k=dense_k,
            importance_threshold=importance_threshold,
            project_ids=project_ids,
            exclude_ids=exclude_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )

        keyword_candidates: list[tuple[Memory, int]] = []
        try:
            keyword_candidates = await self.keyword_search_scored(
                user_id=user_id,
                query=query,
                k=sparse_k,
                importance_threshold=importance_threshold,
                project_ids=project_ids,
                exclude_ids=exclude_ids,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
        except SQLAlchemyError as exc:
            logger.warning("keyword leg failed, falling back to dense only", exc_info=exc)

        dense_ids = [memory.id for memory, _ in dense_candidates]
        keyword_ids = [memory.id for memory, _ in keyword_candidates]
        tie_break: TieBreak = "keyword" if is_identifier_query(query_text) else "dense"
        fused = reciprocal_rank_fusion(
            [dense_ids, keyword_ids],
            settings.RRF_K,
            tie_break=tie_break,
        )
        fusion_by_id = dict(fused)
        keyword_rank_by_id = {memory.id: rank for memory, rank in keyword_candidates}

        pool_limit = settings.DENSE_SEARCH_CANDIDATES if settings.RERANKING_ENABLED else k
        pool_ids = [memory_id for memory_id, _ in fused[:pool_limit]]

        memory_by_id: dict[int, Memory] = {
            memory.id: memory for memory, _ in dense_candidates
        }
        for memory, _rank in keyword_candidates:
            memory_by_id.setdefault(memory.id, memory)

        distance_by_id = await self._distances_for_ids(
            user_id=user_id,
            embedding_bytes=embedding_bytes,
            ids=pool_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )

        pool_memories = [memory_by_id[mid] for mid in pool_ids if mid in memory_by_id]

        if not settings.RERANKING_ENABLED or len(pool_memories) <= k:
            return [
                (
                    memory,
                    MemoryScore(
                        memory_id=memory.id,
                        similarity=1.0 - distance_by_id.get(memory.id, 1.0),
                        keyword_rank=keyword_rank_by_id.get(memory.id),
                        fusion_score=fusion_by_id.get(memory.id),
                    ),
                )
                for memory in pool_memories[:k]
            ]

        documents = [build_memory_text(memory) for memory in pool_memories]
        # The query instruction is embedding-only; rerankers receive the raw query.
        if query_context:
            rerank_query = build_contextual_query(query=query, context=query_context)
        else:
            rerank_query = query

        ranked = await self.rerank_adapter.rerank(query=rerank_query, documents=documents)

        return [
            (
                pool_memories[idx],
                MemoryScore(
                    memory_id=pool_memories[idx].id,
                    similarity=1.0 - distance_by_id.get(pool_memories[idx].id, 1.0),
                    rerank_score=float(score),
                    keyword_rank=keyword_rank_by_id.get(pool_memories[idx].id),
                    fusion_score=fusion_by_id.get(pool_memories[idx].id),
                ),
            )
            for idx, score in ranked[:k]
        ]

    @staticmethod
    def _memory_filter_sql(
        params: dict[str, Any],
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> str:
        sql_parts: list[str] = []
        if obsolete_only:
            sql_parts.append(" AND m.is_obsolete = 1")
        elif not include_obsolete:
            sql_parts.append(" AND m.is_obsolete = 0")
        if importance_threshold:
            sql_parts.append(" AND m.importance >= :importance_threshold")
            params["importance_threshold"] = importance_threshold

        if project_ids:
            sql_parts.append(
                """
                    AND EXISTS (
                        SELECT 1 FROM memory_project_association mpa
                        WHERE mpa.memory_id = m.id
                        AND mpa.project_id IN ({}))
                    """.format(",".join(f":project_{i}" for i in range(len(project_ids)))),  # noqa: S608
            )
            for i, proj_id in enumerate(project_ids):
                params[f"project_{i}"] = proj_id

        if exclude_ids:
            sql_parts.append(
                " AND m.id NOT IN ({})".format(",".join(f":exclude_{i}" for i in range(len(exclude_ids)))),
            )
            for i, excl_id in enumerate(exclude_ids):
                params[f"exclude_{i}"] = excl_id

        return "".join(sql_parts)

    async def keyword_search_scored(
        self,
        user_id: UUID,
        query: str,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[Memory, int]]:
        kq = build_keyword_query(query)
        if kq.is_empty:
            return []

        match_expr = to_fts5_match(kq)
        async with self.db_adapter.session(user_id) as session:
            params: dict[str, Any] = {
                "user_id": str(user_id),
                "match": match_expr,
                "k": k,
            }
            filter_sql = self._memory_filter_sql(
                params,
                importance_threshold,
                project_ids,
                exclude_ids,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
            sql_parts = [
                """
                SELECT m.id
                FROM memories_fts f
                JOIN memories m ON m.id = f.rowid
                WHERE memories_fts MATCH :match
                  AND m.user_id = :user_id
                """,
                filter_sql,
                """
                ORDER BY bm25(memories_fts)
                LIMIT :k
                """,
            ]
            sql_query = "".join(sql_parts)
            result = await session.execute(text(sql_query), params)
            rows = result.fetchall()
            if not rows:
                return []

            memory_ids = [row[0] for row in rows]
            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id.in_(memory_ids))
                .options(*self._memory_search_selectinloads())
            )
            result = await session.execute(stmt)
            memories_orm = result.scalars().all()
            memory_dict = {m.id: m for m in memories_orm}
            ordered = [memory_dict[mid] for mid in memory_ids if mid in memory_dict]
            return [
                (Memory.model_validate(memory), rank)
                for rank, memory in enumerate(ordered, start=1)
            ]

    async def _distances_for_ids(
        self,
        user_id: UUID,
        embedding_bytes: bytes,
        ids: list[int],
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> dict[int, float]:
        if not ids:
            return {}

        async with self.db_adapter.session(user_id) as session:
            params: dict[str, Any] = {
                "user_id": str(user_id),
                "query_embedding": embedding_bytes,
                "memory_ids": ids,
            }
            obsolete_clause = (
                "AND m.is_obsolete = 1" if obsolete_only
                else "" if include_obsolete else "AND m.is_obsolete = 0"
            )
            sql_parts = [
                """
                SELECT m.id, vec_distance_cosine(vm.embedding, :query_embedding) AS distance
                FROM memories m
                INNER JOIN vec_memories vm ON m.id = vm.memory_id
                WHERE m.user_id = :user_id
                """,
                f"                  {obsolete_clause}\n" if obsolete_clause else "",
                """
                  AND m.id IN :memory_ids
                """,
            ]
            stmt = text("".join(sql_parts)).bindparams(bindparam("memory_ids", expanding=True))
            result = await session.execute(stmt, params)
            return {row[0]: float(row[1]) for row in result.fetchall()}

    async def _dense_scored(
        self,
        user_id: UUID,
        embedding_bytes: bytes,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[Memory, float]]:
        async with self.db_adapter.session(user_id) as session:
            params: dict[str, Any] = {
                "user_id": str(user_id),
                "query_embedding": embedding_bytes,
                "k": k,
            }
            filter_sql = self._memory_filter_sql(
                params,
                importance_threshold,
                project_ids,
                exclude_ids,
                include_obsolete=include_obsolete,
                obsolete_only=obsolete_only,
            )
            sql_parts = [
                """
                SELECT m.id, vec_distance_cosine(vm.embedding, :query_embedding) AS distance
                FROM memories m
                INNER JOIN vec_memories vm ON m.id = vm.memory_id
                WHERE m.user_id = :user_id
                """,
                filter_sql,
                """
                ORDER BY distance
                LIMIT :k
                """,
            ]
            sql_query = "".join(sql_parts)
            result = await session.execute(text(sql_query), params)
            rows = result.fetchall()
            if not rows:
                return []

            memory_ids = [row[0] for row in rows]
            distance_by_id = {row[0]: float(row[1]) for row in rows}

            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id.in_(memory_ids))
                .options(*self._memory_search_selectinloads())
            )
            result = await session.execute(stmt)
            memories_orm = result.scalars().all()
            memory_dict = {m.id: m for m in memories_orm}
            ordered_memories = [memory_dict[mid] for mid in memory_ids if mid in memory_dict]

            return [
                (Memory.model_validate(memory), distance_by_id[memory.id])
                for memory in ordered_memories
            ]

    async def semantic_search(
        self,
        user_id: UUID,
        query: str,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[Memory]:
        return [memory for memory, _ in await self.semantic_search_scored(
            user_id=user_id,
            query=query,
            k=k,
            importance_threshold=importance_threshold,
            project_ids=project_ids,
            exclude_ids=exclude_ids,
            include_obsolete=include_obsolete,
            obsolete_only=obsolete_only,
        )]

    async def semantic_search_scored(
        self,
        user_id: UUID,
        query: str,
        k: int,
        importance_threshold: int | None,
        project_ids: list[int] | None,
        exclude_ids: list[int] | None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[Memory, float]]:
        """Perform semantic search using vector similarity with sqlite-vec."""
        query_text = query.strip()
        embeddings = await self._generate_query_embeddings(query_text)

        # Serialize embeddings for sqlite-vec
        embedding_bytes = sqlite_vec.serialize_float32(embeddings)

        # Build the SQL query using sqlite-vec's vec_distance_cosine
        # We need to join with vec_memories virtual table for vector similarity
        async with self.db_adapter.session(user_id) as session:
            # Base query with vector similarity
            sql_parts = [
                """
                SELECT m.id, m.user_id, m.title, m.content, m.context, m.keywords, m.tags,
                       m.importance, m.is_obsolete, m.obsolete_reason, m.superseded_by,
                       m.obsoleted_at, m.created_at, m.updated_at,
                       vec_distance_cosine(vm.embedding, :query_embedding) AS distance
                FROM memories m
                INNER JOIN vec_memories vm ON m.id = vm.memory_id
                WHERE m.user_id = :user_id
                """,
            ]

            # Build parameters
            params = {"user_id": str(user_id), "query_embedding": embedding_bytes, "k": k}

            if obsolete_only:
                sql_parts.append(" AND m.is_obsolete = 1")
            elif not include_obsolete:
                sql_parts.append(" AND m.is_obsolete = 0")

            # Apply importance filter
            if importance_threshold:
                sql_parts.append(" AND m.importance >= :importance_threshold")
                params["importance_threshold"] = importance_threshold

            # Apply project filter
            if project_ids:
                sql_parts.append(
                    """
                    AND EXISTS (
                        SELECT 1 FROM memory_project_association mpa
                        WHERE mpa.memory_id = m.id
                        AND mpa.project_id IN ({})
                    )
                    """.format(",".join(f":project_{i}" for i in range(len(project_ids)))),  # noqa: S608 — safe: builds :named param placeholders, not user input
                )
                for i, proj_id in enumerate(project_ids):
                    params[f"project_{i}"] = proj_id

            # Apply exclude filter
            if exclude_ids:
                sql_parts.append(
                    " AND m.id NOT IN ({})".format(",".join(f":exclude_{i}" for i in range(len(exclude_ids)))),
                )
                for i, excl_id in enumerate(exclude_ids):
                    params[f"exclude_{i}"] = excl_id

            # Add vector similarity ordering and limit
            sql_parts.append(
                """
                ORDER BY distance
                LIMIT :k
                """,
            )

            # Execute raw SQL query
            sql_query = "".join(sql_parts)
            result = await session.execute(text(sql_query), params)
            rows = result.fetchall()

            if not rows:
                return []

            memory_ids = [row[0] for row in rows]
            distance_by_id = {row[0]: float(row[-1]) for row in rows}

            # Load full Memory objects with relationships
            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id.in_(memory_ids))
                .options(
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                )
            )

            result = await session.execute(stmt)
            memories_orm = result.scalars().all()

            # Preserve the order from vector similarity search
            memory_dict = {m.id: m for m in memories_orm}
            ordered_memories = [memory_dict[mid] for mid in memory_ids if mid in memory_dict]

            return [
                (Memory.model_validate(memory), distance_by_id[memory.id])
                for memory in ordered_memories
            ]

    async def create_memory(self, user_id: UUID, memory: MemoryCreate) -> Memory:
        """Create a new memory in SQLite with vector storage

        Args:
            user_id: User ID,
            memory: MemoryCreate object containing the data for the memory that is
                    to be created

        Returns:
            Created Memory Object
        """
        embeddings_text = build_embedding_text(memory_data=memory)
        embeddings = await self._generate_embeddings(text=embeddings_text)

        async with self.db_adapter.session(user_id) as session:
            memory_data = memory.model_dump(exclude={"project_ids", "code_artifact_ids", "document_ids", "file_ids", "skill_ids"})
            # Note: No embedding column in MemoryTable for SQLite
            new_memory = MemoryTable(**memory_data, user_id=str(user_id))
            session.add(new_memory)
            await session.flush()

            # Store embedding in vec_memories virtual table
            embedding_bytes = sqlite_vec.serialize_float32(embeddings)
            await session.execute(
                text("INSERT INTO vec_memories (memory_id, embedding) VALUES (:memory_id, :embedding)"),
                {"memory_id": str(new_memory.id), "embedding": embedding_bytes},
            )

            if memory.project_ids:
                await self._link_projects(session, new_memory, memory.project_ids, user_id)
            if memory.code_artifact_ids:
                await self._link_code_artifacts(session, new_memory, memory.code_artifact_ids, user_id)
            if memory.document_ids:
                await self._link_documents(session, new_memory, memory.document_ids, user_id)
            if memory.file_ids:
                await self._link_files(session, new_memory, memory.file_ids, user_id)
            if memory.skill_ids:
                await self._link_skills(session, new_memory, memory.skill_ids, user_id)

            # Re-query with selectinload to ensure all relationships are properly loaded
            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id == new_memory.id)
                .options(
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                    selectinload(MemoryTable.skills),
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                )
            )
            result = await session.execute(stmt)
            new_memory = result.scalar_one()

            return Memory.model_validate(new_memory)

    async def update_memory(
        self,
        user_id: UUID,
        memory_id: int,
        updated_memory: MemoryUpdate,
        existing_memory: Memory,
        search_fields_changed: bool,
    ) -> Memory:
        """Update a memory

        Args:
            user_id: User ID
            memory_id: Memory ID
            updated_memory: MemoryUpdate object containing the changes to be applied
            existing_memory: Existing Memory object
            search_fields_changed: Whether search-relevant fields changed (requires embedding update)

        Returns:
            Updated Memory object

        Raises:
            NotFoundError: If memory not found
        """
        async with self.db_adapter.session(user_id) as session:

            update_data = updated_memory.model_dump(
                exclude_unset=True, exclude={"project_ids", "code_artifact_ids", "document_ids", "file_ids", "skill_ids"},
            )

            update_data["updated_at"] = datetime.now(UTC)

            # Update embedding if search fields changed
            if search_fields_changed:
                merged_memory = existing_memory.model_copy(update=update_data)
                embedding_text = build_embedding_text(memory_data=merged_memory)
                embeddings = await self._generate_embeddings(embedding_text)

                # Update vec_memories table
                embedding_bytes = sqlite_vec.serialize_float32(embeddings)
                await session.execute(
                    text("UPDATE vec_memories SET embedding = :embedding WHERE memory_id = :memory_id"),
                    {"embedding": embedding_bytes, "memory_id": str(memory_id)},
                )

            stmt = (
                update(MemoryTable)
                .where(MemoryTable.user_id == str(user_id), MemoryTable.id == memory_id)
                .values(**update_data)
                .returning(MemoryTable)
            )

            try:
                result = await session.execute(stmt)
                memory_orm = result.scalar_one()

                # Handle relationship updates if provided
                if updated_memory.project_ids is not None:
                    await session.refresh(memory_orm, attribute_names=["id", "projects"])
                    memory_orm.projects.clear()
                    if updated_memory.project_ids:
                        await self._link_projects(session, memory_orm, updated_memory.project_ids, user_id)

                if updated_memory.code_artifact_ids is not None:
                    await session.refresh(memory_orm, attribute_names=["id", "code_artifacts"])
                    memory_orm.code_artifacts.clear()
                    if updated_memory.code_artifact_ids:
                        await self._link_code_artifacts(session, memory_orm, updated_memory.code_artifact_ids, user_id)

                if updated_memory.document_ids is not None:
                    await session.refresh(memory_orm, attribute_names=["id", "documents"])
                    memory_orm.documents.clear()
                    if updated_memory.document_ids:
                        await self._link_documents(session, memory_orm, updated_memory.document_ids, user_id)

                if updated_memory.file_ids is not None:
                    await session.refresh(memory_orm, attribute_names=["id", "files"])
                    memory_orm.files.clear()
                    if updated_memory.file_ids:
                        await self._link_files(session, memory_orm, updated_memory.file_ids, user_id)

                if updated_memory.skill_ids is not None:
                    await session.refresh(memory_orm, attribute_names=["id", "skills"])
                    memory_orm.skills.clear()
                    if updated_memory.skill_ids:
                        await self._link_skills(session, memory_orm, updated_memory.skill_ids, user_id)

                # Re-query with selectinload to ensure all relationships are properly loaded
                stmt = (
                    select(MemoryTable)
                    .where(MemoryTable.id == memory_id)
                    .options(
                        selectinload(MemoryTable.projects),
                        selectinload(MemoryTable.code_artifacts),
                        selectinload(MemoryTable.documents),
                        selectinload(MemoryTable.files),
                        selectinload(MemoryTable.skills),
                        selectinload(MemoryTable.linked_memories),
                        selectinload(MemoryTable.linking_memories),
                    )
                )
                result = await session.execute(stmt)
                memory_orm = result.scalar_one()

                return Memory.model_validate(memory_orm)

            except NoResultFound:
                raise NotFoundError(f"Memory with id {memory_id} not found")

    async def get_memory_by_id(self, user_id: UUID, memory_id: int) -> Memory:
        """Retrieves memory by ID

        Args:
            user_id: User ID
            memory_id: Id of the memory to be returned

        Returns:
            Memory object or None if not found
        """
        memory_orm = await self.get_memory_table_by_id(user_id=user_id, memory_id=memory_id)

        if memory_orm:
            return Memory.model_validate(memory_orm)
        raise NotFoundError(f"Memory with id {memory_id} not found")

    async def get_memory_table_by_id(self, user_id: UUID, memory_id: int) -> MemoryTable:
        """Retrieves memory by ID

        Args:
            user_id: User ID
            memory_id: Id of the memory to be returned

        Returns:
            Memory Table object or None if not found
        """
        stmt = (
            select(MemoryTable)
            .where(MemoryTable.user_id == str(user_id), MemoryTable.id == memory_id)
            .options(
                selectinload(MemoryTable.projects),
                selectinload(MemoryTable.linked_memories),
                selectinload(MemoryTable.linking_memories),
                selectinload(MemoryTable.code_artifacts),
                selectinload(MemoryTable.documents),
                selectinload(MemoryTable.files),
                selectinload(MemoryTable.skills),
            )
        )

        async with self.db_adapter.session(user_id) as session:
            result = await session.execute(stmt)
            memory_orm = result.scalar_one_or_none()

            if memory_orm:
                return memory_orm
            raise NotFoundError(f"Memory with id {memory_id} not found")

    async def mark_obsolete(self, user_id: UUID, memory_id: int, reason: str, superseded_by: int | None = None) -> bool:
        """Mark a memory as obsolete (soft delete)

        Args:
            user_id: User ID
            memory_id: Memory ID to mark as obsolete
            reason: Why the memory is being made obsolete
            superseded_by: ID of the new memory that supersedes this one (optional)

        Returns:
            True if successfully marked obsolete

        Raises:
            NotFoundError: If memory not found or doesn't belong to user
            NotFoundError: If superseded_by memory not found or doesn't belong to user
        """
        async with self.db_adapter.session(user_id) as session:
            if superseded_by:
                superseding_stmt = select(MemoryTable).where(
                    MemoryTable.user_id == str(user_id), MemoryTable.id == superseded_by,
                )
                superseding_result = await session.execute(superseding_stmt)
                if not superseding_result.scalar_one_or_none():
                    raise NotFoundError(f"Superseding memory {superseded_by} not found")

            stmt = (
                update(MemoryTable)
                .where(MemoryTable.user_id == str(user_id), MemoryTable.id == memory_id)
                .values(
                    is_obsolete=True,
                    obsolete_reason=reason,
                    superseded_by=superseded_by,
                    obsoleted_at=datetime.now(UTC),
                )
                .returning(MemoryTable)
            )

            result = await session.execute(stmt)
            obsoleted_memory = result.scalar_one_or_none()

            if not obsoleted_memory:
                raise NotFoundError(f"Memory {memory_id} not found")

            return True

    async def restore_obsolete(self, user_id: UUID, memory_id: int) -> bool:
        """Clear obsolescence and return the memory to active search.

        Returns True only when exactly one obsolete row was updated.
        """
        async with self.db_adapter.session(user_id) as session:
            stmt = (
                update(MemoryTable)
                .where(
                    MemoryTable.user_id == str(user_id),
                    MemoryTable.id == memory_id,
                    MemoryTable.is_obsolete.is_(True),
                )
                .values(
                    is_obsolete=False,
                    obsolete_reason=None,
                    superseded_by=None,
                    obsoleted_at=None,
                )
                .returning(MemoryTable)
            )
            result = await session.execute(stmt)
            restored = result.scalar_one_or_none()
            return restored is not None

    async def find_similar_memories(self, user_id: UUID, memory_id: int, max_links: int) -> list[Memory]:
        return [m for m, _ in await self.find_similar_memories_scored(
            user_id=user_id,
            memory_id=memory_id,
            max_links=max_links,
        )]

    async def find_similar_memories_scored(
        self,
        user_id: UUID,
        memory_id: int,
        max_links: int,
    ) -> list[tuple[Memory, float]]:
        async with self.db_adapter.session(user_id) as session:
            # vec_memories has no user_id, so ownership is checked against memories:
            # another user's embedding must never be used as the query vector.
            embedding_result = await session.execute(
                text(
                    "SELECT embedding FROM vec_memories WHERE memory_id = :memory_id "
                    "AND EXISTS (SELECT 1 FROM memories WHERE id = :memory_pk AND user_id = :user_id)",
                ),
                {"memory_id": str(memory_id), "memory_pk": memory_id, "user_id": str(user_id)},
            )
            embedding_row = embedding_result.fetchone()
            if not embedding_row:
                raise NotFoundError(f"Memory {memory_id} not found or has no embedding")

            source_embedding = embedding_row[0]
            max_distance = 1 - settings.MEMORY_SIMILARITY_THRESHOLD

            sql_query = """
                SELECT m.id, vec_distance_cosine(vm.embedding, :source_embedding) AS distance
                FROM memories m
                INNER JOIN vec_memories vm ON m.id = vm.memory_id
                WHERE m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND m.id != :memory_id
                  AND vec_distance_cosine(vm.embedding, :source_embedding) <= :max_distance
                ORDER BY distance
                LIMIT :max_links
            """

            result = await session.execute(
                text(sql_query),
                {
                    "user_id": str(user_id),
                    "memory_id": memory_id,
                    "source_embedding": source_embedding,
                    "max_distance": max_distance,
                    "max_links": max_links,
                },
            )
            rows = result.fetchall()
            if not rows:
                return []

            memory_ids = [row[0] for row in rows]
            similarity_by_id = {row[0]: 1.0 - float(row[1]) for row in rows}

            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id.in_(memory_ids))
                .options(
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                )
            )

            result = await session.execute(stmt)
            memories_orm = result.scalars().all()

            memory_dict = {m.id: m for m in memories_orm}
            ordered_memories = [memory_dict[mid] for mid in memory_ids if mid in memory_dict]

            return [
                (Memory.model_validate(memory), similarity_by_id[memory.id])
                for memory in ordered_memories
            ]

    async def find_obsolete_matches(
        self,
        user_id: UUID,
        memory_id: int,
        limit: int,
        min_similarity: float,
    ) -> list[tuple[Memory, float]]:
        async with self.db_adapter.session(user_id) as session:
            # vec_memories has no user_id, so ownership is checked against memories:
            # another user's embedding must never be used as the query vector.
            embedding_result = await session.execute(
                text(
                    "SELECT embedding FROM vec_memories WHERE memory_id = :memory_id "
                    "AND EXISTS (SELECT 1 FROM memories WHERE id = :memory_pk AND user_id = :user_id)",
                ),
                {"memory_id": str(memory_id), "memory_pk": memory_id, "user_id": str(user_id)},
            )
            embedding_row = embedding_result.fetchone()
            if not embedding_row:
                return []

            source_embedding = embedding_row[0]
            max_distance = 1.0 - min_similarity

            sql_query = """
                SELECT m.id, vec_distance_cosine(vm.embedding, :source_embedding) AS distance
                FROM memories m
                INNER JOIN vec_memories vm ON m.id = vm.memory_id
                WHERE m.user_id = :user_id AND m.is_obsolete = 1 AND m.id != :memory_id
                  AND vec_distance_cosine(vm.embedding, :source_embedding) <= :max_distance
                ORDER BY distance
                LIMIT :limit
            """
            params = {
                "user_id": str(user_id),
                "memory_id": memory_id,
                "source_embedding": source_embedding,
                "max_distance": max_distance,
                "limit": limit,
            }

            result = await session.execute(text(sql_query), params)
            rows = result.fetchall()
            if not rows:
                return []

            memory_ids = [row[0] for row in rows]
            similarity_by_id = {row[0]: 1.0 - float(row[1]) for row in rows}

            stmt = (
                select(MemoryTable)
                .where(MemoryTable.id.in_(memory_ids))
                .options(
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                )
            )
            result = await session.execute(stmt)
            memories_orm = result.scalars().all()
            memory_dict = {m.id: m for m in memories_orm}
            ordered_memories = [memory_dict[mid] for mid in memory_ids if mid in memory_dict]

            return [
                (Memory.model_validate(memory), similarity_by_id[memory.id])
                for memory in ordered_memories
            ]

    async def get_linked_memories(
        self,
        user_id: UUID,
        memory_id: int,
        project_ids: list[int] | None,
        max_links: int = 5,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[Memory]:
        """Get memories linked to a specific memory (1-hop neighbors)

        Args:
            user_id: User ID,
            memory_id: Memory ID of the memory to retrieve linked memories for
            max_links: Maximum number of linked memories to return
            project_ids: Optional to filter linked memories for projects

        Returns:
            List of linked Memory objects
        """
        stmt = (
            select(MemoryTable)
            .join(
                MemoryLinkTable,
                or_(
                    (MemoryLinkTable.source_id == memory_id) & (MemoryLinkTable.target_id == MemoryTable.id),
                    (MemoryLinkTable.target_id == memory_id) & (MemoryLinkTable.source_id == MemoryTable.id),
                ),
            )
            .options(
                selectinload(MemoryTable.projects),
                selectinload(MemoryTable.linked_memories),
                selectinload(MemoryTable.linking_memories),
                selectinload(MemoryTable.code_artifacts),
                selectinload(MemoryTable.documents),
                selectinload(MemoryTable.files),
            )
            .where(
                MemoryTable.user_id == str(user_id),
                MemoryTable.id != memory_id,
                *(
                    [MemoryTable.is_obsolete.is_(True)]
                    if obsolete_only
                    else []
                    if include_obsolete
                    else [MemoryTable.is_obsolete.is_(False)]
                ),
            )
        )

        if project_ids:
            stmt = stmt.join(MemoryTable.projects).where(ProjectsTable.id.in_(project_ids)).distinct()

        stmt = stmt.order_by(MemoryTable.importance.desc()).limit(max_links)

        async with self.db_adapter.session(user_id=user_id) as session:
            try:

                result = await session.execute(stmt)
                memories_orm = result.scalars().all()
                return [Memory.model_validate(memory) for memory in memories_orm]

            except NoResultFound:
                raise NotFoundError(f"No linked memories retrieved for {memory_id}")

    async def create_link(
        self,
        user_id: UUID,
        source_id: int,
        target_id: int,
    ) -> MemoryLinkTable:
        """Creates a bidirectional link between two memories

        Args:
            user_id: User ID,
            source_id: Source memory ID
            target_id: Target memory ID

        Returns:
            Memory Link ORM

        Raises:
            NotFoundError: If source or target memory not found
            IntegrityError: If link already exists
        """
        async with self.db_adapter.session(user_id) as session:
            # Both endpoints must belong to this user. session.get() has no user
            # filter, so it would accept (and so reveal the existence of) another
            # user's memory ids and let a link be written across users.
            owned_result = await session.execute(
                select(MemoryTable.id).where(
                    MemoryTable.user_id == str(user_id),
                    MemoryTable.id.in_([source_id, target_id]),
                ),
            )
            owned_ids = set(owned_result.scalars().all())

            if source_id not in owned_ids:
                raise NotFoundError(f"Source memory with id {source_id} not found")

            if target_id not in owned_ids:
                raise NotFoundError(f"Target memory with id {target_id} not found")

            # Swap IDs if needed to ensure no duplicates
            link_source_id = source_id
            link_target_id = target_id
            if source_id > target_id:
                link_source_id, link_target_id = target_id, source_id

            logger.info(
                "Creating memory link",
                extra={
                    "user_id": str(user_id),
                    "source_id": link_source_id,
                    "target_id": link_target_id,
                },
            )

            link = MemoryLinkTable(source_id=link_source_id, target_id=link_target_id, user_id=str(user_id))

            session.add(link)
            try:
                await session.flush()
                await session.refresh(link)
                logger.info(
                    "Created link between memories",
                    extra={"user_id": str(user_id), "source_id": link_source_id, "target_id": link_target_id},
                )
                return link
            except IntegrityError:
                logger.warning(
                    "Memory link already existed",
                    extra={"user_id": str(user_id), "source_id": link_source_id, "target_id": link_target_id},
                )
                await session.rollback()
                raise

    async def create_links_batch(self, user_id: UUID, source_id: int, target_ids: list[int]) -> list[int]:
        """Create multiple links from one memory to many others

        Args:
            user_id: User ID
            source_id: Source memory ID
            target_ids: List of target memories IDs to link the source memory to

        Returns:
           List of Memory ID's that the memory has been linked with
        """
        if not target_ids:
            return []

        links_created = []

        for target_id in target_ids:
            if source_id == target_id:
                continue
            try:
                await self.create_link(user_id=user_id, source_id=source_id, target_id=target_id)
                links_created.append(target_id)
            except (IntegrityError, NotFoundError):
                # Skip duplicates and invalid target IDs
                continue

        logger.info("Memory links created", extra={"user_id": str(user_id), "source_id": source_id, "links_created": links_created})

        return links_created

    async def unlink_memories(
            self,
            user_id: UUID,
            source_id: int,
            target_id: int,
    ) -> bool:
        """Remove bidirectional link between two memories.

        Args:
            user_id: User ID for isolation
            source_id: Source memory ID
            target_id: Target memory ID to unlink

        Returns:
            True if link was removed, False if link didn't exist
        """
        from sqlalchemy import and_, delete, or_

        async with self.db_adapter.session(user_id) as session:
            # Delete both directions (source→target and target→source)
            stmt = delete(MemoryLinkTable).where(
                MemoryLinkTable.user_id == str(user_id),
                or_(
                    and_(
                        MemoryLinkTable.source_id == source_id,
                        MemoryLinkTable.target_id == target_id,
                    ),
                    and_(
                        MemoryLinkTable.source_id == target_id,
                        MemoryLinkTable.target_id == source_id,
                    ),
                ),
            )
            result = await session.execute(stmt)
            await session.commit()

            deleted = result.rowcount > 0
            logger.info("Memory link removed", extra={
                "user_id": str(user_id),
                "source_id": source_id,
                "target_id": target_id,
                "deleted": deleted,
            })

            return deleted

    async def get_memory_links_incident_to(
        self,
        user_id: UUID,
        memory_ids: list[int],
        project_ids: list[int] | None = None,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> list[tuple[int, int]]:
        """Get memory-to-memory links touching any of ``memory_ids`` (graph overview).

        A graph overview pages over memories, so filtering links by the page's own
        ids hides every link whose endpoints land on different pages. This returns
        each link once if either endpoint is on the page, while requiring BOTH
        endpoints to fall inside the caller's filtered memory set: same user, not
        obsolete, and in the requested projects. Those are the same conditions
        ``list_memories`` applies, so an emitted edge never points outside the
        pagination the client is walking.

        Args:
            user_id: User ID for ownership filtering
            memory_ids: Memory IDs on the current page
            project_ids: Optional project filter applied to both endpoints

        Returns:
            List of (source_id, target_id) tuples, direction as stored
        """
        if not memory_ids:
            return []
        source = aliased(MemoryTable)
        target = aliased(MemoryTable)
        conditions = [
            MemoryLinkTable.user_id == str(user_id),
            source.user_id == str(user_id),
            target.user_id == str(user_id),
        ]
        if obsolete_only:
            conditions.append(source.is_obsolete.is_(True))
            conditions.append(target.is_obsolete.is_(True))
        elif not include_obsolete:
            conditions.append(source.is_obsolete.is_(False))
            conditions.append(target.is_obsolete.is_(False))
        if project_ids:
            for endpoint in (source, target):
                conditions.append(
                    select(memory_project_association.c.memory_id).where(
                        memory_project_association.c.memory_id == endpoint.id,
                        memory_project_association.c.project_id.in_(project_ids),
                    ).exists(),
                )
        try:
            async with self.db_adapter.session(user_id) as session:
                stmt = (
                    select(MemoryLinkTable.source_id, MemoryLinkTable.target_id)
                    .join(source, source.id == MemoryLinkTable.source_id)
                    .join(target, target.id == MemoryLinkTable.target_id)
                    .where(
                        *conditions,
                        or_(
                            MemoryLinkTable.source_id.in_(memory_ids),
                            MemoryLinkTable.target_id.in_(memory_ids),
                        ),
                    )
                )
                rows = (await session.execute(stmt)).all()
                return [(row[0], row[1]) for row in rows]
        except SQLAlchemyError as e:
            logger.error(
                "Error getting incident memory links",
                extra={"user_id": str(user_id), "error": str(e)},
            )
            raise

    async def list_memories(
            self,
            user_id: UUID,
            limit: int,
            offset: int = 0,
            project_ids: list[int] | None = None,
            include_obsolete: bool = False,
            obsolete_only: bool = False,
            sort_by: str = "created_at",
            sort_order: str = "desc",
            tags: list[str] | None = None,
            importance_min: int | None = None,
            created_since: datetime | None = None,
            q: str | None = None,
            importance_max: int | None = None,
            updated_from: datetime | None = None,
            updated_to: datetime | None = None,
    ) -> tuple[list[Memory], int]:
        """Get memories with pagination, sorting, and filtering.

        Args:
            user_id: User ID for ownership filtering
            limit: Maximum number of memories to return
            offset: Skip N results for pagination
            project_ids: Optional filter to only retrieve memories from specific projects
            include_obsolete: Include soft-deleted memories (default False)
            sort_by: Sort field - created_at, updated_at, importance, title, project_name
            sort_order: Sort direction - asc, desc
            tags: Filter by ANY of these tags (OR logic)
            importance_min: Minimum importance score (optional)
            created_since: Inclusive creation timestamp floor (UTC-aware)
            q: Literal substring filter over title, content and context (optional)
            importance_max: Maximum importance score (optional)
            updated_from: Inclusive updated-at floor, normalized to UTC (optional)
            updated_to: Inclusive updated-at ceiling, normalized to UTC (optional)

        Returns:
            Tuple of (memories, total_count) where total_count is count before pagination
        """
        from app.repositories.sqlite.sqlite_tables import memory_project_association

        # Build base conditions
        conditions = [MemoryTable.user_id == str(user_id)]

        # Conditional obsolete filter
        if obsolete_only:
            conditions.append(MemoryTable.is_obsolete.is_(True))
        elif not include_obsolete:
            conditions.append(MemoryTable.is_obsolete.is_(False))

        if importance_min is not None:
            conditions.append(MemoryTable.importance >= importance_min)

        if importance_max is not None:
            conditions.append(MemoryTable.importance <= importance_max)

        if created_since is not None:
            conditions.append(MemoryTable.created_at >= created_since.astimezone(UTC))

        if updated_from is not None:
            conditions.append(MemoryTable.updated_at >= updated_from.astimezone(UTC))

        if updated_to is not None:
            conditions.append(MemoryTable.updated_at <= updated_to.astimezone(UTC))

        if q is not None:
            folded_q = fold_ascii(q)
            conditions.append(
                or_(
                    func.instr(func.lower(MemoryTable.title), folded_q) > 0,
                    func.instr(func.lower(MemoryTable.content), folded_q) > 0,
                    func.instr(func.lower(MemoryTable.context), folded_q) > 0,
                ),
            )

        # Tag filter: OR over the JSON array via json_each. json_each only fails
        # inside FTS content views (see sqlite_adapter.py).
        if tags:
            tag_values = func.json_each(MemoryTable.tags).table_valued("value")
            conditions.append(
                select(1).select_from(tag_values).where(tag_values.c.value.in_(tags)).exists(),
            )

        # Apply project filter if provided
        if project_ids:
            project_filter = select(memory_project_association.c.memory_id).where(
                memory_project_association.c.memory_id == MemoryTable.id,
                memory_project_association.c.project_id.in_(project_ids),
            ).exists()
            conditions.append(project_filter)

        # Build main query with eager loading
        stmt = (
            select(MemoryTable)
            .options(
                selectinload(MemoryTable.projects),
                selectinload(MemoryTable.linked_memories),
                selectinload(MemoryTable.linking_memories),
                selectinload(MemoryTable.code_artifacts),
                selectinload(MemoryTable.documents),
                selectinload(MemoryTable.files),
                selectinload(MemoryTable.skills),
            )
            .where(*conditions)
        )

        # Dynamic sorting
        sort_column_map = {
            "created_at": MemoryTable.created_at,
            "updated_at": MemoryTable.updated_at,
            "importance": MemoryTable.importance,
            "title": MemoryTable.title,
        }
        sort_column = sort_column_map.get(sort_by, MemoryTable.created_at)
        order = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        # Tie-break on id to keep ordering deterministic when timestamps are equal
        id_tiebreak = MemoryTable.id.desc() if sort_order == "desc" else MemoryTable.id.asc()
        if sort_by == "importance":
            stmt = stmt.order_by(order, MemoryTable.created_at.desc(), MemoryTable.id.desc())
        elif sort_by == "project_name":
            project_name_key = (
                select(func.min(ProjectsTable.name))
                .select_from(ProjectsTable)
                .join(
                    memory_project_association,
                    memory_project_association.c.project_id == ProjectsTable.id,
                )
                .where(
                    memory_project_association.c.memory_id == MemoryTable.id,
                    ProjectsTable.user_id == MemoryTable.user_id,
                )
                .correlate(MemoryTable)
                .scalar_subquery()
            )
            project_order = (
                project_name_key.desc() if sort_order == "desc" else project_name_key.asc()
            )
            stmt = stmt.order_by(project_order.nulls_last(), id_tiebreak)
        else:
            stmt = stmt.order_by(order, id_tiebreak)

        # Apply pagination in SQL so one page costs one page
        stmt = stmt.offset(offset).limit(limit)

        # Build count query (same conditions, no limit/offset)
        count_stmt = select(func.count()).select_from(MemoryTable).where(*conditions)

        async with self.db_adapter.session(user_id) as session:
            total = await session.scalar(count_stmt)

            result = await session.execute(stmt)
            memories = result.scalars().all()

            logger.info("Retrieved recent memories", extra={
                "user_id": str(user_id),
                "count": len(memories),
                "total": total,
                "limit": limit,
                "offset": offset,
                "project_filtered": project_ids is not None,
                "include_obsolete": include_obsolete,
                "sort_by": sort_by,
                "sort_order": sort_order,
                "tags_filter": tags,
            })

            return [Memory.model_validate(m) for m in memories], total

    async def _link_projects(self, session, memory: MemoryTable, project_ids: list[int], user_id: UUID) -> None:
        """Link memory to projects"""
        stmt = select(ProjectsTable).where(
            ProjectsTable.id.in_(project_ids), ProjectsTable.user_id == str(user_id),
        )
        result = await session.execute(stmt)
        projects = result.scalars().all()

        found_ids = {p.id for p in projects}
        missing_ids = set(project_ids) - found_ids
        if missing_ids:
            raise NotFoundError(f"Projects not found: {missing_ids}")

        await session.run_sync(lambda sync_session: memory.projects.extend(projects))

    async def _link_code_artifacts(self, session, memory: MemoryTable, code_artifact_ids: list[int], user_id: UUID) -> None:
        """Link memory to code artifacts"""
        stmt = select(CodeArtifactsTable).where(
            CodeArtifactsTable.id.in_(code_artifact_ids), CodeArtifactsTable.user_id == str(user_id),
        )
        result = await session.execute(stmt)
        artifacts = result.scalars().all()

        found_ids = {a.id for a in artifacts}
        missing_ids = set(code_artifact_ids) - found_ids
        if missing_ids:
            raise NotFoundError(f"Code artifacts not found: {missing_ids}")

        await session.run_sync(lambda sync_session: memory.code_artifacts.extend(artifacts))

    async def _link_documents(self, session, memory: MemoryTable, document_ids: list[int], user_id: UUID) -> None:
        """Link memory to documents"""
        stmt = select(DocumentsTable).where(
            DocumentsTable.id.in_(document_ids), DocumentsTable.user_id == str(user_id),
        )
        result = await session.execute(stmt)
        documents = result.scalars().all()

        found_ids = {d.id for d in documents}
        missing_ids = set(document_ids) - found_ids
        if missing_ids:
            raise NotFoundError(f"Documents not found: {missing_ids}")

        await session.run_sync(lambda sync_session: memory.documents.extend(documents))

    async def _link_files(self, session, memory: MemoryTable, file_ids: list[int], user_id: UUID) -> None:
        """Link memory to files"""
        stmt = select(FilesTable).where(
            FilesTable.id.in_(file_ids), FilesTable.user_id == str(user_id),
        )
        result = await session.execute(stmt)
        files = result.scalars().all()

        found_ids = {f.id for f in files}
        missing_ids = set(file_ids) - found_ids
        if missing_ids:
            raise NotFoundError(f"Files not found: {missing_ids}")

        await session.run_sync(lambda sync_session: memory.files.extend(files))

    async def _link_skills(self, session, memory: MemoryTable, skill_ids: list[int], user_id: UUID) -> None:
        """Link memory to skills"""
        stmt = select(SkillsTable).where(
            SkillsTable.id.in_(skill_ids), SkillsTable.user_id == str(user_id),
        )
        result = await session.execute(stmt)
        skills = result.scalars().all()

        found_ids = {s.id for s in skills}
        missing_ids = set(skill_ids) - found_ids
        if missing_ids:
            raise ValueError(f"skill_ids: Skills not found: {sorted(missing_ids)}")

        await session.run_sync(lambda sync_session: memory.skills.extend(skills))

    # ============ Re-embedding support methods ============

    async def count_all_memories(self) -> int:
        """Count all memories, including obsolete ones, across all users."""
        async with self.db_adapter.system_session() as session:
            result = await session.execute(
                text("SELECT COUNT(*) FROM memories"),
            )
            return result.scalar()

    async def get_memories_for_reembedding(self, limit: int, offset: int) -> list[Memory]:
        """Fetch all memories, including obsolete ones, in batches ordered by id."""
        async with self.db_adapter.system_session() as session:
            stmt = (
                select(MemoryTable)
                .options(
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                )
                .order_by(MemoryTable.id.asc())
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            memories_orm = result.scalars().all()
            return [Memory.model_validate(m) for m in memories_orm]

    async def reset_embedding_storage(self) -> None:
        """Drop and recreate vec_memories table with current EMBEDDING_DIMENSIONS"""
        async with self.db_adapter.system_session() as session:
            await session.execute(text("DROP TABLE IF EXISTS vec_memories"))
            await session.execute(
                text(f"""
                    CREATE VIRTUAL TABLE vec_memories USING vec0(
                        memory_id TEXT PRIMARY KEY,
                        embedding FLOAT[{settings.EMBEDDING_DIMENSIONS}]
                    )
                """),
            )
            logger.info("Recreated vec_memories table", extra={
                "dimensions": settings.EMBEDDING_DIMENSIONS,
            })

    async def bulk_update_embeddings(self, updates: list[tuple[int, list[float]]]) -> None:
        """Write new embeddings for a batch of memory IDs into vec_memories"""
        async with self.db_adapter.system_session() as session:
            for memory_id, embedding in updates:
                embedding_bytes = sqlite_vec.serialize_float32(embedding)
                await session.execute(
                    text("INSERT INTO vec_memories (memory_id, embedding) VALUES (:memory_id, :embedding)"),
                    {"memory_id": str(memory_id), "embedding": embedding_bytes},
                )

    # ---- Targeted (user-scoped) rebuild support, never resets vec storage ----

    def _build_targeted_rebuild_filter(
        self,
        user_id: UUID,
        memory_ids: list[int] | None,
        project_id: int | None,
    ):
        """Shared SQLAlchemy filter for targeted rebuild count/select queries."""
        conditions = [
            MemoryTable.user_id == str(user_id),
            MemoryTable.is_obsolete.is_(False),
        ]
        if memory_ids:
            conditions.append(MemoryTable.id.in_(memory_ids))
        stmt = select(MemoryTable).where(*conditions)
        if project_id is not None:
            stmt = stmt.join(MemoryTable.projects).where(
                ProjectsTable.id == project_id,
                ProjectsTable.user_id == str(user_id),
            )
        return stmt

    async def count_memories_for_targeted_rebuild(
        self,
        user_id: UUID,
        memory_ids: list[int] | None = None,
        project_id: int | None = None,
    ) -> int:
        from sqlalchemy import func
        async with self.db_adapter.system_session() as session:
            base = self._build_targeted_rebuild_filter(
                user_id=user_id,
                memory_ids=memory_ids,
                project_id=project_id,
            )
            count_stmt = select(func.count()).select_from(base.subquery())
            return (await session.execute(count_stmt)).scalar() or 0

    async def get_memories_for_targeted_rebuild(
        self,
        user_id: UUID,
        limit: int,
        after_id: int | None = None,
        memory_ids: list[int] | None = None,
        project_id: int | None = None,
    ) -> list[Memory]:
        async with self.db_adapter.system_session() as session:
            stmt = self._build_targeted_rebuild_filter(
                user_id=user_id,
                memory_ids=memory_ids,
                project_id=project_id,
            )
            if after_id is not None:
                stmt = stmt.where(MemoryTable.id > after_id)
            stmt = (
                stmt
                .options(
                    selectinload(MemoryTable.projects),
                    selectinload(MemoryTable.linked_memories),
                    selectinload(MemoryTable.linking_memories),
                    selectinload(MemoryTable.code_artifacts),
                    selectinload(MemoryTable.documents),
                    selectinload(MemoryTable.files),
                )
                .order_by(MemoryTable.id.asc())
                .limit(limit)
            )
            result = await session.execute(stmt)
            memories_orm = result.scalars().unique().all()
            return [Memory.model_validate(m) for m in memories_orm]

    async def upsert_targeted_embeddings(
        self,
        user_id: UUID,
        updates: list[tuple[int, list[float]]],
    ) -> list[int]:
        """Idempotently write embeddings for memories owned by `user_id`.

        Implementation note: SQLite-vec's `vec_memories` virtual table is
        keyed by `memory_id` and rejects duplicate inserts. We delete the
        existing row (if any) before inserting the new embedding. We also
        verify ownership of every memory id against the canonical `memories`
        table so a malicious caller cannot poison another user's vector.
        """
        if not updates:
            return []
        ids = [mid for mid, _ in updates]
        async with self.db_adapter.system_session() as session:
            owned_rows = await session.execute(
                select(MemoryTable.id).where(
                    MemoryTable.user_id == str(user_id),
                    MemoryTable.is_obsolete.is_(False),
                    MemoryTable.id.in_(ids),
                ),
            )
            owned_ids = {row[0] for row in owned_rows}
            written: list[int] = []
            for memory_id, embedding in updates:
                if memory_id not in owned_ids:
                    continue
                embedding_bytes = sqlite_vec.serialize_float32(embedding)
                await session.execute(
                    text(
                        "DELETE FROM vec_memories WHERE memory_id = :memory_id "
                        "AND EXISTS ("
                        "SELECT 1 FROM memories "
                        "WHERE memories.id = CAST(:memory_id AS INTEGER) "
                        "AND memories.user_id = :user_id "
                        "AND memories.is_obsolete = 0"
                        ")",
                    ),
                    {"memory_id": str(memory_id), "user_id": str(user_id)},
                )
                await session.execute(
                    text("INSERT INTO vec_memories (memory_id, embedding) VALUES (:memory_id, :embedding)"),
                    {"memory_id": str(memory_id), "embedding": embedding_bytes},
                )
                written.append(memory_id)
            return written

    async def validate_embedding_count(self) -> bool:
        """Check embedding count matches all memories, including obsolete ones."""
        async with self.db_adapter.system_session() as session:
            mem_result = await session.execute(
                text("SELECT COUNT(*) FROM memories"),
            )
            memory_count = mem_result.scalar()

            vec_result = await session.execute(
                text("SELECT COUNT(*) FROM vec_memories"),
            )
            vec_count = vec_result.scalar()

            return memory_count == vec_count

    async def validate_embedding_dimensions(self) -> bool:
        """Sample embeddings and verify correct dimensions"""
        async with self.db_adapter.system_session() as session:
            result = await session.execute(
                text("SELECT embedding FROM vec_memories LIMIT 5"),
            )
            rows = result.fetchall()
            if not rows:
                return True  # no embeddings to validate

            for row in rows:
                embedding_bytes = row[0]
                # sqlite-vec stores as raw bytes, 4 bytes per float32
                num_dims = len(embedding_bytes) // 4
                if num_dims != settings.EMBEDDING_DIMENSIONS:
                    logger.error("Dimension mismatch", extra={
                        "expected": settings.EMBEDDING_DIMENSIONS,
                        "actual": num_dims,
                    })
                    return False
            return True

    async def validate_search_works(self) -> bool:
        """Smoke-test vector storage, including obsolete memories."""
        async with self.db_adapter.system_session() as session:
            # Pick a random memory title
            title_result = await session.execute(
                text("SELECT title FROM memories LIMIT 1"),
            )
            row = title_result.fetchone()
            if not row:
                return True  # no memories to test

            query_text = row[0]

        embeddings = await self._generate_embeddings(query_text)
        embedding_bytes = sqlite_vec.serialize_float32(embeddings)

        async with self.db_adapter.system_session() as session:
            search_result = await session.execute(
                text("""
                    SELECT vm.memory_id
                    FROM vec_memories vm
                    ORDER BY vec_distance_cosine(vm.embedding, :query_embedding)
                    LIMIT 1
                """),
                {"query_embedding": embedding_bytes},
            )
            return search_result.fetchone() is not None

    async def _generate_embeddings(self, text: str) -> list[float]:
        return await self.embedding_adapter.generate_embedding(text=text)

    async def _generate_query_embeddings(self, text: str) -> list[float]:
        return await generate_query_embedding(self.embedding_adapter, text=text)

    async def get_subgraph_nodes(
        self,
        user_id: UUID,
        center_type: str,
        center_id: int,
        depth: int,
        include_memories: bool,
        include_entities: bool,
        include_projects: bool,
        include_documents: bool,
        include_code_artifacts: bool,
        include_files: bool,
        include_skills: bool = False,
        include_plans: bool = False,
        include_tasks: bool = False,
        max_nodes: int = 50,
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Traverse graph using recursive CTE from center node.

        Uses a single recursive CTE query to traverse all edge types:
        - memory_links (memory <-> memory)
        - memory_entity_association (memory <-> entity)
        - entity_relationships (entity <-> entity)
        - memory_project_association (memory <-> project)
        - document.project_id (document -> project)
        - code_artifact.project_id (code_artifact -> project)
        - memory_document_association (memory <-> document)
        - memory_code_artifact_association (memory <-> code_artifact)
        - memory_file_association (memory <-> file)
        - files.project_id (file -> project)
        - entity_file_association (entity <-> file)

        Args:
            user_id: User ID for ownership filtering
            center_type: "memory", "entity", "project", "document", "code_artifact", or "file"
            center_id: ID of the center node
            depth: Maximum traversal depth (1-3)
            include_memories: Whether to include memory nodes in traversal
            include_entities: Whether to include entity nodes in traversal
            include_projects: Whether to include project nodes in traversal
            include_documents: Whether to include document nodes in traversal
            include_code_artifacts: Whether to include code_artifact nodes in traversal
            include_files: Whether to include file nodes in traversal
            max_nodes: Maximum nodes to return

        Returns:
            Tuple of (nodes_list, truncated) where nodes_list contains dicts
            with node_id, node_type, and depth fields
        """
        # Build the recursive CTE query
        # Each UNION ALL branch handles one edge type
        query = text("""
            WITH RECURSIVE graph_traverse(node_id, node_type, depth, path) AS (
                -- Anchor: the center node
                SELECT
                    :center_id AS node_id,
                    :center_type AS node_type,
                    0 AS depth,
                    :center_type || '_' || CAST(:center_id AS TEXT) AS path

                UNION ALL

                -- Memory -> Memory via memory_links
                SELECT
                    CASE WHEN ml.source_id = gt.node_id THEN ml.target_id ELSE ml.source_id END,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(CASE WHEN ml.source_id = gt.node_id THEN ml.target_id ELSE ml.source_id END AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_links ml ON (
                    gt.node_type = 'memory'
                    AND (ml.source_id = gt.node_id OR ml.target_id = gt.node_id)
                    AND ml.user_id = :user_id
                )
                INNER JOIN memories m ON m.id = CASE WHEN ml.source_id = gt.node_id THEN ml.target_id ELSE ml.source_id END
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(CASE WHEN ml.source_id = gt.node_id THEN ml.target_id ELSE ml.source_id END AS TEXT)) = 0

                UNION ALL

                -- Memory -> Entity via memory_entity_association
                SELECT
                    mea.entity_id,
                    'entity',
                    gt.depth + 1,
                    gt.path || ',' || 'entity_' || CAST(mea.entity_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_entity_association mea ON (
                    gt.node_type = 'memory'
                    AND mea.memory_id = gt.node_id
                )
                INNER JOIN entities e ON e.id = mea.entity_id
                WHERE gt.depth < :max_depth
                  AND e.user_id = :user_id
                  AND :include_entities = 1
                  AND instr(gt.path, 'entity_' || CAST(mea.entity_id AS TEXT)) = 0

                UNION ALL

                -- Entity -> Memory via memory_entity_association
                SELECT
                    mea.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(mea.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_entity_association mea ON (
                    gt.node_type = 'entity'
                    AND mea.entity_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = mea.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(mea.memory_id AS TEXT)) = 0

                UNION ALL

                -- Entity -> Entity via entity_relationships
                SELECT
                    CASE WHEN er.source_entity_id = gt.node_id THEN er.target_entity_id ELSE er.source_entity_id END,
                    'entity',
                    gt.depth + 1,
                    gt.path || ',' || 'entity_' || CAST(CASE WHEN er.source_entity_id = gt.node_id THEN er.target_entity_id ELSE er.source_entity_id END AS TEXT)
                FROM graph_traverse gt
                INNER JOIN entity_relationships er ON (
                    gt.node_type = 'entity'
                    AND (er.source_entity_id = gt.node_id OR er.target_entity_id = gt.node_id)
                    AND er.user_id = :user_id
                )
                INNER JOIN entities e ON e.id = CASE WHEN er.source_entity_id = gt.node_id THEN er.target_entity_id ELSE er.source_entity_id END
                WHERE gt.depth < :max_depth
                  AND e.user_id = :user_id
                  AND :include_entities = 1
                  AND instr(gt.path, 'entity_' || CAST(CASE WHEN er.source_entity_id = gt.node_id THEN er.target_entity_id ELSE er.source_entity_id END AS TEXT)) = 0

                UNION ALL

                -- Memory -> Project via memory_project_association
                SELECT
                    mpa.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(mpa.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_project_association mpa ON (
                    gt.node_type = 'memory'
                    AND mpa.memory_id = gt.node_id
                )
                INNER JOIN projects p ON p.id = mpa.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(mpa.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> Memory via memory_project_association
                SELECT
                    mpa.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(mpa.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_project_association mpa ON (
                    gt.node_type = 'project'
                    AND mpa.project_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = mpa.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(mpa.memory_id AS TEXT)) = 0

                UNION ALL

                -- Memory -> Document via memory_document_association
                SELECT
                    mda.document_id,
                    'document',
                    gt.depth + 1,
                    gt.path || ',' || 'document_' || CAST(mda.document_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_document_association mda ON (
                    gt.node_type = 'memory'
                    AND mda.memory_id = gt.node_id
                )
                INNER JOIN documents d ON d.id = mda.document_id
                WHERE gt.depth < :max_depth
                  AND d.user_id = :user_id
                  AND :include_documents = 1
                  AND instr(gt.path, 'document_' || CAST(mda.document_id AS TEXT)) = 0

                UNION ALL

                -- Document -> Memory via memory_document_association
                SELECT
                    mda.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(mda.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_document_association mda ON (
                    gt.node_type = 'document'
                    AND mda.document_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = mda.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(mda.memory_id AS TEXT)) = 0

                UNION ALL

                -- Memory -> CodeArtifact via memory_code_artifact_association
                SELECT
                    mca.code_artifact_id,
                    'code_artifact',
                    gt.depth + 1,
                    gt.path || ',' || 'code_artifact_' || CAST(mca.code_artifact_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_code_artifact_association mca ON (
                    gt.node_type = 'memory'
                    AND mca.memory_id = gt.node_id
                )
                INNER JOIN code_artifacts ca ON ca.id = mca.code_artifact_id
                WHERE gt.depth < :max_depth
                  AND ca.user_id = :user_id
                  AND :include_code_artifacts = 1
                  AND instr(gt.path, 'code_artifact_' || CAST(mca.code_artifact_id AS TEXT)) = 0

                UNION ALL

                -- CodeArtifact -> Memory via memory_code_artifact_association
                SELECT
                    mca.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(mca.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_code_artifact_association mca ON (
                    gt.node_type = 'code_artifact'
                    AND mca.code_artifact_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = mca.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(mca.memory_id AS TEXT)) = 0

                UNION ALL

                -- Document -> Project via documents.project_id FK
                SELECT
                    d.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(d.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN documents d ON (
                    gt.node_type = 'document'
                    AND d.id = gt.node_id
                    AND d.project_id IS NOT NULL
                )
                INNER JOIN projects p ON p.id = d.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(d.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> Document via documents.project_id FK
                SELECT
                    d.id,
                    'document',
                    gt.depth + 1,
                    gt.path || ',' || 'document_' || CAST(d.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN documents d ON (
                    gt.node_type = 'project'
                    AND d.project_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND d.user_id = :user_id
                  AND :include_documents = 1
                  AND instr(gt.path, 'document_' || CAST(d.id AS TEXT)) = 0

                UNION ALL

                -- CodeArtifact -> Project via code_artifacts.project_id FK
                SELECT
                    ca.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(ca.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN code_artifacts ca ON (
                    gt.node_type = 'code_artifact'
                    AND ca.id = gt.node_id
                    AND ca.project_id IS NOT NULL
                )
                INNER JOIN projects p ON p.id = ca.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(ca.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> CodeArtifact via code_artifacts.project_id FK
                SELECT
                    ca.id,
                    'code_artifact',
                    gt.depth + 1,
                    gt.path || ',' || 'code_artifact_' || CAST(ca.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN code_artifacts ca ON (
                    gt.node_type = 'project'
                    AND ca.project_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND ca.user_id = :user_id
                  AND :include_code_artifacts = 1
                  AND instr(gt.path, 'code_artifact_' || CAST(ca.id AS TEXT)) = 0

                UNION ALL

                -- Entity -> Project via entity_project_association
                SELECT
                    epa.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(epa.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN entity_project_association epa ON (
                    gt.node_type = 'entity'
                    AND epa.entity_id = gt.node_id
                )
                INNER JOIN projects p ON p.id = epa.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_entities = 1
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(epa.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> Entity via entity_project_association
                SELECT
                    epa.entity_id,
                    'entity',
                    gt.depth + 1,
                    gt.path || ',' || 'entity_' || CAST(epa.entity_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN entity_project_association epa ON (
                    gt.node_type = 'project'
                    AND epa.project_id = gt.node_id
                )
                INNER JOIN entities e ON e.id = epa.entity_id
                WHERE gt.depth < :max_depth
                  AND e.user_id = :user_id
                  AND :include_entities = 1
                  AND :include_projects = 1
                  AND instr(gt.path, 'entity_' || CAST(epa.entity_id AS TEXT)) = 0

                UNION ALL

                -- Memory -> File via memory_file_association
                SELECT
                    mfa.file_id,
                    'file',
                    gt.depth + 1,
                    gt.path || ',' || 'file_' || CAST(mfa.file_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_file_association mfa ON (
                    gt.node_type = 'memory'
                    AND mfa.memory_id = gt.node_id
                )
                INNER JOIN files f ON f.id = mfa.file_id
                WHERE gt.depth < :max_depth
                  AND f.user_id = :user_id
                  AND :include_files = 1
                  AND instr(gt.path, 'file_' || CAST(mfa.file_id AS TEXT)) = 0

                UNION ALL

                -- File -> Memory via memory_file_association
                SELECT
                    mfa.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(mfa.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_file_association mfa ON (
                    gt.node_type = 'file'
                    AND mfa.file_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = mfa.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(mfa.memory_id AS TEXT)) = 0

                UNION ALL

                -- File -> Project via files.project_id FK
                SELECT
                    f.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(f.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN files f ON (
                    gt.node_type = 'file'
                    AND f.id = gt.node_id
                    AND f.project_id IS NOT NULL
                )
                INNER JOIN projects p ON p.id = f.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(f.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> File via files.project_id FK
                SELECT
                    f.id,
                    'file',
                    gt.depth + 1,
                    gt.path || ',' || 'file_' || CAST(f.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN files f ON (
                    gt.node_type = 'project'
                    AND f.project_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND f.user_id = :user_id
                  AND :include_files = 1
                  AND instr(gt.path, 'file_' || CAST(f.id AS TEXT)) = 0

                UNION ALL

                -- Entity -> File via entity_file_association
                SELECT
                    efa.file_id,
                    'file',
                    gt.depth + 1,
                    gt.path || ',' || 'file_' || CAST(efa.file_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN entity_file_association efa ON (
                    gt.node_type = 'entity'
                    AND efa.entity_id = gt.node_id
                )
                INNER JOIN files f ON f.id = efa.file_id
                WHERE gt.depth < :max_depth
                  AND f.user_id = :user_id
                  AND :include_files = 1
                  AND :include_entities = 1
                  AND instr(gt.path, 'file_' || CAST(efa.file_id AS TEXT)) = 0

                UNION ALL

                -- File -> Entity via entity_file_association
                SELECT
                    efa.entity_id,
                    'entity',
                    gt.depth + 1,
                    gt.path || ',' || 'entity_' || CAST(efa.entity_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN entity_file_association efa ON (
                    gt.node_type = 'file'
                    AND efa.file_id = gt.node_id
                )
                INNER JOIN entities e ON e.id = efa.entity_id
                WHERE gt.depth < :max_depth
                  AND e.user_id = :user_id
                  AND :include_files = 1
                  AND :include_entities = 1
                  AND instr(gt.path, 'entity_' || CAST(efa.entity_id AS TEXT)) = 0

                UNION ALL

                -- Memory -> Skill via memory_skill_association
                SELECT
                    msa.skill_id,
                    'skill',
                    gt.depth + 1,
                    gt.path || ',' || 'skill_' || CAST(msa.skill_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_skill_association msa ON (
                    gt.node_type = 'memory'
                    AND msa.memory_id = gt.node_id
                )
                INNER JOIN skills s ON s.id = msa.skill_id
                WHERE gt.depth < :max_depth
                  AND s.user_id = :user_id
                  AND :include_skills = 1
                  AND instr(gt.path, 'skill_' || CAST(msa.skill_id AS TEXT)) = 0

                UNION ALL

                -- Skill -> Memory via memory_skill_association
                SELECT
                    msa.memory_id,
                    'memory',
                    gt.depth + 1,
                    gt.path || ',' || 'memory_' || CAST(msa.memory_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN memory_skill_association msa ON (
                    gt.node_type = 'skill'
                    AND msa.skill_id = gt.node_id
                )
                INNER JOIN memories m ON m.id = msa.memory_id
                WHERE gt.depth < :max_depth
                  AND m.user_id = :user_id
                  AND m.is_obsolete = 0
                  AND :include_memories = 1
                  AND instr(gt.path, 'memory_' || CAST(msa.memory_id AS TEXT)) = 0

                UNION ALL

                -- Skill -> Project via skills.project_id FK
                SELECT
                    s.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(s.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skills s ON (
                    gt.node_type = 'skill'
                    AND s.id = gt.node_id
                    AND s.project_id IS NOT NULL
                )
                INNER JOIN projects p ON p.id = s.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(s.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> Skill via skills.project_id FK
                SELECT
                    s.id,
                    'skill',
                    gt.depth + 1,
                    gt.path || ',' || 'skill_' || CAST(s.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skills s ON (
                    gt.node_type = 'project'
                    AND s.project_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND s.user_id = :user_id
                  AND :include_skills = 1
                  AND instr(gt.path, 'skill_' || CAST(s.id AS TEXT)) = 0

                UNION ALL

                -- Skill -> File via skill_file_association
                SELECT
                    sfa.file_id,
                    'file',
                    gt.depth + 1,
                    gt.path || ',' || 'file_' || CAST(sfa.file_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_file_association sfa ON (
                    gt.node_type = 'skill'
                    AND sfa.skill_id = gt.node_id
                )
                INNER JOIN files f ON f.id = sfa.file_id
                WHERE gt.depth < :max_depth
                  AND f.user_id = :user_id
                  AND :include_files = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'file_' || CAST(sfa.file_id AS TEXT)) = 0

                UNION ALL

                -- File -> Skill via skill_file_association
                SELECT
                    sfa.skill_id,
                    'skill',
                    gt.depth + 1,
                    gt.path || ',' || 'skill_' || CAST(sfa.skill_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_file_association sfa ON (
                    gt.node_type = 'file'
                    AND sfa.file_id = gt.node_id
                )
                INNER JOIN skills s ON s.id = sfa.skill_id
                WHERE gt.depth < :max_depth
                  AND s.user_id = :user_id
                  AND :include_files = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'skill_' || CAST(sfa.skill_id AS TEXT)) = 0

                UNION ALL

                -- Skill -> CodeArtifact via skill_code_artifact_association
                SELECT
                    sca.code_artifact_id,
                    'code_artifact',
                    gt.depth + 1,
                    gt.path || ',' || 'code_artifact_' || CAST(sca.code_artifact_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_code_artifact_association sca ON (
                    gt.node_type = 'skill'
                    AND sca.skill_id = gt.node_id
                )
                INNER JOIN code_artifacts ca ON ca.id = sca.code_artifact_id
                WHERE gt.depth < :max_depth
                  AND ca.user_id = :user_id
                  AND :include_code_artifacts = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'code_artifact_' || CAST(sca.code_artifact_id AS TEXT)) = 0

                UNION ALL

                -- CodeArtifact -> Skill via skill_code_artifact_association
                SELECT
                    sca.skill_id,
                    'skill',
                    gt.depth + 1,
                    gt.path || ',' || 'skill_' || CAST(sca.skill_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_code_artifact_association sca ON (
                    gt.node_type = 'code_artifact'
                    AND sca.code_artifact_id = gt.node_id
                )
                INNER JOIN skills s ON s.id = sca.skill_id
                WHERE gt.depth < :max_depth
                  AND s.user_id = :user_id
                  AND :include_code_artifacts = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'skill_' || CAST(sca.skill_id AS TEXT)) = 0

                UNION ALL

                -- Skill -> Document via skill_document_association
                SELECT
                    sda.document_id,
                    'document',
                    gt.depth + 1,
                    gt.path || ',' || 'document_' || CAST(sda.document_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_document_association sda ON (
                    gt.node_type = 'skill'
                    AND sda.skill_id = gt.node_id
                )
                INNER JOIN documents d ON d.id = sda.document_id
                WHERE gt.depth < :max_depth
                  AND d.user_id = :user_id
                  AND :include_documents = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'document_' || CAST(sda.document_id AS TEXT)) = 0

                UNION ALL

                -- Document -> Skill via skill_document_association
                SELECT
                    sda.skill_id,
                    'skill',
                    gt.depth + 1,
                    gt.path || ',' || 'skill_' || CAST(sda.skill_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN skill_document_association sda ON (
                    gt.node_type = 'document'
                    AND sda.document_id = gt.node_id
                )
                INNER JOIN skills s ON s.id = sda.skill_id
                WHERE gt.depth < :max_depth
                  AND s.user_id = :user_id
                  AND :include_documents = 1
                  AND :include_skills = 1
                  AND instr(gt.path, 'skill_' || CAST(sda.skill_id AS TEXT)) = 0

                UNION ALL

                -- Plan -> Project via plans.project_id FK
                SELECT
                    pl.project_id,
                    'project',
                    gt.depth + 1,
                    gt.path || ',' || 'project_' || CAST(pl.project_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN plans pl ON (
                    gt.node_type = 'plan'
                    AND pl.id = gt.node_id
                    AND pl.project_id IS NOT NULL
                )
                INNER JOIN projects p ON p.id = pl.project_id
                WHERE gt.depth < :max_depth
                  AND p.user_id = :user_id
                  AND :include_projects = 1
                  AND instr(gt.path, 'project_' || CAST(pl.project_id AS TEXT)) = 0

                UNION ALL

                -- Project -> Plan via plans.project_id FK
                SELECT
                    pl.id,
                    'plan',
                    gt.depth + 1,
                    gt.path || ',' || 'plan_' || CAST(pl.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN plans pl ON (
                    gt.node_type = 'project'
                    AND pl.project_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND pl.user_id = :user_id
                  AND :include_plans = 1
                  AND instr(gt.path, 'plan_' || CAST(pl.id AS TEXT)) = 0

                UNION ALL

                -- Plan -> Task via tasks.plan_id FK
                SELECT
                    t.id,
                    'task',
                    gt.depth + 1,
                    gt.path || ',' || 'task_' || CAST(t.id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN tasks t ON (
                    gt.node_type = 'plan'
                    AND t.plan_id = gt.node_id
                )
                WHERE gt.depth < :max_depth
                  AND t.user_id = :user_id
                  AND :include_tasks = 1
                  AND instr(gt.path, 'task_' || CAST(t.id AS TEXT)) = 0

                UNION ALL

                -- Task -> Plan via tasks.plan_id FK
                SELECT
                    t.plan_id,
                    'plan',
                    gt.depth + 1,
                    gt.path || ',' || 'plan_' || CAST(t.plan_id AS TEXT)
                FROM graph_traverse gt
                INNER JOIN tasks t ON (
                    gt.node_type = 'task'
                    AND t.id = gt.node_id
                )
                INNER JOIN plans pl ON pl.id = t.plan_id
                WHERE gt.depth < :max_depth
                  AND pl.user_id = :user_id
                  AND :include_plans = 1
                  AND instr(gt.path, 'plan_' || CAST(t.plan_id AS TEXT)) = 0
            )
            SELECT node_id, node_type, MIN(depth) as depth
            FROM graph_traverse
            GROUP BY node_id, node_type
            ORDER BY depth, node_type, node_id
            LIMIT :limit_plus_one
        """)

        obsolete_clause = (
            "AND m.is_obsolete = 1" if obsolete_only
            else "" if include_obsolete else "AND m.is_obsolete = 0"
        )
        if obsolete_clause != "AND m.is_obsolete = 0":
            query = text(str(query).replace("AND m.is_obsolete = 0", obsolete_clause))

        params = {
            "center_id": center_id,
            "center_type": center_type,
            "user_id": str(user_id),
            "max_depth": depth,
            "include_memories": 1 if include_memories else 0,
            "include_entities": 1 if include_entities else 0,
            "include_projects": 1 if include_projects else 0,
            "include_documents": 1 if include_documents else 0,
            "include_code_artifacts": 1 if include_code_artifacts else 0,
            "include_files": 1 if include_files else 0,
            "include_skills": 1 if include_skills else 0,
            "include_plans": 1 if include_plans else 0,
            "include_tasks": 1 if include_tasks else 0,
            "limit_plus_one": max_nodes + 1,  # +1 to detect truncation
        }

        async with self.db_adapter.session(user_id=user_id) as session:
            result = await session.execute(query, params)
            rows = result.fetchall()

            # Check if we hit the limit (truncated)
            truncated = len(rows) > max_nodes
            if truncated:
                rows = rows[:max_nodes]

            nodes = [
                {
                    "node_id": row.node_id,
                    "node_type": row.node_type,
                    "depth": row.depth,
                }
                for row in rows
            ]

            logger.info("Subgraph traversal completed", extra={
                "user_id": str(user_id),
                "center_type": center_type,
                "center_id": center_id,
                "depth": depth,
                "nodes_found": len(nodes),
                "truncated": truncated,
            })

            return nodes, truncated

    async def list_graph_entries(
        self,
        user_id: UUID,
        *,
        limit: int | None = None,
        offset: int = 0,
        project_ids: list[int] | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        include_obsolete: bool = False,
        obsolete_only: bool = False,
    ) -> tuple[list[GraphProjectionEntry], int]:
        """Narrow memory rows for the compact graph projection.

        Selects only id, title, importance and the obsolete fields
        (never content or the embedding) in one paged query with the
        same user, obsolete and project predicates and ordering as
        ``list_memories``, then relation ids in bulk per association
        table. ``limit=None`` returns every matching memory.
        """
        conditions = [MemoryTable.user_id == str(user_id)]
        if obsolete_only:
            conditions.append(MemoryTable.is_obsolete.is_(True))
        elif not include_obsolete:
            conditions.append(MemoryTable.is_obsolete.is_(False))
        if project_ids:
            conditions.append(
                select(memory_project_association.c.memory_id).where(
                    memory_project_association.c.memory_id == MemoryTable.id,
                    memory_project_association.c.project_id.in_(project_ids),
                ).exists(),
            )
        sort_column_map = {
            "created_at": MemoryTable.created_at,
            "updated_at": MemoryTable.updated_at,
            "importance": MemoryTable.importance,
        }
        sort_column = sort_column_map.get(sort_by, MemoryTable.created_at)
        order = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        id_tiebreak = MemoryTable.id.desc() if sort_order == "desc" else MemoryTable.id.asc()
        if sort_by == "importance":
            ordering = [order, MemoryTable.created_at.desc(), MemoryTable.id.desc()]
        else:
            ordering = [order, id_tiebreak]
        stmt = (
            select(
                MemoryTable.id, MemoryTable.title, MemoryTable.importance,
                MemoryTable.is_obsolete, MemoryTable.obsolete_reason,
                MemoryTable.obsoleted_at, MemoryTable.superseded_by,
                MemoryTable.updated_at,
            )
            .where(*conditions)
            .order_by(*ordering)
        )
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        count_stmt = select(func.count()).select_from(MemoryTable).where(*conditions)
        async with self.db_adapter.session(user_id) as session:
            total = await session.scalar(count_stmt)
            rows = (await session.execute(stmt)).all()
            entries = [
                GraphProjectionEntry(
                    id=row[0], label=row[1], importance=row[2],
                    is_obsolete=row[3], obsolete_reason=row[4],
                    obsoleted_at=row[5], superseded_by=row[6],
                    updated_at=row[7],
                )
                for row in rows
            ]
            if entries:
                ids = [entry.id for entry in entries]
                by_id = {entry.id: entry for entry in entries}
                for assoc, attr in (
                    (memory_project_association, "project_ids"),
                    (memory_document_association, "document_ids"),
                    (memory_code_artifact_association, "code_artifact_ids"),
                    (memory_file_association, "file_ids"),
                    (memory_skill_association, "skill_ids"),
                ):
                    target = [c for c in assoc.c if c.name != "memory_id"][0]
                    rel_rows = (await session.execute(
                        select(assoc.c.memory_id, target)
                        .where(assoc.c.memory_id.in_(ids))
                        .order_by(assoc.c.memory_id, target),
                    )).all()
                    for memory_id, target_id in rel_rows:
                        getattr(by_id[memory_id], attr).append(target_id)
        return entries, total or 0

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            memory_ids: list[int],
    ) -> list[MemoryTitleEntry]:
        """Return id and title for the caller-owned memories among these ids.

        Ids that are missing or owned by another user are omitted. Obsolete
        memories are included: a reference to a soft-deleted memory still has a
        title worth rendering, and this is not a list, so no obsolete filter
        applies.
        """
        if not memory_ids:
            return []
        async with self.db_adapter.session(user_id) as session:
            rows = (await session.execute(
                select(MemoryTable.id, MemoryTable.title).where(
                    MemoryTable.user_id == str(user_id),
                    MemoryTable.id.in_(memory_ids),
                ),
            )).all()
        by_id = {row[0]: row[1] for row in rows}
        return [
            MemoryTitleEntry(id=memory_id, title=by_id[memory_id])
            for memory_id in memory_ids
            if memory_id in by_id
        ]

    # ------------------------------------------------------------------
    # Usage tracking (forgetful-hulkito fork)
    # ------------------------------------------------------------------

    async def record_memory_access(
        self,
        user_id: UUID,
        memory_ids: list[int],
        accessed_at: datetime | None = None,
    ) -> int:
        """Increment `access_count` and update `last_accessed_at` for the given
        memory ids, scoped to `user_id`. Does NOT mutate `updated_at`.

        Returns the number of rows actually updated (owned + non-obsolete).
        """
        if not memory_ids:
            return 0
        ts = accessed_at or datetime.now(UTC)
        async with self.db_adapter.system_session() as session:
            stmt = (
                update(MemoryTable)
                .where(
                    MemoryTable.user_id == str(user_id),
                    MemoryTable.is_obsolete.is_(False),
                    MemoryTable.id.in_(memory_ids),
                )
                .values(
                    access_count=MemoryTable.access_count + 1,
                    last_accessed_at=ts,
                    # Explicit value suppresses the table's onupdate hook.
                    updated_at=MemoryTable.updated_at,
                )
            )
            result = await session.execute(stmt)
            return result.rowcount or 0

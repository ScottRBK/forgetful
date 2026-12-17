"""SQLite repository for Document data access operations
"""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update

from app.config.logging_config import logging
from app.exceptions import ConflictError, NotFoundError
from app.models.document_models import (
    Document,
    DocumentCreate,
    DocumentSummary,
    DocumentTitleEntry,
    DocumentUpdate,
)
from app.repositories.sqlite.project_reference import ensure_project_owned
from app.repositories.sqlite.resource_rows import build_document_row
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import (
    DocumentsTable,
    MemoryTable,
    memory_document_association,
)

logger = logging.getLogger(__name__)


class SqliteDocumentRepository:
    """Repository for Document operations in SQLite"""

    def __init__(self, db_adapter: SqliteDatabaseAdapter):
        """Initialize with database adapter

        Args:
            db_adapter: SQLite database adapter for session management
        """
        self.db_adapter = db_adapter
        logger.info("SQLite document repository initialized")

    async def create_document(
        self,
        user_id: UUID,
        document_data: DocumentCreate,
    ) -> Document:
        """Create new document

        Args:
            user_id: User ID for ownership
            document_data: DocumentCreate with document details

        Returns:
            Created Document with generated ID and timestamps

        Raises:
            NotFoundError: If project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                await ensure_project_owned(session, user_id, document_data.project_id)

                # Create ORM model from Pydantic
                document_table = build_document_row(user_id, document_data)

                session.add(document_table)
                await session.commit()
                await session.refresh(document_table)

                # Convert ORM to Pydantic
                return Document.model_validate(document_table)

        except NotFoundError:
            raise
        except Exception as e:
            logger.error(
                "Failed to create document",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def get_document_by_id(
        self,
        user_id: UUID,
        document_id: int,
    ) -> Document | None:
        """Get document by ID with ownership check

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to retrieve

        Returns:
            Document if found and owned by user, None otherwise
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Query with ownership check
                stmt = select(DocumentsTable).where(
                    DocumentsTable.id == document_id,
                    DocumentsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                document_table = result.scalar_one_or_none()

                if not document_table:
                    return None

                return Document.model_validate(document_table)

        except Exception as e:
            logger.error(
                f"Failed to get document {document_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "document_id": document_id,
                    "error": str(e),
                },
            )
            raise

    async def list_documents(
        self,
        user_id: UUID,
        project_id: int | None = None,
        document_type: str | None = None,
        tags: list[str] | None = None,
    ) -> list[DocumentSummary]:
        """List documents with optional filtering

        Args:
            user_id: User ID for ownership filtering
            project_id: Optional filter by project
            document_type: Optional filter by document type
            tags: Optional filter by tags (returns documents with ANY of these tags)

        Returns:
            List of DocumentSummary (lightweight, excludes full content)
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Build query with filters
                stmt = select(DocumentsTable).where(
                    DocumentsTable.user_id == str(user_id),
                )

                if project_id is not None:
                    stmt = stmt.where(DocumentsTable.project_id == project_id)

                if document_type:
                    stmt = stmt.where(DocumentsTable.document_type == document_type)

                if tags:
                    # SQLite JSON array search - finds documents with ANY of the provided tags
                    tag_conditions = [
                        func.json_extract(DocumentsTable.tags, "$").like(f'%"{tag}"%')
                        for tag in tags
                    ]
                    stmt = stmt.where(or_(*tag_conditions))

                # Order by creation date (newest first)
                stmt = stmt.order_by(DocumentsTable.created_at.desc())

                result = await session.execute(stmt)
                documents = result.scalars().all()

                return [DocumentSummary.model_validate(d) for d in documents]

        except Exception as e:
            logger.error(
                "Failed to list documents",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def list_documents_page(
        self,
        user_id: UUID,
        project_id: int | None = None,
        document_type: str | None = None,
        tags: list[str] | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[DocumentSummary], int]:
        """Return a counted SQL page using only summary columns."""
        async with self.db_adapter.session(user_id) as session:
            conditions = [DocumentsTable.user_id == str(user_id)]
            if project_id is not None:
                conditions.append(DocumentsTable.project_id == project_id)
            if document_type:
                conditions.append(DocumentsTable.document_type == document_type)
            if tags:
                # Preserve the existing SQLite LIKE semantics, including wildcards.
                tag_conditions = [
                    func.json_extract(DocumentsTable.tags, "$").like(f'%"{tag}"%')
                    for tag in tags
                ]
                conditions.append(or_(*tag_conditions))

            count_stmt = select(func.count(DocumentsTable.id)).where(*conditions)
            total = await session.scalar(count_stmt)
            stmt = (
                select(
                    DocumentsTable.id,
                    DocumentsTable.title,
                    DocumentsTable.description,
                    DocumentsTable.document_type,
                    DocumentsTable.filename,
                    DocumentsTable.size_bytes,
                    DocumentsTable.tags,
                    DocumentsTable.project_id,
                    DocumentsTable.created_at,
                    DocumentsTable.updated_at,
                )
                .where(*conditions)
                .order_by(
                    DocumentsTable.created_at.desc(),
                    DocumentsTable.id.desc(),
                )
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            return [DocumentSummary.model_validate(row) for row in result.mappings().all()], total or 0

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            document_ids: list[int],
    ) -> list[DocumentTitleEntry]:
        """Return id and title for the caller-owned documents among these ids.

        Ids that are missing or owned by another user are omitted.
        """
        if not document_ids:
            return []
        async with self.db_adapter.session(user_id) as session:
            rows = (await session.execute(
                select(DocumentsTable.id, DocumentsTable.title).where(
                    DocumentsTable.user_id == str(user_id),
                    DocumentsTable.id.in_(document_ids),
                ),
            )).all()
        by_id = {row[0]: row[1] for row in rows}
        return [
            DocumentTitleEntry(id=document_id, title=by_id[document_id])
            for document_id in document_ids
            if document_id in by_id
        ]

    async def update_document(
        self,
        user_id: UUID,
        document_id: int,
        document_data: DocumentUpdate,
    ) -> Document:
        """Update document (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to update
            document_data: DocumentUpdate with fields to change

        Returns:
            Updated Document

        Raises:
            NotFoundError: If document not found or not owned by user,
                or project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Fetch existing document
                stmt = select(DocumentsTable).where(
                    DocumentsTable.id == document_id,
                    DocumentsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                document_table = result.scalar_one_or_none()

                if not document_table:
                    raise NotFoundError(f"Document {document_id} not found")

                # Update only provided fields (PATCH). The caller-supplied
                # version token is a precondition, never stored; the stored
                # token advances by one from the compare-and-swap base.
                update_data = document_data.model_dump(
                    exclude_unset=True, exclude={"version"},
                )
                await ensure_project_owned(session, user_id, update_data.get("project_id"))

                # Recalculate size_bytes if content is being updated
                if update_data.get("content"):
                    update_data["size_bytes"] = len(update_data["content"].encode("utf-8"))

                update_data["version"] = document_table.version + 1
                update_data["updated_at"] = datetime.now(UTC)

                stmt = (
                    update(DocumentsTable)
                    .where(
                        DocumentsTable.id == document_id,
                        DocumentsTable.user_id == str(user_id),
                        DocumentsTable.version == document_table.version,
                    )
                    .values(**update_data)
                    .returning(DocumentsTable)
                )
                result = await session.execute(stmt)
                updated = result.scalar_one_or_none()
                if updated is None:
                    current = (
                        await session.execute(
                            select(DocumentsTable.version).where(
                                DocumentsTable.id == document_id,
                                DocumentsTable.user_id == str(user_id),
                            ),
                        )
                    ).scalar_one_or_none()
                    if current is None:
                        raise NotFoundError(f"Document {document_id} not found")
                    raise ConflictError(
                        f"Document {document_id} version conflict: expected "
                        f"{document_table.version}, current version is {current}. "
                        f"The document was modified since it was read; re-read and retry.",
                    )

                await session.commit()

                return Document.model_validate(updated)

        except (NotFoundError, ConflictError):
            raise
        except Exception as e:
            logger.error(
                f"Failed to update document {document_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "document_id": document_id,
                    "error": str(e),
                },
            )
            raise

    async def delete_document(
        self,
        user_id: UUID,
        document_id: int,
    ) -> bool:
        """Delete document (cascade removes associations)

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to delete

        Returns:
            True if deleted, False if not found or not owned by user
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Check ownership and get document
                stmt = select(DocumentsTable).where(
                    DocumentsTable.id == document_id,
                    DocumentsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                document_table = result.scalar_one_or_none()

                if not document_table:
                    return False

                await session.delete(document_table)
                await session.commit()

                return True

        except Exception as e:
            logger.error(
                f"Failed to delete document {document_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "document_id": document_id,
                    "error": str(e),
                },
            )
            raise

    async def get_document_memories(
        self,
        user_id: UUID,
        document_id: int,
    ) -> list[tuple[int, str]]:
        """Get all memories linked to a specific document

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to get memories for

        Returns:
            List of (memory_id, title) tuples ordered by memory_id

        Raises:
            NotFoundError: If document not found or not owned by user
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # First verify the document exists and is owned by user
                document_stmt = select(DocumentsTable.id).where(
                    DocumentsTable.id == document_id,
                    DocumentsTable.user_id == str(user_id),
                )
                document_result = await session.execute(document_stmt)
                if document_result.scalar_one_or_none() is None:
                    raise NotFoundError(f"Document {document_id} not found")

                # Query the association table for memory id/title pairs
                stmt = select(
                    memory_document_association.c.memory_id,
                    MemoryTable.title,
                ).select_from(
                    memory_document_association,
                ).join(
                    MemoryTable,
                    MemoryTable.id == memory_document_association.c.memory_id,
                ).where(
                    memory_document_association.c.document_id == document_id,
                    MemoryTable.user_id == str(user_id),
                ).order_by(
                    memory_document_association.c.memory_id,
                )

                result = await session.execute(stmt)
                return [(row.memory_id, row.title) for row in result]

        except NotFoundError:
            raise
        except Exception as e:
            logger.error(
                "Failed to get document memories",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "document_id": document_id,
                    "error": str(e),
                },
            )
            raise

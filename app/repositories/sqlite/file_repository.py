"""SQLite repository for File data access operations
"""
import base64
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update

from app.config.logging_config import logging
from app.exceptions import ConflictError, NotFoundError
from app.models.file_models import (
    File,
    FileCreate,
    FileSummary,
    FileTitleEntry,
    FileUpdate,
)
from app.repositories.sqlite.project_reference import ensure_project_owned
from app.repositories.sqlite.resource_rows import build_file_row, file_model
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import (
    FilesTable,
    MemoryTable,
    memory_file_association,
)

logger = logging.getLogger(__name__)


class SqliteFileRepository:
    """Repository for File operations in SQLite"""

    def __init__(self, db_adapter: SqliteDatabaseAdapter):
        """Initialize with database adapter

        Args:
            db_adapter: SQLite database adapter for session management
        """
        self.db_adapter = db_adapter
        logger.info("SQLite file repository initialized")

    async def create_file(
        self,
        user_id: UUID,
        file_data: FileCreate,
    ) -> File:
        """Create new file

        Args:
            user_id: User ID for ownership
            file_data: FileCreate with file details (data is base64)

        Returns:
            Created File with generated ID, size_bytes, and timestamps

        Raises:
            NotFoundError: If project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                await ensure_project_owned(session, user_id, file_data.project_id)

                file_table = build_file_row(user_id, file_data)

                session.add(file_table)
                await session.commit()
                await session.refresh(file_table)

                return self._to_file_model(file_table)

        except NotFoundError:
            raise
        except Exception as e:
            logger.error(
                "Failed to create file",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def get_file_by_id(
        self,
        user_id: UUID,
        file_id: int,
    ) -> File | None:
        """Get file by ID with ownership check (includes base64 data)

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to retrieve

        Returns:
            File if found and owned by user, None otherwise
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                stmt = select(FilesTable).where(
                    FilesTable.id == file_id,
                    FilesTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                file_table = result.scalar_one_or_none()

                if not file_table:
                    return None

                return self._to_file_model(file_table)

        except Exception as e:
            logger.error(
                f"Failed to get file {file_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "file_id": file_id,
                    "error": str(e),
                },
            )
            raise

    async def list_files(
        self,
        user_id: UUID,
        project_id: int | None = None,
        mime_type: str | None = None,
        tags: list[str] | None = None,
    ) -> list[FileSummary]:
        """List files with optional filtering (excludes binary data)

        Args:
            user_id: User ID for ownership filtering
            project_id: Optional filter by project
            mime_type: Optional filter by MIME type
            tags: Optional filter by tags (returns files with ANY of these tags)

        Returns:
            List of FileSummary (lightweight, excludes base64 data)
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                stmt = select(FilesTable).where(
                    FilesTable.user_id == str(user_id),
                )

                if project_id is not None:
                    stmt = stmt.where(FilesTable.project_id == project_id)

                if mime_type:
                    stmt = stmt.where(FilesTable.mime_type == mime_type)

                if tags:
                    # SQLite JSON array search - finds files with ANY of the provided tags
                    tag_conditions = [
                        func.json_extract(FilesTable.tags, "$").like(f'%"{tag}"%')
                        for tag in tags
                    ]
                    stmt = stmt.where(or_(*tag_conditions))

                stmt = stmt.order_by(FilesTable.created_at.desc())

                result = await session.execute(stmt)
                files = result.scalars().all()

                return [FileSummary.model_validate(f) for f in files]

        except Exception as e:
            logger.error(
                "Failed to list files",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def list_files_page(
        self,
        user_id: UUID,
        project_id: int | None = None,
        mime_type: str | None = None,
        tags: list[str] | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[FileSummary], int]:
        """Return a counted SQL page using only summary columns."""
        async with self.db_adapter.session(user_id) as session:
            conditions = [FilesTable.user_id == str(user_id)]
            if project_id is not None:
                conditions.append(FilesTable.project_id == project_id)
            if mime_type:
                conditions.append(FilesTable.mime_type == mime_type)
            if tags:
                # Preserve the existing SQLite LIKE semantics, including wildcards.
                tag_conditions = [
                    func.json_extract(FilesTable.tags, "$").like(f'%"{tag}"%')
                    for tag in tags
                ]
                conditions.append(or_(*tag_conditions))

            count_stmt = select(func.count(FilesTable.id)).where(*conditions)
            total = await session.scalar(count_stmt)
            stmt = (
                select(
                    FilesTable.id,
                    FilesTable.filename,
                    FilesTable.description,
                    FilesTable.mime_type,
                    FilesTable.size_bytes,
                    FilesTable.tags,
                    FilesTable.project_id,
                    FilesTable.created_at,
                    FilesTable.updated_at,
                )
                .where(*conditions)
                .order_by(
                    FilesTable.created_at.desc(),
                    FilesTable.id.desc(),
                )
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            return [FileSummary.model_validate(row) for row in result.mappings().all()], total or 0

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            file_ids: list[int],
    ) -> list[FileTitleEntry]:
        """Return id and title for the caller-owned files among these ids.

        The entry's ``title`` is the file's ``filename``, because files have no
        title field. Ids that are missing or owned by another user are omitted.
        """
        if not file_ids:
            return []
        async with self.db_adapter.session(user_id) as session:
            rows = (await session.execute(
                select(FilesTable.id, FilesTable.filename).where(
                    FilesTable.user_id == str(user_id),
                    FilesTable.id.in_(file_ids),
                ),
            )).all()
        by_id = {row[0]: row[1] for row in rows}
        return [
            FileTitleEntry(id=file_id, title=by_id[file_id])
            for file_id in file_ids
            if file_id in by_id
        ]

    async def update_file(
        self,
        user_id: UUID,
        file_id: int,
        file_data: FileUpdate,
    ) -> File:
        """Update file (PATCH semantics)

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to update
            file_data: FileUpdate with fields to change

        Returns:
            Updated File

        Raises:
            NotFoundError: If file not found or not owned by user,
                or project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                stmt = select(FilesTable).where(
                    FilesTable.id == file_id,
                    FilesTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                file_table = result.scalar_one_or_none()

                if not file_table:
                    raise NotFoundError(f"File {file_id} not found")

                update_data = file_data.model_dump(
                    exclude_unset=True, exclude={"version"},
                )
                await ensure_project_owned(session, user_id, update_data.get("project_id"))

                # Handle data field specially - decode base64 and update size
                if "data" in update_data and update_data["data"] is not None:
                    decoded_data = base64.b64decode(update_data["data"])
                    update_data["data"] = decoded_data
                    update_data["size_bytes"] = len(decoded_data)

                update_data["version"] = file_table.version + 1
                update_data["updated_at"] = datetime.now(UTC)

                stmt = (
                    update(FilesTable)
                    .where(
                        FilesTable.id == file_id,
                        FilesTable.user_id == str(user_id),
                        FilesTable.version == file_table.version,
                    )
                    .values(**update_data)
                    .returning(FilesTable)
                )
                result = await session.execute(stmt)
                updated = result.scalar_one_or_none()
                if updated is None:
                    current = (
                        await session.execute(
                            select(FilesTable.version).where(
                                FilesTable.id == file_id,
                                FilesTable.user_id == str(user_id),
                            ),
                        )
                    ).scalar_one_or_none()
                    if current is None:
                        raise NotFoundError(f"File {file_id} not found")
                    raise ConflictError(
                        f"File {file_id} version conflict: expected "
                        f"{file_table.version}, current version is {current}. "
                        f"The file was modified since it was read; re-read and retry.",
                    )

                await session.commit()

                return self._to_file_model(updated)

        except (NotFoundError, ConflictError):
            raise
        except Exception as e:
            logger.error(
                f"Failed to update file {file_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "file_id": file_id,
                    "error": str(e),
                },
            )
            raise

    async def delete_file(
        self,
        user_id: UUID,
        file_id: int,
    ) -> bool:
        """Delete file (cascade removes associations)

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to delete

        Returns:
            True if deleted, False if not found or not owned by user
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                stmt = select(FilesTable).where(
                    FilesTable.id == file_id,
                    FilesTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                file_table = result.scalar_one_or_none()

                if not file_table:
                    return False

                await session.delete(file_table)
                await session.commit()

                return True

        except Exception as e:
            logger.error(
                f"Failed to delete file {file_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "file_id": file_id,
                    "error": str(e),
                },
            )
            raise

    @staticmethod
    def _to_file_model(file_table: FilesTable) -> File:
        """Convert ORM model to Pydantic model, encoding data as base64"""
        return file_model(file_table)

    async def get_file_memories(
        self,
        user_id: UUID,
        file_id: int,
    ) -> list[tuple[int, str]]:
        """Get all memories linked to a specific file

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to get memories for

        Returns:
            List of (memory_id, title) tuples ordered by memory_id

        Raises:
            NotFoundError: If file not found or not owned by user
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # First verify the file exists and is owned by user
                file_stmt = select(FilesTable.id).where(
                    FilesTable.id == file_id,
                    FilesTable.user_id == str(user_id),
                )
                file_result = await session.execute(file_stmt)
                if file_result.scalar_one_or_none() is None:
                    raise NotFoundError(f"File {file_id} not found")

                # Query the association table for memory id/title pairs
                stmt = select(
                    memory_file_association.c.memory_id,
                    MemoryTable.title,
                ).select_from(
                    memory_file_association,
                ).join(
                    MemoryTable,
                    MemoryTable.id == memory_file_association.c.memory_id,
                ).where(
                    memory_file_association.c.file_id == file_id,
                    MemoryTable.user_id == str(user_id),
                ).order_by(
                    memory_file_association.c.memory_id,
                )

                result = await session.execute(stmt)
                return [(row.memory_id, row.title) for row in result]

        except NotFoundError:
            raise
        except Exception as e:
            logger.error(
                "Failed to get file memories",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "file_id": file_id,
                    "error": str(e),
                },
            )
            raise

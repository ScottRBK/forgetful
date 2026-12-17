"""SQLite repository for Code Artifact data access operations
"""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update

from app.config.logging_config import logging
from app.exceptions import ConflictError, NotFoundError
from app.models.code_artifact_models import (
    CodeArtifact,
    CodeArtifactCreate,
    CodeArtifactSummary,
    CodeArtifactTitleEntry,
    CodeArtifactUpdate,
)
from app.repositories.sqlite.project_reference import ensure_project_owned
from app.repositories.sqlite.resource_rows import build_code_artifact_row
from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
from app.repositories.sqlite.sqlite_tables import CodeArtifactsTable

logger = logging.getLogger(__name__)


class SqliteCodeArtifactRepository:
    """Repository for Code Artifact operations in SQLite"""

    def __init__(self, db_adapter: SqliteDatabaseAdapter):
        """Initialize with database adapter

        Args:
            db_adapter: SQLite database adapter for session management
        """
        self.db_adapter = db_adapter
        logger.info("SQLite code artifact repository initialized")

    async def create_code_artifact(
        self,
        user_id: UUID,
        artifact_data: CodeArtifactCreate,
    ) -> CodeArtifact:
        """Create new code artifact

        Args:
            user_id: User ID for ownership
            artifact_data: CodeArtifactCreate with artifact details

        Returns:
            Created CodeArtifact with generated ID and timestamps

        Raises:
            NotFoundError: If project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                await ensure_project_owned(session, user_id, artifact_data.project_id)

                # Create ORM model from Pydantic
                artifact_table = build_code_artifact_row(user_id, artifact_data)

                session.add(artifact_table)
                await session.commit()
                await session.refresh(artifact_table)

                # Convert ORM to Pydantic
                return CodeArtifact.model_validate(artifact_table)

        except NotFoundError:
            raise
        except Exception as e:
            logger.error(
                "Failed to create code artifact",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def get_code_artifact_by_id(
        self,
        user_id: UUID,
        artifact_id: int,
    ) -> CodeArtifact | None:
        """Get artifact by ID with ownership check

        Args:
            user_id: User ID for ownership verification
            artifact_id: Artifact ID to retrieve

        Returns:
            CodeArtifact if found and owned by user, None otherwise
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Query with ownership check
                stmt = select(CodeArtifactsTable).where(
                    CodeArtifactsTable.id == artifact_id,
                    CodeArtifactsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                artifact_table = result.scalar_one_or_none()

                if not artifact_table:
                    return None

                return CodeArtifact.model_validate(artifact_table)

        except Exception as e:
            logger.error(
                f"Failed to get code artifact {artifact_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "artifact_id": artifact_id,
                    "error": str(e),
                },
            )
            raise

    async def list_code_artifacts(
        self,
        user_id: UUID,
        project_id: int | None = None,
        language: str | None = None,
        tags: list[str] | None = None,
    ) -> list[CodeArtifactSummary]:
        """List artifacts with optional filtering

        Args:
            user_id: User ID for ownership filtering
            project_id: Optional filter by project
            language: Optional filter by programming language
            tags: Optional filter by tags (returns artifacts with ANY of these tags)

        Returns:
            List of CodeArtifactSummary (lightweight, excludes full code)
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Build query with filters
                stmt = select(CodeArtifactsTable).where(
                    CodeArtifactsTable.user_id == str(user_id),
                )

                if project_id is not None:
                    stmt = stmt.where(CodeArtifactsTable.project_id == project_id)

                if language:
                    # Case-insensitive language match (stored as lowercase)
                    stmt = stmt.where(CodeArtifactsTable.language == language.lower())

                if tags:
                    # SQLite JSON array search - finds artifacts with ANY of the provided tags
                    tag_conditions = [
                        func.json_extract(CodeArtifactsTable.tags, "$").like(f'%"{tag}"%')
                        for tag in tags
                    ]
                    stmt = stmt.where(or_(*tag_conditions))

                # Order by creation date (newest first)
                stmt = stmt.order_by(CodeArtifactsTable.created_at.desc())

                result = await session.execute(stmt)
                artifacts = result.scalars().all()

                return [CodeArtifactSummary.model_validate(a) for a in artifacts]

        except Exception as e:
            logger.error(
                "Failed to list code artifacts",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "error": str(e),
                },
            )
            raise

    async def list_code_artifacts_page(
        self,
        user_id: UUID,
        project_id: int | None = None,
        language: str | None = None,
        tags: list[str] | None = None,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[CodeArtifactSummary], int]:
        """Return a counted SQL page using only summary columns."""
        async with self.db_adapter.session(user_id) as session:
            conditions = [CodeArtifactsTable.user_id == str(user_id)]
            if project_id is not None:
                conditions.append(CodeArtifactsTable.project_id == project_id)
            if language:
                conditions.append(CodeArtifactsTable.language == language.lower())
            if tags:
                # Preserve the existing SQLite LIKE semantics, including wildcards.
                tag_conditions = [
                    func.json_extract(CodeArtifactsTable.tags, "$").like(f'%"{tag}"%')
                    for tag in tags
                ]
                conditions.append(or_(*tag_conditions))

            count_stmt = select(func.count(CodeArtifactsTable.id)).where(*conditions)
            total = await session.scalar(count_stmt)
            stmt = (
                select(
                    CodeArtifactsTable.id,
                    CodeArtifactsTable.title,
                    CodeArtifactsTable.description,
                    CodeArtifactsTable.language,
                    CodeArtifactsTable.tags,
                    CodeArtifactsTable.project_id,
                    CodeArtifactsTable.created_at,
                    CodeArtifactsTable.updated_at,
                )
                .where(*conditions)
                .order_by(
                    CodeArtifactsTable.created_at.desc(),
                    CodeArtifactsTable.id.desc(),
                )
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            return [CodeArtifactSummary.model_validate(row) for row in result.mappings().all()], total or 0

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            artifact_ids: list[int],
    ) -> list[CodeArtifactTitleEntry]:
        """Return id and title for the caller-owned code artifacts among these ids.

        Ids that are missing or owned by another user are omitted.
        """
        if not artifact_ids:
            return []
        async with self.db_adapter.session(user_id) as session:
            rows = (await session.execute(
                select(CodeArtifactsTable.id, CodeArtifactsTable.title).where(
                    CodeArtifactsTable.user_id == str(user_id),
                    CodeArtifactsTable.id.in_(artifact_ids),
                ),
            )).all()
        by_id = {row[0]: row[1] for row in rows}
        return [
            CodeArtifactTitleEntry(id=artifact_id, title=by_id[artifact_id])
            for artifact_id in artifact_ids
            if artifact_id in by_id
        ]

    async def update_code_artifact(
        self,
        user_id: UUID,
        artifact_id: int,
        artifact_data: CodeArtifactUpdate,
    ) -> CodeArtifact:
        """Update artifact (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            artifact_id: Artifact ID to update
            artifact_data: CodeArtifactUpdate with fields to change

        Returns:
            Updated CodeArtifact

        Raises:
            NotFoundError: If artifact not found or not owned by user,
                or project_id is not one of the user's projects
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Fetch existing artifact
                stmt = select(CodeArtifactsTable).where(
                    CodeArtifactsTable.id == artifact_id,
                    CodeArtifactsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                artifact_table = result.scalar_one_or_none()

                if not artifact_table:
                    raise NotFoundError(f"Code artifact {artifact_id} not found")

                # Update only provided fields (PATCH). The caller-supplied
                # version token is a precondition, never stored; the stored
                # token advances by one from the compare-and-swap base.
                update_data = artifact_data.model_dump(
                    exclude_unset=True, exclude={"version"},
                )
                await ensure_project_owned(session, user_id, update_data.get("project_id"))

                # Ensure language is lowercase if being updated
                if update_data.get("language"):
                    update_data["language"] = update_data["language"].lower()

                update_data["version"] = artifact_table.version + 1
                update_data["updated_at"] = datetime.now(UTC)

                stmt = (
                    update(CodeArtifactsTable)
                    .where(
                        CodeArtifactsTable.id == artifact_id,
                        CodeArtifactsTable.user_id == str(user_id),
                        CodeArtifactsTable.version == artifact_table.version,
                    )
                    .values(**update_data)
                    .returning(CodeArtifactsTable)
                )
                result = await session.execute(stmt)
                updated = result.scalar_one_or_none()
                if updated is None:
                    current = (
                        await session.execute(
                            select(CodeArtifactsTable.version).where(
                                CodeArtifactsTable.id == artifact_id,
                                CodeArtifactsTable.user_id == str(user_id),
                            ),
                        )
                    ).scalar_one_or_none()
                    if current is None:
                        raise NotFoundError(f"Code artifact {artifact_id} not found")
                    raise ConflictError(
                        f"Code artifact {artifact_id} version conflict: expected "
                        f"{artifact_table.version}, current version is {current}. "
                        f"The artifact was modified since it was read; re-read and retry.",
                    )

                await session.commit()

                return CodeArtifact.model_validate(updated)

        except (NotFoundError, ConflictError):
            raise
        except Exception as e:
            logger.error(
                f"Failed to update code artifact {artifact_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "artifact_id": artifact_id,
                    "error": str(e),
                },
            )
            raise

    async def delete_code_artifact(
        self,
        user_id: UUID,
        artifact_id: int,
    ) -> bool:
        """Delete artifact (cascade removes associations)

        Args:
            user_id: User ID for ownership verification
            artifact_id: Artifact ID to delete

        Returns:
            True if deleted, False if not found or not owned by user
        """
        try:
            async with self.db_adapter.session(user_id) as session:
                # Check ownership and get artifact
                stmt = select(CodeArtifactsTable).where(
                    CodeArtifactsTable.id == artifact_id,
                    CodeArtifactsTable.user_id == str(user_id),
                )

                result = await session.execute(stmt)
                artifact_table = result.scalar_one_or_none()

                if not artifact_table:
                    return False

                await session.delete(artifact_table)
                await session.commit()

                return True

        except Exception as e:
            logger.error(
                f"Failed to delete code artifact {artifact_id}",
                exc_info=True,
                extra={
                    "user_id": str(user_id),
                    "artifact_id": artifact_id,
                    "error": str(e),
                },
            )
            raise

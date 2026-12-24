"""Protocol (interface) for File Repository

Defines the contract for file data access operations.
Concrete implementations must provide all methods defined here.
"""
from typing import Protocol
from uuid import UUID

from app.models.file_models import (
    File,
    FileCreate,
    FileSummary,
    FileTitleEntry,
    FileUpdate,
)
from app.models.graph_models import GraphProjectionEntry


class FileRepository(Protocol):
    """Contract for File Repository operations

    All repository implementations must provide these methods.
    Services depend on this protocol, not concrete implementations.
    """

    async def create_file(
        self,
        user_id: UUID,
        file_data: FileCreate,
    ) -> File:
        """Create a new file

        Args:
            user_id: User ID for ownership
            file_data: FileCreate with filename, description, data (base64), mime_type, tags

        Returns:
            Created File with generated ID, size_bytes, and timestamps

        Raises:
            ValidationError: If file_data is invalid
        """
        ...

    async def get_file_by_id(
        self,
        user_id: UUID,
        file_id: int,
    ) -> File | None:
        """Get a single file by ID (includes base64 data)

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to retrieve

        Returns:
            File if found and owned by user, None otherwise
        """
        ...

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
            Sorted by creation date (newest first)
        """
        ...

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
        """Return a bounded summary page and the full matching count."""
        ...

    async def list_titles_by_ids(
        self,
        user_id: UUID,
        file_ids: list[int],
    ) -> list[FileTitleEntry]:
        """Return id and title for the caller-owned files among these ids.

        The entry's ``title`` is the file's ``filename``, because files have no
        title field. Ids that are missing or owned by another user are omitted.
        """
        ...

    async def list_graph_entries(
        self,
        user_id: UUID,
        *,
        project_id: int | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[GraphProjectionEntry], int]:
        """Narrow file rows (id, filename as label, project_id) for the
        compact projection. Same user/project predicates and
        created_at-desc ordering as ``list_files``. ``limit=None``
        returns every matching file. Returns (entries, total_count)."""
        ...

    async def update_file(
        self,
        user_id: UUID,
        file_id: int,
        file_data: FileUpdate,
    ) -> File:
        """Update an existing file (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to update
            file_data: FileUpdate with fields to change

        Returns:
            Updated File

        Raises:
            NotFoundError: If file not found or not owned by user
            ValidationError: If update data is invalid
        """
        ...

    async def delete_file(
        self,
        user_id: UUID,
        file_id: int,
    ) -> bool:
        """Delete a file

        Cascade removes memory/entity associations. Memories/entities are preserved.

        Args:
            user_id: User ID for ownership verification
            file_id: File ID to delete

        Returns:
            True if deleted, False if not found or not owned by user
        """
        ...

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
            List of (memory_id, title) tuples for memories linked to this file

        Raises:
            NotFoundError: If file not found or not owned by user
        """
        ...

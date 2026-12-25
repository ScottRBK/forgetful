"""Protocol (interface) for Document Repository

Defines the contract for document data access operations.
Concrete implementations must provide all methods defined here.
"""
from typing import Protocol
from uuid import UUID

from app.models.document_models import (
    Document,
    DocumentCreate,
    DocumentSummary,
    DocumentTitleEntry,
    DocumentUpdate,
)
from app.models.graph_models import GraphProjectionEntry


class DocumentRepository(Protocol):
    """Contract for Document Repository operations

    All repository implementations must provide these methods.
    Services depend on this protocol, not concrete implementations.
    """

    async def create_document(
        self,
        user_id: UUID,
        document_data: DocumentCreate,
    ) -> Document:
        """Create a new document

        Args:
            user_id: User ID for ownership
            document_data: DocumentCreate with title, description, content, etc.

        Returns:
            Created Document with generated ID and timestamps

        Raises:
            ValidationError: If document_data is invalid
        """
        ...

    async def get_document_by_id(
        self,
        user_id: UUID,
        document_id: int,
    ) -> Document | None:
        """Get a single document by ID

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to retrieve

        Returns:
            Document if found and owned by user, None otherwise
        """
        ...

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
            document_type: Optional filter by document type (e.g., 'markdown', 'text')
            tags: Optional filter by tags (returns documents with ANY of these tags)

        Returns:
            List of DocumentSummary (lightweight, excludes full content)
            Sorted by creation date (newest first)
        """
        ...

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
        """Return a bounded summary page and the full matching count."""
        ...

    async def list_titles_by_ids(
        self,
        user_id: UUID,
        document_ids: list[int],
    ) -> list[DocumentTitleEntry]:
        """Return id and title for the caller-owned documents among these ids.

        Ids that are missing or owned by another user are omitted.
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
        """Narrow document rows (id, title, project_id) for the compact
        projection. Same user/project predicates and created_at-desc
        ordering as ``list_documents``. ``limit=None`` returns every
        matching document. Returns (entries, total_count)."""
        ...

    async def update_document(
        self,
        user_id: UUID,
        document_id: int,
        document_data: DocumentUpdate,
    ) -> Document:
        """Update an existing document (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to update
            document_data: DocumentUpdate with fields to change

        Returns:
            Updated Document

        Raises:
            NotFoundError: If document not found or not owned by user
            ValidationError: If update data is invalid
        """
        ...

    async def delete_document(
        self,
        user_id: UUID,
        document_id: int,
    ) -> bool:
        """Delete a document

        Cascade removes memory associations. Memories are preserved.

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to delete

        Returns:
            True if deleted, False if not found or not owned by user
        """
        ...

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
            List of (memory_id, title) tuples for memories linked to this document

        Raises:
            NotFoundError: If document not found or not owned by user
        """
        ...

"""Document Service - Business logic for document operations

This service implements functionality for managing documents:
    - CRUD operations (create, read, update, delete)
    - Filtering and search
    - Project association
    - Memory linking (via memory service)
"""
from typing import TYPE_CHECKING
from uuid import UUID

from app.config.logging_config import logging
from app.config.settings import settings
from app.exceptions import ConflictError, NotFoundError, PreconditionFailedError
from app.models.activity_models import (
    ActionType,
    ActivityEvent,
    ActorType,
    EntityType,
)
from app.models.document_models import (
    Document,
    DocumentCreate,
    DocumentSummary,
    DocumentTitleEntry,
    DocumentUpdate,
)
from app.models.write_plugin_models import (
    DocumentDeletedRequest,
    DocumentDeleteResult,
    DocumentDeleteSubmission,
    DocumentSavedRequest,
    DocumentWriteRequest,
    DocumentWriteResult,
)
from app.protocols.document_protocol import DocumentRepository
from app.utils.provenance import (
    apply_provenance_defaults,
    apply_provenance_defaults_for_update,
)
from app.utils.pydantic_helper import get_changed_fields

if TYPE_CHECKING:
    from app.events import EventBus
    from app.services.document_write_plugin_service import DocumentWritePluginService

logger = logging.getLogger(__name__)


class DocumentService:
    """Service layer for document operations

    Handles business logic for creating, updating, querying, and deleting documents.
    Uses repository protocol for data access.
    """

    def __init__(
        self,
        document_repo: DocumentRepository,
        event_bus: "EventBus | None" = None,
        write_plugin: "DocumentWritePluginService | None" = None,
    ):
        """Initialize with repository protocol (not concrete implementation)

        Args:
            document_repo: Document repository implementing the protocol
            event_bus: Optional event bus for activity tracking
        """
        self.document_repo = document_repo
        self._event_bus = event_bus
        self._write_plugin = write_plugin
        logger.info("Document service initialized")

    async def _emit_event(
        self,
        user_id: UUID,
        entity_type: EntityType,
        entity_id: int,
        action: ActionType,
        snapshot: dict,
        changes: dict | None = None,
        metadata: dict | None = None,
    ) -> None:
        """Emit an activity event to the event bus.

        This is a no-op if no event bus is configured.

        Args:
            user_id: User ID for the event
            entity_type: Type of entity (document)
            entity_id: ID of the entity
            action: Action that occurred (created, updated, deleted, etc.)
            snapshot: Full entity state at event time
            changes: Field changes for updates
            metadata: Additional context
        """
        if self._event_bus is None:
            return

        event = ActivityEvent(
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            changes=changes,
            snapshot=snapshot,
            actor=ActorType.USER,
            metadata=metadata,
            user_id=str(user_id),
        )

        await self._event_bus.emit(event)

    async def create_document(
        self,
        user_id: UUID,
        document_data: DocumentCreate,
    ) -> DocumentWriteResult:
        """Create new document

        Args:
            user_id: User ID for ownership
            document_data: DocumentCreate with title, description, content, etc.

        Returns:
            DocumentWriteResult with the created document and any plugin warnings
        """
        logger.info(
            "creating document",
            extra={
                "title": document_data.title[:50],
                "document_type": document_data.document_type,
                "user_id": str(user_id),
            },
        )

        submitted = document_data.model_copy(deep=True)
        document_data = apply_provenance_defaults(document_data)
        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("create"):
            plugin_warnings = await self._write_plugin.before_save(DocumentWriteRequest(
                operation="create", user_id=user_id, submitted=submitted, previous=None,
                proposed=DocumentCreate.model_validate(
                    document_data.model_dump(include=set(DocumentCreate.model_fields)),
                ),
            ))
        document = await self.document_repo.create_document(
            user_id=user_id,
            document_data=document_data,
        )

        logger.info(
            "document created",
            extra={
                "document_id": document.id,
                "user_id": str(user_id),
            },
        )

        # Emit created event
        await self._emit_event(
            user_id=user_id,
            entity_type=EntityType.DOCUMENT,
            entity_id=document.id,
            action=ActionType.CREATED,
            snapshot=document.model_dump(mode="json"),
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(DocumentSavedRequest(
                operation="create", user_id=user_id, previous=None, saved=document,
            ))

        return DocumentWriteResult(document=document, plugin_warnings=plugin_warnings)

    async def get_document(
        self,
        user_id: UUID,
        document_id: int,
    ) -> Document:
        """Get document by ID with ownership verification

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to retrieve

        Returns:
            Document with full details

        Raises:
            NotFoundError: If document not found or not owned by user
        """
        logger.info(
            "getting document",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        document = await self.document_repo.get_document_by_id(
            user_id=user_id,
            document_id=document_id,
        )

        if not document:
            raise NotFoundError(f"Document {document_id} not found")

        logger.info(
            "document retrieved",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        # Emit read event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.DOCUMENT,
                entity_id=document_id,
                action=ActionType.READ,
                snapshot=document.model_dump(mode="json"),
            )

        return document

    async def get_document_memories(
        self,
        user_id: UUID,
        document_id: int,
    ) -> tuple[list[int], int, list[tuple[int, str]]]:
        """Get all memories linked to a specific document

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to get memories for

        Returns:
            Tuple of (memory_ids_list, count, memories) where memories is a list of
            (memory_id, title) tuples in the same order as memory_ids_list

        Raises:
            NotFoundError: If document not found or not owned by user
        """
        logger.info(
            "getting document memories",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        memories = await self.document_repo.get_document_memories(
            user_id=user_id,
            document_id=document_id,
        )
        memory_ids = [memory_id for memory_id, _ in memories]

        logger.info(
            "document memories retrieved",
            extra={
                "document_id": document_id,
                "count": len(memory_ids),
                "user_id": str(user_id),
            },
        )

        return memory_ids, len(memory_ids), memories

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
        logger.info(
            "listing documents",
            extra={
                "user_id": str(user_id),
                "project_id": project_id,
                "document_type": document_type,
                "tags": tags,
            },
        )

        documents = await self.document_repo.list_documents(
            user_id=user_id,
            project_id=project_id,
            document_type=document_type,
            tags=tags,
        )

        logger.info(
            "documents retrieved",
            extra={
                "count": len(documents),
                "user_id": str(user_id),
            },
        )

        # Emit queried event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.DOCUMENT,
                entity_id=0,  # Query spans multiple documents
                action=ActionType.QUERIED,
                snapshot={
                    "result_ids": [d.id for d in documents],
                    "total_count": len(documents),
                },
                metadata={
                    "project_id": project_id,
                    "document_type": document_type,
                    "tags": tags,
                },
            )

        return documents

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
        """Return one bounded page and its full filtered total for REST callers."""
        items, total = await self.document_repo.list_documents_page(
            user_id=user_id,
            project_id=project_id,
            document_type=document_type,
            tags=tags,
            limit=limit,
            offset=offset,
        )
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.DOCUMENT,
                entity_id=0,
                action=ActionType.QUERIED,
                snapshot={
                    "result_ids": [item.id for item in items],
                    "total_count": total,
                },
                metadata={
                    "project_id": project_id,
                    "document_type": document_type,
                    "tags": tags,
                    "limit": limit,
                    "offset": offset,
                },
            )
        return items, total

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            document_ids: list[int],
    ) -> list[DocumentTitleEntry]:
        """Resolve document ids to titles, omitting ids the caller cannot read."""
        return await self.document_repo.list_titles_by_ids(
            user_id=user_id,
            document_ids=document_ids,
        )

    @staticmethod
    def _validate_expected_version(
            expected_version: int | None,
            existing_document: Document,
    ) -> None:
        """Reject a stale update against the record's current version.

        Ownership must already have been established by the caller (the
        user-scoped fetch), because the messages below name the current
        revision. A token below the current version was issued for an
        earlier revision and the record has moved on: ``ConflictError``
        (HTTP 409). A token above the current version was never issued
        for this revision: ``PreconditionFailedError`` (HTTP 412). No
        token means no check, preserving pre-token callers; the
        repository compare-and-swap on the freshly read version still
        closes the in-request race.
        """
        if expected_version is None or expected_version == existing_document.version:
            return
        if expected_version < existing_document.version:
            raise ConflictError(
                f"Document {existing_document.id} version conflict: expected "
                f"{expected_version}, current version is {existing_document.version}. "
                f"The document was modified since it was read; re-read and retry.",
            )
        raise PreconditionFailedError(
            f"Document {existing_document.id} precondition failed: supplied version "
            f"{expected_version} does not match current version "
            f"{existing_document.version}.",
        )

    async def update_document(
        self,
        user_id: UUID,
        document_id: int,
        document_data: DocumentUpdate,
    ) -> DocumentWriteResult:
        """Update existing document (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to update
            document_data: DocumentUpdate with fields to change

        Returns:
            DocumentWriteResult with the updated document and any plugin warnings

        Raises:
            NotFoundError: If document not found or not owned by user
        """
        logger.info(
            "updating document",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        submitted = document_data.model_copy(deep=True)
        document_data = apply_provenance_defaults_for_update(document_data)

        # Get existing document for change detection
        existing_document = await self.document_repo.get_document_by_id(
            user_id=user_id,
            document_id=document_id,
        )

        if not existing_document:
            raise NotFoundError(f"Document {document_id} not found")

        # Ownership was established by the user-scoped fetch above, so a
        # mismatched token cannot leak revision state to a non-owner.
        expected_version = document_data.version
        self._validate_expected_version(expected_version, existing_document)

        # Detect changes
        changed_fields = get_changed_fields(
            input_model=document_data, existing_model=existing_document,
        )
        # The token is a precondition, not a content change.
        changed_fields.pop("version", None)

        plugin_warnings = []
        if changed_fields and self._write_plugin and self._write_plugin.has_before("update"):
            # proposed must mirror DocumentRepository.update_document merge rules.
            merged = existing_document.model_dump(include=set(DocumentCreate.model_fields))
            updates = document_data.model_dump(exclude_unset=True)
            updates.pop("version", None)
            merged.update(updates)
            if updates.get("content"):
                merged["size_bytes"] = len(updates["content"].encode("utf-8"))
            proposed = DocumentCreate.model_validate(merged)
            plugin_warnings = await self._write_plugin.before_save(DocumentWriteRequest(
                operation="update", user_id=user_id, submitted=submitted,
                previous=existing_document.model_copy(deep=True), proposed=proposed,
            ))
            existing_document = await self.document_repo.get_document_by_id(
                user_id=user_id, document_id=document_id,
            )
            if not existing_document:
                raise NotFoundError(f"Document {document_id} not found")
            # Re-check against the refreshed, user-scoped record: the plugin
            # await opened a window for a concurrent write.
            self._validate_expected_version(expected_version, existing_document)
            changed_fields = get_changed_fields(
                input_model=document_data, existing_model=existing_document,
            )
            changed_fields.pop("version", None)
            if not changed_fields:
                return DocumentWriteResult(
                    document=existing_document, plugin_warnings=plugin_warnings,
                )

        document = await self.document_repo.update_document(
            user_id=user_id,
            document_id=document_id,
            document_data=document_data,
        )

        logger.info(
            "document updated",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        # Emit updated event with changes
        if changed_fields:
            changes_dict = {
                field: {"old": old, "new": new}
                for field, (old, new) in changed_fields.items()
            }
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.DOCUMENT,
                entity_id=document_id,
                action=ActionType.UPDATED,
                snapshot=document.model_dump(mode="json"),
                changes=changes_dict,
            )
            if self._write_plugin:
                previous = existing_document.model_copy(deep=True)
                plugin_warnings += await self._write_plugin.after_save(DocumentSavedRequest(
                    operation="update", user_id=user_id, saved=document, previous=previous,
                ))

        return DocumentWriteResult(document=document, plugin_warnings=plugin_warnings)

    async def delete_document(
        self,
        user_id: UUID,
        document_id: int,
        expected_version: int | None = None,
    ) -> DocumentDeleteResult:
        """Delete document (cascade removes memory associations)

        Args:
            user_id: User ID for ownership verification
            document_id: Document ID to delete

        Returns:
            DocumentDeleteResult with deleted status and any plugin warnings
        """
        logger.info(
            "deleting document",
            extra={
                "document_id": document_id,
                "user_id": str(user_id),
            },
        )

        # Fetch document before deletion for snapshot
        existing_document = await self.document_repo.get_document_by_id(
            user_id=user_id,
            document_id=document_id,
        )
        # Optional delete guard: a stale token refuses before the plugin or
        # any mutation, after ownership has been established by the fetch.
        # No token preserves today's unconditional delete.
        if existing_document:
            self._validate_expected_version(expected_version, existing_document)

        plugin_warnings = []
        if existing_document and self._write_plugin and self._write_plugin.has_before("delete"):
            plugin_warnings = await self._write_plugin.before_save(DocumentWriteRequest(
                operation="delete", user_id=user_id,
                submitted=DocumentDeleteSubmission(document_id=document_id),
                previous=existing_document.model_copy(deep=True), proposed=None,
            ))
            existing_document = await self.document_repo.get_document_by_id(
                user_id=user_id, document_id=document_id,
            )
            if not existing_document:
                return DocumentDeleteResult(
                    deleted=False, plugin_warnings=plugin_warnings,
                )

        success = await self.document_repo.delete_document(
            user_id=user_id,
            document_id=document_id,
        )

        if success:
            logger.info(
                "document deleted",
                extra={
                    "document_id": document_id,
                    "user_id": str(user_id),
                },
            )

            # Emit deleted event with pre-deletion snapshot
            if existing_document:
                await self._emit_event(
                    user_id=user_id,
                    entity_type=EntityType.DOCUMENT,
                    entity_id=document_id,
                    action=ActionType.DELETED,
                    snapshot=existing_document.model_dump(mode="json"),
                )
                if self._write_plugin:
                    plugin_warnings += await self._write_plugin.after_save(DocumentDeletedRequest(
                        user_id=user_id, deleted_document_id=document_id,
                        previous=existing_document.model_copy(deep=True),
                    ))
        else:
            logger.warning(
                "document not found for deletion",
                extra={
                    "document_id": document_id,
                    "user_id": str(user_id),
                },
            )

        return DocumentDeleteResult(deleted=success, plugin_warnings=plugin_warnings)

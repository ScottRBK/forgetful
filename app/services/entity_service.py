"""Entity Service - Business logic for entity and entity relationship operations

This service implements functionality for managing entities and their relationships:
    - Entity CRUD operations (create, read, update, delete)
    - Entity filtering and search
    - Project association
    - Memory linking
    - Entity relationship management (knowledge graph)
"""
from typing import TYPE_CHECKING
from uuid import UUID

from app.config.logging_config import logging
from app.config.settings import settings
from app.exceptions import NotFoundError
from app.models.activity_models import (
    ActionType,
    ActivityEvent,
    ActorType,
)
from app.models.activity_models import (
    EntityType as ActivityEntityType,  # Alias to avoid conflict with entity_models.EntityType
)
from app.models.entity_models import (
    Entity,
    EntityCreate,
    EntityRelationship,
    EntityRelationshipCreate,
    EntityRelationshipUpdate,
    EntitySummary,
    EntityType,
    EntityUpdate,
)
from app.models.graph_models import GraphProjectionEntry
from app.models.write_plugin_models import (
    EntityDeletedRequest,
    EntityDeleteResult,
    EntityDeleteSubmission,
    EntityRelationshipDeletedRequest,
    EntityRelationshipDeleteResult,
    EntityRelationshipDeleteSubmission,
    EntityRelationshipSavedRequest,
    EntityRelationshipWriteRequest,
    EntityRelationshipWriteResult,
    EntitySavedRequest,
    EntityWriteRequest,
    EntityWriteResult,
)
from app.protocols.entity_protocol import EntityRepository
from app.utils.provenance import (
    apply_provenance_defaults,
    apply_provenance_defaults_for_update,
)
from app.utils.pydantic_helper import filter_none_values, get_changed_fields

if TYPE_CHECKING:
    from app.events import EventBus
    from app.services.entity_relationship_plugin_service import (
        EntityRelationshipPluginService,
    )
    from app.services.entity_write_plugin_service import EntityWritePluginService

logger = logging.getLogger(__name__)


class EntityService:
    """Service layer for entity and entity relationship operations

    Handles business logic for creating, updating, querying, and deleting entities
    and their relationships. Uses repository protocol for data access.
    """

    def __init__(
        self,
        entity_repo: EntityRepository,
        event_bus: "EventBus | None" = None,
        write_plugin: "EntityWritePluginService | None" = None,
        relationship_plugin: "EntityRelationshipPluginService | None" = None,
    ):
        """Initialize with repository protocol (not concrete implementation)

        Args:
            entity_repo: Entity repository implementing the protocol
            event_bus: Optional event bus for activity tracking
            write_plugin: Optional Entity Plugin runner
            relationship_plugin: Optional Entity Relationship Plugin runner
        """
        self.entity_repo = entity_repo
        self._event_bus = event_bus
        self._write_plugin = write_plugin
        self._relationship_plugin = relationship_plugin
        logger.info("Entity service initialized")

    async def _emit_event(
        self,
        user_id: UUID,
        entity_type: ActivityEntityType,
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
            entity_type: Type of entity (entity, entity_memory_link, entity_relationship)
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

    # Entity CRUD operations

    async def create_entity(
        self,
        user_id: UUID,
        entity_data: EntityCreate,
    ) -> EntityWriteResult:
        """Create new entity

        Args:
            user_id: User ID for ownership
            entity_data: EntityCreate with name, type, notes, etc.

        Returns:
            Created entity and any plugin warnings
        """
        logger.info(
            "creating entity",
            extra={
                "entity_name": entity_data.name[:50],
                "entity_type": entity_data.entity_type.value,
                "user_id": str(user_id),
            },
        )

        submitted = entity_data.model_copy(deep=True)
        entity_data = apply_provenance_defaults(entity_data)
        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("create"):
            plugin_warnings = await self._write_plugin.before_save(EntityWriteRequest(
                operation="create", user_id=user_id, submitted=submitted, previous=None,
                proposed=EntityCreate.model_validate(
                    entity_data.model_dump(include=set(EntityCreate.model_fields)),
                ),
            ))
        entity = await self.entity_repo.create_entity(
            user_id=user_id,
            entity_data=entity_data,
        )

        logger.info(
            "entity created",
            extra={
                "entity_id": entity.id,
                "user_id": str(user_id),
            },
        )

        # Emit created event
        await self._emit_event(
            user_id=user_id,
            entity_type=ActivityEntityType.ENTITY,
            entity_id=entity.id,
            action=ActionType.CREATED,
            snapshot=entity.model_dump(mode="json"),
        )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(EntitySavedRequest(
                operation="create", user_id=user_id, previous=None, saved=entity,
            ))

        return EntityWriteResult(entity=entity, plugin_warnings=plugin_warnings)

    async def get_entity(
        self,
        user_id: UUID,
        entity_id: int,
    ) -> Entity:
        """Get entity by ID with ownership verification

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to retrieve

        Returns:
            Entity with full details

        Raises:
            NotFoundError: If entity not found or not owned by user
        """
        logger.info(
            "getting entity",
            extra={
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        entity = await self.entity_repo.get_entity_by_id(
            user_id=user_id,
            entity_id=entity_id,
        )

        if not entity:
            raise NotFoundError(f"Entity {entity_id} not found")

        logger.info(
            "entity retrieved",
            extra={
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        # Emit read event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY,
                entity_id=entity_id,
                action=ActionType.READ,
                snapshot=entity.model_dump(mode="json"),
            )

        return entity

    async def list_entities(
        self,
        user_id: UUID,
        project_ids: list[int] | None = None,
        entity_type: EntityType | None = None,
        tags: list[str] | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
        internal: bool = False,
    ) -> tuple[list[EntitySummary], int]:
        """List entities with optional filtering and pagination

        Args:
            user_id: User ID for ownership filtering
            project_ids: Optional filter by projects (returns entities associated with ANY of these projects)
            entity_type: Optional filter by entity type
            tags: Optional filter by tags (returns entities with ANY of these tags)
            q: Literal substring filter on name or one AKA value (optional)
            limit: Maximum number of entities to return (default 20)
            offset: Number of entities to skip (default 0)

        Returns:
            Tuple of (entities, total_count) where:
            - entities: List of EntitySummary (lightweight, excludes notes)
            - total_count: Total matching entities before pagination
        """
        logger.info(
            "listing entities",
            extra={
                "user_id": str(user_id),
                "project_ids": project_ids,
                "entity_type": entity_type.value if entity_type else None,
                "tags": tags,
                "q": q,
                "limit": limit,
                "offset": offset,
            },
        )

        entities, total = await self.entity_repo.list_entities(
            user_id=user_id,
            project_ids=project_ids,
            entity_type=entity_type,
            tags=tags,
            q=q,
            limit=limit,
            offset=offset,
        )

        logger.info(
            "entities retrieved",
            extra={
                "count": len(entities),
                "total": total,
                "user_id": str(user_id),
            },
        )

        # Emit queried event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY,
                entity_id=0,  # Query spans multiple entities
                action=ActionType.INTERNAL if internal else ActionType.QUERIED,
                snapshot=(
                    {"count": len(entities), "total_count": total}
                    if internal
                    else {"result_ids": [e.id for e in entities], "total_count": total}
                ),
                metadata={
                    "project_ids": project_ids,
                    "entity_type": entity_type.value if entity_type else None,
                    "tags": tags,
                    "q": q,
                    "limit": limit,
                    "offset": offset,
                },
            )

        return entities, total

    async def list_graph_entries(
        self,
        user_id: UUID,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[GraphProjectionEntry], int]:
        """Narrow entity rows for the compact graph projection."""
        return await self.entity_repo.list_graph_entries(
            user_id=user_id, limit=limit, offset=offset,
        )

    async def search_entities(
        self,
        user_id: UUID,
        search_query: str,
        entity_type: EntityType | None = None,
        tags: list[str] | None = None,
        limit: int = 20,
    ) -> list[EntitySummary]:
        """Search entities by name using text matching

        Args:
            user_id: User ID for ownership filtering
            search_query: Text to search for in entity name
            entity_type: Optional filter by entity type
            tags: Optional filter by tags (returns entities with ANY of these tags)
            limit: Maximum number of results to return

        Returns:
            List of EntitySummary matching the search
        """
        logger.info(
            "searching entities",
            extra={
                "user_id": str(user_id),
                "query": search_query,
                "entity_type": entity_type.value if entity_type else None,
                "tags": tags,
                "limit": limit,
            },
        )

        entities = await self.entity_repo.search_entities(
            user_id=user_id,
            search_query=search_query,
            entity_type=entity_type,
            tags=tags,
            limit=limit,
        )

        logger.info(
            "entity search completed",
            extra={
                "count": len(entities),
                "user_id": str(user_id),
            },
        )

        # Emit queried event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY,
                entity_id=0,  # Query spans multiple entities
                action=ActionType.QUERIED,
                snapshot={
                    "result_ids": [e.id for e in entities],
                    "total_count": len(entities),
                },
                metadata={
                    "search_query": search_query,
                    "entity_type": entity_type.value if entity_type else None,
                    "tags": tags,
                    "limit": limit,
                },
            )

        return entities

    async def update_entity(
        self,
        user_id: UUID,
        entity_id: int,
        entity_data: EntityUpdate,
    ) -> EntityWriteResult:
        """Update existing entity (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to update
            entity_data: EntityUpdate with fields to change

        Returns:
            Updated entity and any plugin warnings

        Raises:
            NotFoundError: If entity not found or not owned by user
        """
        logger.info(
            "updating entity",
            extra={
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        submitted = entity_data.model_copy(deep=True)
        entity_data = EntityUpdate.model_validate(
            filter_none_values(**entity_data.model_dump(exclude_unset=True)),
        )
        entity_data = apply_provenance_defaults_for_update(entity_data)

        # Get existing entity for change detection
        existing_entity = await self.entity_repo.get_entity_by_id(
            user_id=user_id,
            entity_id=entity_id,
        )

        if not existing_entity:
            raise NotFoundError(f"Entity {entity_id} not found")

        # Detect changes
        changed_fields = get_changed_fields(
            input_model=entity_data, existing_model=existing_entity,
        )

        plugin_warnings = []
        if changed_fields and self._write_plugin and self._write_plugin.has_before("update"):
            proposed_data = existing_entity.model_dump(include=set(EntityCreate.model_fields))
            updates = entity_data.model_dump(exclude_unset=True)
            # Explicit nulls were removed before provenance and change detection.
            relationships = {"project_ids"}
            proposed_data.update({
                key: value for key, value in updates.items()
                if key not in relationships or value is not None
            })
            proposed = EntityCreate.model_validate(proposed_data)
            plugin_warnings = await self._write_plugin.before_save(EntityWriteRequest(
                operation="update", user_id=user_id, submitted=submitted,
                previous=existing_entity.model_copy(deep=True), proposed=proposed,
            ))
            existing_entity = await self.entity_repo.get_entity_by_id(
                user_id=user_id, entity_id=entity_id,
            )
            if not existing_entity:
                raise NotFoundError(f"Entity {entity_id} not found")
            changed_fields = get_changed_fields(
                input_model=entity_data, existing_model=existing_entity,
            )
            if not changed_fields:
                return EntityWriteResult(
                    entity=existing_entity, plugin_warnings=plugin_warnings,
                )

        entity = await self.entity_repo.update_entity(
            user_id=user_id,
            entity_id=entity_id,
            entity_data=entity_data,
        )

        logger.info(
            "entity updated",
            extra={
                "entity_id": entity_id,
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
                entity_type=ActivityEntityType.ENTITY,
                entity_id=entity_id,
                action=ActionType.UPDATED,
                snapshot=entity.model_dump(mode="json"),
                changes=changes_dict,
            )
            if self._write_plugin:
                previous = existing_entity.model_copy(deep=True)
                plugin_warnings += await self._write_plugin.after_save(EntitySavedRequest(
                    operation="update", user_id=user_id, saved=entity, previous=previous,
                ))

        return EntityWriteResult(entity=entity, plugin_warnings=plugin_warnings)

    async def delete_entity(
        self,
        user_id: UUID,
        entity_id: int,
    ) -> EntityDeleteResult:
        """Delete entity (cascade removes memory associations and relationships)

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to delete

        Returns:
            Whether the entity was deleted and any plugin warnings
        """
        logger.info(
            "deleting entity",
            extra={
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        # Fetch entity before deletion for snapshot
        existing_entity = await self.entity_repo.get_entity_by_id(
            user_id=user_id,
            entity_id=entity_id,
        )

        if not existing_entity:
            logger.warning(
                "entity not found for deletion",
                extra={
                    "entity_id": entity_id,
                    "user_id": str(user_id),
                },
            )
            return EntityDeleteResult(deleted=False, plugin_warnings=[])

        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("delete"):
            plugin_warnings = await self._write_plugin.before_save(EntityWriteRequest(
                operation="delete", user_id=user_id,
                submitted=EntityDeleteSubmission(entity_id=entity_id),
                previous=existing_entity.model_copy(deep=True), proposed=None,
            ))
            existing_entity = await self.entity_repo.get_entity_by_id(
                user_id=user_id, entity_id=entity_id,
            )
            if not existing_entity:
                return EntityDeleteResult(
                    deleted=False, plugin_warnings=plugin_warnings,
                )

        success = await self.entity_repo.delete_entity(
            user_id=user_id,
            entity_id=entity_id,
        )

        if success:
            logger.info(
                "entity deleted",
                extra={
                    "entity_id": entity_id,
                    "user_id": str(user_id),
                },
            )

            # Emit deleted event with pre-deletion snapshot
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY,
                entity_id=entity_id,
                action=ActionType.DELETED,
                snapshot=existing_entity.model_dump(mode="json"),
            )
            if self._write_plugin:
                plugin_warnings += await self._write_plugin.after_save(EntityDeletedRequest(
                    user_id=user_id, deleted_entity_id=entity_id,
                    previous=existing_entity.model_copy(deep=True),
                ))
        else:
            logger.warning(
                "entity not found for deletion",
                extra={
                    "entity_id": entity_id,
                    "user_id": str(user_id),
                },
            )

        return EntityDeleteResult(deleted=success, plugin_warnings=plugin_warnings)

    # Entity-Memory linking operations

    async def link_entity_to_memory(
        self,
        user_id: UUID,
        entity_id: int,
        memory_id: int,
    ) -> bool:
        """Link entity to memory

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to link
            memory_id: Memory ID to link

        Returns:
            True if linked (or already linked)

        Raises:
            NotFoundError: If entity or memory not found or not owned by user
        """
        logger.info(
            "linking entity to memory",
            extra={
                "entity_id": entity_id,
                "memory_id": memory_id,
                "user_id": str(user_id),
            },
        )

        success = await self.entity_repo.link_entity_to_memory(
            user_id=user_id,
            entity_id=entity_id,
            memory_id=memory_id,
        )

        logger.info(
            "entity linked to memory",
            extra={
                "entity_id": entity_id,
                "memory_id": memory_id,
                "user_id": str(user_id),
            },
        )

        # Emit entity-memory link created event
        if success:
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY_MEMORY_LINK,
                entity_id=0,  # Links use metadata for source/target
                action=ActionType.CREATED,
                snapshot={"entity_id": entity_id, "memory_id": memory_id},
                metadata={"entity_id": entity_id, "memory_id": memory_id},
            )

        return success

    async def unlink_entity_from_memory(
        self,
        user_id: UUID,
        entity_id: int,
        memory_id: int,
    ) -> bool:
        """Unlink entity from memory

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to unlink
            memory_id: Memory ID to unlink

        Returns:
            True if unlinked, False if link didn't exist or entity/memory not found
        """
        logger.info(
            "unlinking entity from memory",
            extra={
                "entity_id": entity_id,
                "memory_id": memory_id,
                "user_id": str(user_id),
            },
        )

        success = await self.entity_repo.unlink_entity_from_memory(
            user_id=user_id,
            entity_id=entity_id,
            memory_id=memory_id,
        )

        if success:
            logger.info(
                "entity unlinked from memory",
                extra={
                    "entity_id": entity_id,
                    "memory_id": memory_id,
                    "user_id": str(user_id),
                },
            )

            # Emit entity-memory link deleted event
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY_MEMORY_LINK,
                entity_id=0,  # Links use metadata for source/target
                action=ActionType.DELETED,
                snapshot={"entity_id": entity_id, "memory_id": memory_id},
                metadata={"entity_id": entity_id, "memory_id": memory_id},
            )
        else:
            logger.warning(
                "entity-memory link not found",
                extra={
                    "entity_id": entity_id,
                    "memory_id": memory_id,
                    "user_id": str(user_id),
                },
            )

        return success

    # Entity-Project linking operations

    async def link_entity_to_project(
        self,
        user_id: UUID,
        entity_id: int,
        project_id: int,
    ) -> bool:
        """Link entity to project

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to link
            project_id: Project ID to link

        Returns:
            True if linked (or already linked)

        Raises:
            NotFoundError: If entity or project not found or not owned by user
        """
        logger.info(
            "linking entity to project",
            extra={
                "entity_id": entity_id,
                "project_id": project_id,
                "user_id": str(user_id),
            },
        )

        success = await self.entity_repo.link_entity_to_project(
            user_id=user_id,
            entity_id=entity_id,
            project_id=project_id,
        )

        logger.info(
            "entity linked to project",
            extra={
                "entity_id": entity_id,
                "project_id": project_id,
                "user_id": str(user_id),
            },
        )

        # Emit entity-project link created event
        if success:
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY_PROJECT_LINK,
                entity_id=0,  # Links use metadata for source/target
                action=ActionType.CREATED,
                snapshot={"entity_id": entity_id, "project_id": project_id},
                metadata={"entity_id": entity_id, "project_id": project_id},
            )

        return success

    async def unlink_entity_from_project(
        self,
        user_id: UUID,
        entity_id: int,
        project_id: int,
    ) -> bool:
        """Unlink entity from project

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to unlink
            project_id: Project ID to unlink

        Returns:
            True if unlinked, False if link didn't exist or entity/project not found
        """
        logger.info(
            "unlinking entity from project",
            extra={
                "entity_id": entity_id,
                "project_id": project_id,
                "user_id": str(user_id),
            },
        )

        success = await self.entity_repo.unlink_entity_from_project(
            user_id=user_id,
            entity_id=entity_id,
            project_id=project_id,
        )

        if success:
            logger.info(
                "entity unlinked from project",
                extra={
                    "entity_id": entity_id,
                    "project_id": project_id,
                    "user_id": str(user_id),
                },
            )

            # Emit entity-project link deleted event
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY_PROJECT_LINK,
                entity_id=0,  # Links use metadata for source/target
                action=ActionType.DELETED,
                snapshot={"entity_id": entity_id, "project_id": project_id},
                metadata={"entity_id": entity_id, "project_id": project_id},
            )
        else:
            logger.warning(
                "entity-project link not found",
                extra={
                    "entity_id": entity_id,
                    "project_id": project_id,
                    "user_id": str(user_id),
                },
            )

        return success

    # Entity Relationship operations

    async def create_entity_relationship(
        self,
        user_id: UUID,
        relationship_data: EntityRelationshipCreate,
    ) -> EntityRelationshipWriteResult:
        """Create relationship between two entities

        Args:
            user_id: User ID for ownership verification
            relationship_data: EntityRelationshipCreate with relationship details

        Returns:
            Created relationship and any plugin warnings

        Raises:
            NotFoundError: If source or target entity not found or not owned by user
        """
        logger.info(
            "creating entity relationship",
            extra={
                "source_entity_id": relationship_data.source_entity_id,
                "target_entity_id": relationship_data.target_entity_id,
                "relationship_type": relationship_data.relationship_type,
                "user_id": str(user_id),
            },
        )

        submitted = relationship_data.model_copy(deep=True)
        relationship_data = apply_provenance_defaults(relationship_data)
        plugin = self._relationship_plugin
        plugin_warnings = []
        endpoints = None
        if plugin and plugin.has_any("create"):
            # Ownership is checked before policy; the repository re-checks it at persistence.
            endpoints = await self._get_relationship_endpoints(
                user_id, relationship_data.source_entity_id, relationship_data.target_entity_id,
            )
            if plugin.has_before("create"):
                plugin_warnings = await plugin.before_save(EntityRelationshipWriteRequest(
                    operation="create", user_id=user_id, submitted=submitted, previous=None,
                    proposed=EntityRelationshipCreate.model_validate(
                        relationship_data.model_dump(),
                    ),
                    source=endpoints[0], target=endpoints[1],
                ))

        relationship = await self.entity_repo.create_entity_relationship(
            user_id=user_id,
            relationship_data=relationship_data,
        )

        logger.info(
            "entity relationship created",
            extra={
                "relationship_id": relationship.id,
                "user_id": str(user_id),
            },
        )

        # Emit entity relationship created event
        await self._emit_event(
            user_id=user_id,
            entity_type=ActivityEntityType.ENTITY_RELATIONSHIP,
            entity_id=relationship.id,
            action=ActionType.CREATED,
            snapshot=relationship.model_dump(mode="json"),
        )

        if endpoints and plugin.has_after("create"):
            plugin_warnings += await plugin.after_save(EntityRelationshipSavedRequest(
                operation="create", user_id=user_id, saved=relationship, previous=None,
                source=endpoints[0], target=endpoints[1],
            ))

        return EntityRelationshipWriteResult(
            relationship=relationship, plugin_warnings=plugin_warnings,
        )

    async def _get_relationship_endpoints(
        self, user_id: UUID, source_entity_id: int, target_entity_id: int,
    ) -> tuple[Entity, Entity]:
        """Detached owned endpoint snapshots for Entity Relationship Plugin contexts."""
        source = await self.entity_repo.get_entity_by_id(
            user_id=user_id, entity_id=source_entity_id,
        )
        if not source:
            raise NotFoundError(f"Source entity {source_entity_id} not found")
        target = await self.entity_repo.get_entity_by_id(
            user_id=user_id, entity_id=target_entity_id,
        )
        if not target:
            raise NotFoundError(f"Target entity {target_entity_id} not found")
        return source.model_copy(deep=True), target.model_copy(deep=True)

    async def get_entity_relationships(
        self,
        user_id: UUID,
        entity_id: int,
        direction: str | None = None,
        relationship_type: str | None = None,
    ) -> list[EntityRelationship]:
        """Get relationships for an entity

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to get relationships for
            direction: Optional filter: "outgoing", "incoming", or None (both)
            relationship_type: Optional filter by relationship type

        Returns:
            List of EntityRelationship sorted by creation date (newest first)

        Raises:
            NotFoundError: If entity not found or not owned by user
        """
        logger.info(
            "getting entity relationships",
            extra={
                "entity_id": entity_id,
                "direction": direction,
                "relationship_type": relationship_type,
                "user_id": str(user_id),
            },
        )

        relationships = await self.entity_repo.get_entity_relationships(
            user_id=user_id,
            entity_id=entity_id,
            direction=direction,
            relationship_type=relationship_type,
        )

        logger.info(
            "entity relationships retrieved",
            extra={
                "count": len(relationships),
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        # Note: Optional READ event for relationships could be added here
        # but skipping for now as graph operations are high-volume

        return relationships

    async def update_entity_relationship(
        self,
        user_id: UUID,
        relationship_id: int,
        relationship_data: EntityRelationshipUpdate,
    ) -> EntityRelationshipWriteResult:
        """Update entity relationship (PATCH semantics)

        Only provided fields are updated. None/omitted fields remain unchanged.

        Args:
            user_id: User ID for ownership verification
            relationship_id: Relationship ID to update
            relationship_data: EntityRelationshipUpdate with fields to change

        Returns:
            Updated relationship and any plugin warnings

        Raises:
            NotFoundError: If relationship not found or not owned by user
        """
        logger.info(
            "updating entity relationship",
            extra={
                "relationship_id": relationship_id,
                "user_id": str(user_id),
            },
        )

        submitted = relationship_data.model_copy(deep=True)
        relationship_data = apply_provenance_defaults_for_update(relationship_data)

        plugin = self._relationship_plugin
        plugin_warnings = []
        previous = None
        endpoints = None
        if plugin and plugin.has_any("update"):
            previous = await self.entity_repo.get_entity_relationship_by_id(
                user_id=user_id, relationship_id=relationship_id,
            )
            if not previous:
                raise NotFoundError(f"Entity relationship {relationship_id} not found")
            # No-op updates skip the plugin but still run the repository update.
            if get_changed_fields(input_model=relationship_data, existing_model=previous):
                endpoints = await self._get_relationship_endpoints(
                    user_id, previous.source_entity_id, previous.target_entity_id,
                )
            if endpoints and plugin.has_before("update"):
                proposed_data = previous.model_dump(
                    include=set(EntityRelationshipCreate.model_fields),
                )
                proposed_data.update(relationship_data.model_dump(exclude_unset=True))
                plugin_warnings = await plugin.before_save(EntityRelationshipWriteRequest(
                    operation="update", user_id=user_id, submitted=submitted,
                    previous=previous.model_copy(deep=True),
                    proposed=EntityRelationshipCreate.model_validate(proposed_data),
                    source=endpoints[0], target=endpoints[1],
                ))
                # Refresh after the handler wait so after-save sees the state actually replaced.
                previous = await self.entity_repo.get_entity_relationship_by_id(
                    user_id=user_id, relationship_id=relationship_id,
                )
                if not previous:
                    raise NotFoundError(f"Entity relationship {relationship_id} not found")
                if not get_changed_fields(input_model=relationship_data, existing_model=previous):
                    return EntityRelationshipWriteResult(
                        relationship=previous, plugin_warnings=plugin_warnings,
                    )

        relationship = await self.entity_repo.update_entity_relationship(
            user_id=user_id,
            relationship_id=relationship_id,
            relationship_data=relationship_data,
        )

        logger.info(
            "entity relationship updated",
            extra={
                "relationship_id": relationship_id,
                "user_id": str(user_id),
            },
        )

        # Emit entity relationship updated event
        # Note: Change detection would require fetching the relationship first
        # For now, emit the event without changes dict
        await self._emit_event(
            user_id=user_id,
            entity_type=ActivityEntityType.ENTITY_RELATIONSHIP,
            entity_id=relationship_id,
            action=ActionType.UPDATED,
            snapshot=relationship.model_dump(mode="json"),
        )

        if endpoints and plugin.has_after("update"):
            plugin_warnings += await plugin.after_save(EntityRelationshipSavedRequest(
                operation="update", user_id=user_id, saved=relationship,
                previous=previous.model_copy(deep=True),
                source=endpoints[0], target=endpoints[1],
            ))

        return EntityRelationshipWriteResult(
            relationship=relationship, plugin_warnings=plugin_warnings,
        )

    async def delete_entity_relationship(
        self,
        user_id: UUID,
        relationship_id: int,
    ) -> EntityRelationshipDeleteResult:
        """Delete entity relationship

        Args:
            user_id: User ID for ownership verification
            relationship_id: Relationship ID to delete

        Returns:
            Whether the relationship was deleted and any plugin warnings
        """
        logger.info(
            "deleting entity relationship",
            extra={
                "relationship_id": relationship_id,
                "user_id": str(user_id),
            },
        )

        plugin = self._relationship_plugin
        plugin_warnings = []
        previous = None
        endpoints = None
        if plugin and plugin.has_any("delete"):
            previous = await self.entity_repo.get_entity_relationship_by_id(
                user_id=user_id, relationship_id=relationship_id,
            )
            # Missing relationships skip both phases.
            if not previous:
                return EntityRelationshipDeleteResult(deleted=False, plugin_warnings=[])
            endpoints = await self._get_relationship_endpoints(
                user_id, previous.source_entity_id, previous.target_entity_id,
            )
            if plugin.has_before("delete"):
                plugin_warnings = await plugin.before_save(EntityRelationshipWriteRequest(
                    operation="delete", user_id=user_id,
                    submitted=EntityRelationshipDeleteSubmission(relationship_id=relationship_id),
                    previous=previous.model_copy(deep=True), proposed=None,
                    source=endpoints[0], target=endpoints[1],
                ))
                previous = await self.entity_repo.get_entity_relationship_by_id(
                    user_id=user_id, relationship_id=relationship_id,
                )
                if not previous:
                    return EntityRelationshipDeleteResult(
                        deleted=False, plugin_warnings=plugin_warnings,
                    )

        success = await self.entity_repo.delete_entity_relationship(
            user_id=user_id,
            relationship_id=relationship_id,
        )

        if success:
            logger.info(
                "entity relationship deleted",
                extra={
                    "relationship_id": relationship_id,
                    "user_id": str(user_id),
                },
            )

            # Emit entity relationship deleted event
            await self._emit_event(
                user_id=user_id,
                entity_type=ActivityEntityType.ENTITY_RELATIONSHIP,
                entity_id=relationship_id,
                action=ActionType.DELETED,
                snapshot={"id": relationship_id},  # Minimal snapshot
            )
            if endpoints and plugin.has_after("delete"):
                plugin_warnings += await plugin.after_save(EntityRelationshipDeletedRequest(
                    user_id=user_id, deleted_relationship_id=relationship_id,
                    previous=previous.model_copy(deep=True),
                    source=endpoints[0], target=endpoints[1],
                ))
        else:
            logger.warning(
                "entity relationship not found for deletion",
                extra={
                    "relationship_id": relationship_id,
                    "user_id": str(user_id),
                },
            )

        return EntityRelationshipDeleteResult(deleted=success, plugin_warnings=plugin_warnings)

    # Graph visualization operations

    async def get_all_entity_relationships(
        self,
        user_id: UUID,
    ) -> list[EntityRelationship]:
        """Get all entity relationships for graph visualization

        Args:
            user_id: User ID for ownership filtering

        Returns:
            List of all EntityRelationship owned by user
        """
        logger.info(
            "getting all entity relationships for graph",
            extra={"user_id": str(user_id)},
        )

        relationships = await self.entity_repo.get_all_entity_relationships(
            user_id=user_id,
        )

        logger.info(
            "entity relationships retrieved for graph",
            extra={
                "count": len(relationships),
                "user_id": str(user_id),
            },
        )

        return relationships

    async def get_all_entity_memory_links(
        self,
        user_id: UUID,
    ) -> list[tuple[int, int]]:
        """Get all entity-memory links for graph visualization

        Args:
            user_id: User ID for ownership filtering

        Returns:
            List of (entity_id, memory_id) tuples
        """
        logger.info(
            "getting all entity-memory links for graph",
            extra={"user_id": str(user_id)},
        )

        links = await self.entity_repo.get_all_entity_memory_links(
            user_id=user_id,
        )

        logger.info(
            "entity-memory links retrieved for graph",
            extra={
                "count": len(links),
                "user_id": str(user_id),
            },
        )

        return links

    async def get_all_entity_project_links(
        self,
        user_id: UUID,
    ) -> list[tuple[int, int]]:
        """Get all entity-project links for graph visualization

        Args:
            user_id: User ID for ownership filtering

        Returns:
            List of (entity_id, project_id) tuples
        """
        logger.info(
            "getting all entity-project links for graph",
            extra={"user_id": str(user_id)},
        )

        links = await self.entity_repo.get_all_entity_project_links(
            user_id=user_id,
        )

        logger.info(
            "entity-project links retrieved for graph",
            extra={
                "count": len(links),
                "user_id": str(user_id),
            },
        )

        return links

    async def get_all_entity_file_links(
        self,
        user_id: UUID,
    ) -> list[tuple[int, int]]:
        """Get all entity-file links for graph visualization

        Args:
            user_id: User ID for ownership filtering

        Returns:
            List of (entity_id, file_id) tuples
        """
        logger.info(
            "getting all entity-file links for graph",
            extra={"user_id": str(user_id)},
        )

        links = await self.entity_repo.get_all_entity_file_links(
            user_id=user_id,
        )

        logger.info(
            "entity-file links retrieved for graph",
            extra={
                "count": len(links),
                "user_id": str(user_id),
            },
        )

        return links

    async def get_entity_memories(
        self,
        user_id: UUID,
        entity_id: int,
    ) -> tuple[list[int], int, list[tuple[int, str]]]:
        """Get all memories linked to a specific entity

        Args:
            user_id: User ID for ownership verification
            entity_id: Entity ID to get memories for

        Returns:
            Tuple of (memory_ids_list, count, memories) where memories is a list of
            (memory_id, title) tuples in the same order as memory_ids_list

        Raises:
            NotFoundError: If entity not found or not owned by user
        """
        logger.info(
            "getting memories for entity",
            extra={
                "entity_id": entity_id,
                "user_id": str(user_id),
            },
        )

        memories = await self.entity_repo.get_entity_memories(
            user_id=user_id,
            entity_id=entity_id,
        )
        memory_ids = [memory_id for memory_id, _ in memories]

        logger.info(
            "entity memories retrieved",
            extra={
                "entity_id": entity_id,
                "count": len(memory_ids),
                "user_id": str(user_id),
            },
        )

        return memory_ids, len(memory_ids), memories

    async def get_memory_entities(
        self,
        user_id: UUID,
        memory_id: int,
    ) -> tuple[list[int], int, list[tuple[int, str, str]]]:
        """Get all entities directly linked to a specific memory

        Args:
            user_id: User ID for ownership verification
            memory_id: Memory ID to get entities for

        Returns:
            Tuple of (entity_ids_list, count, entities) where entities is a list of
            (entity_id, name, entity_type) tuples in the same order as entity_ids_list

        Raises:
            NotFoundError: If memory not found or not owned by user
        """
        logger.info(
            "getting entities for memory",
            extra={
                "memory_id": memory_id,
                "user_id": str(user_id),
            },
        )

        entities = await self.entity_repo.get_memory_entities(
            user_id=user_id,
            memory_id=memory_id,
        )
        entity_ids = [entity_id for entity_id, _, _ in entities]

        logger.info(
            "memory entities retrieved",
            extra={
                "memory_id": memory_id,
                "count": len(entity_ids),
                "user_id": str(user_id),
            },
        )

        return entity_ids, len(entity_ids), entities

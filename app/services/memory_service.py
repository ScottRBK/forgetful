"""Memory Service - Core business logic for memory operations

This service implements the primary functionality for the Forgetful Memory System:
    - Semantic search with token budget management
    - Memory creation with auto-linking
    - Memory updates
    - Manual linking between memories
    - Retrieval with project associations
    - Usage tracking on read paths (forgetful-hulkito fork)
"""
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from app.config.logging_config import logging
from app.config.settings import settings
from app.exceptions import (
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    PreconditionFailedError,
)
from app.models.activity_models import ActionType, ActivityEvent, ActorType, EntityType
from app.models.memory_models import (
    LinkedMemory,
    Memory,
    MemoryCreate,
    MemoryQueryRequest,
    MemoryQueryResult,
    MemorySummary,
    MemoryTitleEntry,
    MemoryUpdate,
    ObsoleteMatch,
)
from app.models.write_plugin_models import (
    MemoryCreateResult,
    MemoryLifecycleRequest,
    MemoryLifecycleResult,
    MemoryLifecycleState,
    MemoryLifecycleSubmission,
    MemoryLinkResult,
    MemorySavedRequest,
    MemoryUpdateResult,
    MemoryWriteRequest,
)
from app.protocols.memory_protocol import MemoryRepository
from app.services.memory_link_service import MemoryLinkService
from app.services.write_plugin_service import WritePluginService
from app.utils.provenance import (
    apply_provenance_defaults,
    apply_provenance_defaults_for_update,
)
from app.utils.pydantic_helper import filter_none_values, get_changed_fields
from app.utils.token_counter import TokenCounter

if TYPE_CHECKING:
    from app.events import EventBus

logger = logging.getLogger(__name__)


class MemoryService:
    """Service layer for memory operations

    Handles business logic for creating, updating, querying and linking memories.
    Uses repository protocol for data access.

    Optionally emits activity events via event bus for tracking.
    """

    def __init__(
        self, memory_repo: MemoryRepository, event_bus: "EventBus | None" = None,
        write_plugin: WritePluginService | None = None,
        link_plugin: MemoryLinkService | None = None,
    ):
        self.memory_repo = memory_repo
        self._event_bus = event_bus
        self._write_plugin = write_plugin
        self._link_plugin = link_plugin
        logger.info("Memory service initialised")

    def register_access_tracking_handlers(self, event_bus: "EventBus") -> None:
        """Subscribe memory access tracking handlers on the given event bus."""
        event_bus.subscribe("memory.read", self.handle_memory_access_event)
        event_bus.subscribe("memory.queried", self.handle_memory_access_event)

    async def query_memory(
            self,
            user_id: UUID,
            memory_query: MemoryQueryRequest,
    ) -> MemoryQueryResult:
        """Queries memories with token budget managmeent

        Performs two-tier retrieval:
        1. Primary memories from search (top-k)
        2. Linked memories (1-hop neighbors) for each primary result

        Applies token budget limits to ensure results fit within context window.
            
        Args:
            user_id: User ID for isolation
            memory_query: Memory Query Request 

        Returns:
            MemoryQueryResults with primary memories, linked memories, and metadata
        """
        logger.info("querying primary memories", extra={"query": memory_query.query})
        scored = await self.memory_repo.search_scored(
            user_id=user_id,
            query=memory_query.query,
            query_context=memory_query.query_context,
            k=memory_query.k,
            importance_threshold=memory_query.importance_threshold,
            project_ids=memory_query.project_ids,
            exclude_ids=None,
        )
        primary_memories = [m for m, _ in scored]
        score_by_id = {m.id: s for m, s in scored}
        logger.info("primary memory query completed", extra={"number of messages found": len(primary_memories)})

        linked_memories = []
        if memory_query.include_links and memory_query.max_links_per_primary > 0:
            logger.info("querying linked memories", extra={"number of primary memories": len(primary_memories)})

            linked_memory_projects = None
            if memory_query.strict_project_filter:
                linked_memory_projects = memory_query.project_ids

            linked_memories = await self._fetch_linked_memories(
                user_id=user_id,
                primary_memories=primary_memories,
                max_links_per_primary=memory_query.max_links_per_primary,
                project_ids=linked_memory_projects,
            )
            logger.info("linked memory query completed", extra={"number of linked memories": len(linked_memories)})

        logger.info("applying token budget")
        (
            final_primaries,
            final_linked,
            token_count,
            truncated,
        ) = await self._apply_token_budget(
            primary_memories=primary_memories,
            linked_memories=linked_memories,
            max_tokens=settings.MEMORY_TOKEN_BUDGET,
            max_memories=settings.MEMORY_MAX_MEMORIES,
        )
        logger.info("token budget applied")

        # Emit queried event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=0,  # Query spans multiple memories
                action=ActionType.QUERIED,
                snapshot={
                    "result_ids": [m.id for m in final_primaries],
                    "linked_ids": [lm.memory.id for lm in final_linked],
                    "total_count": len(final_primaries) + len(final_linked),
                    "token_count": token_count,
                    "truncated": truncated,
                },
                metadata={
                    "query": memory_query.query,
                    "query_context": memory_query.query_context,
                    "k": memory_query.k,
                    "project_ids": memory_query.project_ids,
                    "importance_threshold": memory_query.importance_threshold,
                    "include_links": memory_query.include_links,
                },
            )

        logger.info(
            "returning memories",
            extra={
                "number of primary": len(final_primaries),
                "number of linked": len(final_linked),
                "token_count": token_count,
                "truncated": truncated,
            },
        )

        return MemoryQueryResult(
            query=memory_query.query,
            primary_memories=final_primaries,
            linked_memories=final_linked,
            scores=[score_by_id[m.id] for m in final_primaries if m.id in score_by_id],
            total_count=len(final_primaries) + len(final_linked),
            token_count=token_count,
            truncated=truncated,
        )

    async def create_memory(
            self,
            user_id: UUID,
            memory_data: MemoryCreate,
    ) -> MemoryCreateResult:
        """Create a new memory in the system

        Args:
            user_id: User ID
            memory_data: Memory Create object with data to be created
        """
        submitted = memory_data.model_copy(deep=True)
        memory_data = apply_provenance_defaults(memory_data)
        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("create"):
            plugin_warnings = await self._write_plugin.before_save(MemoryWriteRequest(
                operation="create", user_id=user_id, submitted=submitted, previous=None,
                proposed=MemoryCreate.model_validate(
                    memory_data.model_dump(include=set(MemoryCreate.model_fields)),
                ),
            ))
        memory = await self.memory_repo.create_memory(
            user_id=user_id,
            memory=memory_data,
        )

        similar_memories = []
        similar_scored = None
        linked_ids = []
        link_outcomes = None
        created_emitted = False

        async def emit_created(result: MemoryLinkResult) -> None:
            nonlocal created_emitted
            memory.linked_memory_ids = result.created_ids
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory.id,
                action=ActionType.CREATED,
                snapshot=memory.model_dump(mode="json"),
            )
            created_emitted = True

        if settings.MEMORY_NUM_AUTO_LINK > 0:
            similar_scored = await self.memory_repo.find_similar_memories_scored(
                memory_id=memory.id,
                user_id=user_id,
                max_links=settings.MEMORY_NUM_AUTO_LINK,
            )

            if self.has_link_plugin("link"):
                link_result = await self._link_plugin.link(
                    user_id=user_id, source_id=memory.id,
                    target_ids=[m.id for m, _ in similar_scored], origin="automatic",
                    on_persisted=emit_created,
                )
                linked_ids = link_result.created_ids
                link_outcomes = link_result.outcomes
                plugin_warnings.extend(link_result.plugin_warnings)
            if similar_scored:
                target_ids = [m.id for m, _ in similar_scored]
                if not self.has_link_plugin("link"):
                    linked_ids = await self.memory_repo.create_links_batch(
                        user_id=user_id,
                        source_id=memory.id,
                        target_ids=target_ids,
                    )
                memory.linked_memory_ids = linked_ids

                # Convert to MemorySummary for response
                similar_memories = [
                    MemorySummary(
                        id=m.id,
                        title=m.title,
                        keywords=m.keywords,
                        tags=m.tags,
                        importance=m.importance,
                        created_at=m.created_at,
                        updated_at=m.updated_at,
                        similarity=round(sim, 4),
                    )
                    for m, sim in similar_scored
                ]

                logger.info("Automatically linked memories", extra={
                    "user_id": user_id,
                    "memory_id": memory.id,
                    "number linked": len(target_ids),
                })

        # The registered link path emits before its advisory after-handler.
        if not created_emitted:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory.id,
                action=ActionType.CREATED,
                snapshot=memory.model_dump(mode="json"),
            )

        if self._write_plugin:
            plugin_warnings += await self._write_plugin.after_save(MemorySavedRequest(
                operation="create", user_id=user_id, previous=None, saved=memory,
                similar_memories=similar_memories if similar_scored is not None else None,
            ))

        return MemoryCreateResult(
            memory=memory, similar_memories=similar_memories, plugin_warnings=plugin_warnings,
            link_outcomes=link_outcomes,
        )

    @staticmethod
    def _validate_expected_version(
            expected_version: int | None,
            existing_memory: Memory,
    ) -> None:
        """Reject a stale update against the record's current version.

        Ownership must already have been established by the caller (the
        user-scoped fetch), because the messages below name the current
        revision. A token below the current version was issued for an
        earlier revision and the record has moved on: ``ConflictError``
        (HTTP 409, the existing version-mismatch mapping). A token above
        the current version was never issued for this revision:
        ``PreconditionFailedError`` (HTTP 412). No token means no check,
        preserving pre-token callers; the repository compare-and-swap on
        the freshly read version still closes the in-request race.
        """
        if expected_version is None or expected_version == existing_memory.version:
            return
        if expected_version < existing_memory.version:
            raise ConflictError(
                f"Memory {existing_memory.id} version conflict: expected "
                f"{expected_version}, current version is {existing_memory.version}. "
                f"The memory was modified since it was read; re-read and retry.",
            )
        raise PreconditionFailedError(
            f"Memory {existing_memory.id} precondition failed: supplied version "
            f"{expected_version} does not match current version "
            f"{existing_memory.version}.",
        )

    async def update_memory(
            self,
            user_id: UUID,
            memory_id: int,
            updated_memory: MemoryUpdate,
    ) -> MemoryUpdateResult:
        """Update an existing memory

        Args:
            user_id: user_id 
            memory_id: memory_id of the memory being updated
            updated_memory: Memory Update object containing the data to be updated
        """
        submitted = updated_memory.model_copy(deep=True)
        updated_memory = MemoryUpdate.model_validate(
            filter_none_values(**updated_memory.model_dump(exclude_unset=True)),
        )
        updated_memory = apply_provenance_defaults_for_update(updated_memory)

        existing_memory = await self.memory_repo.get_memory_by_id(
            memory_id=memory_id,
            user_id=user_id,
        )

        if existing_memory is None:
            return MemoryUpdateResult(memory=None)

        # Ownership was established by the user-scoped fetch above: a caller
        # who does not own the record never reaches the version check, so a
        # mismatched token cannot leak revision state to them (real
        # repositories raise NotFoundError there instead of returning None).
        expected_version = updated_memory.version
        self._validate_expected_version(expected_version, existing_memory)

        changed_fields = get_changed_fields(
            input_model=updated_memory,
            existing_model=existing_memory,
        )
        # The token is a precondition, not a content change.
        changed_fields.pop("version", None)

        if not changed_fields:
            logger.info("no changes detected, returning existing memory",
                        extra={
                            "memory_id": memory_id,
                            "user_id": user_id,
                        })
            return MemoryUpdateResult(memory=existing_memory)

        plugin_warnings = []
        if self._write_plugin and self._write_plugin.has_before("update"):
            proposed_data = existing_memory.model_dump(include=set(MemoryCreate.model_fields))
            updates = updated_memory.model_dump(exclude_unset=True)
            # Explicit nulls were removed before provenance and change detection.
            # skill_ids retains its existing repository limitation (issue #96).
            relationships = {"project_ids", "code_artifact_ids", "document_ids", "file_ids"}
            proposed_data.update({
                key: value for key, value in updates.items()
                if key != "version" and (key not in relationships or value is not None)
            })
            proposed = MemoryCreate.model_validate(proposed_data)
            plugin_warnings = await self._write_plugin.before_save(MemoryWriteRequest(
                operation="update", user_id=user_id, submitted=submitted,
                previous=existing_memory.model_copy(deep=True), proposed=proposed,
            ))
            # Refresh after the plugin wait so the patch, embedding input, and event diff
            # use current state. The plugin's original snapshots remain its decision inputs;
            # this is not an atomic check against subsequent concurrent writes.
            existing_memory = await self.memory_repo.get_memory_by_id(
                memory_id=memory_id, user_id=user_id,
            )
            if existing_memory is None:
                return MemoryUpdateResult(memory=None, plugin_warnings=plugin_warnings)
            # The plugin await opened a window for a concurrent write (and
            # for ownership to stop applying); re-check both against the
            # refreshed, user-scoped record before proceeding.
            self._validate_expected_version(expected_version, existing_memory)
            changed_fields = get_changed_fields(
                input_model=updated_memory, existing_model=existing_memory,
            )
            changed_fields.pop("version", None)
            if not changed_fields:
                return MemoryUpdateResult(
                    memory=existing_memory, plugin_warnings=plugin_warnings,
                )

        search_fields = {"title", "content", "context", "keywords", "tags"}
        search_fields_changed = bool(search_fields & changed_fields.keys())

        previous = existing_memory.model_copy(deep=True)
        modified_memory = await self.memory_repo.update_memory(
            memory_id=memory_id,
            user_id=user_id,
            updated_memory=updated_memory,
            existing_memory=existing_memory,
            search_fields_changed=search_fields_changed,
        )

        # Emit updated event with changes
        if modified_memory:
            changes_dict = {
                field: {"old": old, "new": new}
                for field, (old, new) in changed_fields.items()
            }
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory_id,
                action=ActionType.UPDATED,
                snapshot=modified_memory.model_dump(mode="json"),
                changes=changes_dict,
            )
            if self._write_plugin:
                plugin_warnings += await self._write_plugin.after_save(MemorySavedRequest(
                    operation="update", user_id=user_id, previous=previous, saved=modified_memory,
                ))

        return MemoryUpdateResult(memory=modified_memory, plugin_warnings=plugin_warnings)

    async def mark_memory_obsolete(
            self,
            user_id: UUID,
            memory_id: int,
            reason: str,
            superseded_by: int | None = None,
    ) -> MemoryLifecycleResult:
        """Mark a memory as obsolete (soft delete)
        
        Args:
            user_id: User ID
            memory_id: Memory ID to mark obsolete
            reason: Why this memory is obsolete
            superseded_by: Optional ID of memories that have superseded this one

        Returns:
            Success flag with any transient plugin warnings.
        """
        logger.info("Marking memory as obsolete", extra={
            "memory_id": memory_id,
            "user_id": user_id,
        })

        # Get memory before marking obsolete for snapshot
        memory = await self.memory_repo.get_memory_by_id(
            memory_id=memory_id,
            user_id=user_id,
        )

        plugin_warnings = []
        if memory and self._write_plugin and self._write_plugin.has_before("obsolete"):
            # Validate replacement ownership before calling policy; the repository rechecks it.
            if superseded_by:
                try:
                    replacement = await self.memory_repo.get_memory_by_id(user_id, superseded_by)
                except NotFoundError:
                    replacement = None
                if replacement is None:
                    raise NotFoundError(f"Superseding memory {superseded_by} not found")
            plugin_warnings = await self._write_plugin.before_save(MemoryLifecycleRequest(
                operation="obsolete", user_id=user_id,
                submitted=MemoryLifecycleSubmission(
                    memory_id=memory_id, reason=reason, superseded_by=superseded_by,
                ),
                previous=memory.model_copy(deep=True),
                proposed=MemoryLifecycleState(
                    is_obsolete=True, obsolete_reason=reason, superseded_by=superseded_by,
                ),
            ))
            memory = await self.memory_repo.get_memory_by_id(user_id, memory_id)

        previous = memory.model_copy(deep=True) if memory else None
        success = await self.memory_repo.mark_obsolete(
            memory_id=memory_id,
            user_id=user_id,
            reason=reason,
            superseded_by=superseded_by,
        )

        # Emit deleted event with snapshot
        if success and memory:
            snapshot = memory.model_dump(mode="json")
            snapshot["obsolete_reason"] = reason
            snapshot["superseded_by"] = superseded_by
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory_id,
                action=ActionType.DELETED,
                snapshot=snapshot,
            )

        if success and self._write_plugin and self._write_plugin.has_after("obsolete"):
            # Read actual persisted state; never synthesize a successful lifecycle snapshot.
            try:
                saved = await self.memory_repo.get_memory_by_id(user_id, memory_id)
                if saved is None:
                    raise NotFoundError(f"Memory {memory_id} not found after save")
                plugin_warnings += await self._write_plugin.after_save(MemorySavedRequest(
                    operation="obsolete", user_id=user_id, previous=previous, saved=saved,
                ))
            except Exception as exc:
                plugin_warnings.append(self._write_plugin.after_save_unavailable("obsolete", exc))
        return MemoryLifecycleResult(success=success, plugin_warnings=plugin_warnings)

    async def unobsolete_memory(self, user_id: UUID, memory_id: int) -> MemoryLifecycleResult:
        """Restore a soft-deleted memory to active search results."""
        logger.info(
            "Restoring obsolete memory",
            extra={"memory_id": memory_id, "user_id": user_id},
        )
        plugin_warnings = []
        previous = None
        if self._write_plugin and (
            self._write_plugin.has_before("restore") or self._write_plugin.has_after("restore")
        ):
            memory = await self.memory_repo.get_memory_by_id(user_id, memory_id)
            if memory is None:
                raise NotFoundError(f"Memory {memory_id} not found")
            if not memory.is_obsolete:
                raise InvalidStateTransitionError(f"Memory {memory_id} is not obsolete")
            plugin_warnings = await self._write_plugin.before_save(MemoryLifecycleRequest(
                operation="restore", user_id=user_id,
                submitted=MemoryLifecycleSubmission(memory_id=memory_id),
                previous=memory.model_copy(deep=True),
                proposed=MemoryLifecycleState(
                    is_obsolete=False, obsolete_reason=None, superseded_by=None,
                ),
            ))
            # The conditional restore still arbitrates concurrent restores at persistence time.
            previous = await self.memory_repo.get_memory_by_id(user_id, memory_id)
            previous = previous.model_copy(deep=True) if previous else None
        success = await self.memory_repo.restore_obsolete(
            user_id=user_id,
            memory_id=memory_id,
        )
        if not success:
            memory = await self.memory_repo.get_memory_by_id(
                memory_id=memory_id,
                user_id=user_id,
            )
            if memory is None:
                raise NotFoundError(f"Memory {memory_id} not found")
            raise InvalidStateTransitionError(f"Memory {memory_id} is not obsolete")
        restored = await self.memory_repo.get_memory_by_id(
            memory_id=memory_id,
            user_id=user_id,
        )
        if restored:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory_id,
                action=ActionType.UPDATED,
                snapshot=restored.model_dump(mode="json"),
            )
            if self._write_plugin:
                plugin_warnings += await self._write_plugin.after_save(MemorySavedRequest(
                    operation="restore", user_id=user_id, previous=previous, saved=restored,
                ))
        elif self._write_plugin and self._write_plugin.has_after("restore"):
            plugin_warnings.append(self._write_plugin.after_save_unavailable(
                "restore", NotFoundError(f"Memory {memory_id} not found after save"),
            ))
        return MemoryLifecycleResult(success=True, plugin_warnings=plugin_warnings)

    async def get_memory(
            self,
            user_id: UUID,
            memory_id: int,
    ) -> Memory | None:
        """Retrieve a single memory by id.

        Args:
            user_id: User Id
            memory_id: Memory id to retrieve

        Returns:
            Memory object or None if not found
        """
        memory = await self.memory_repo.get_memory_by_id(
            memory_id=memory_id,
            user_id=user_id,
        )

        # Emit read event (opt-in via ACTIVITY_TRACK_READS)
        if settings.ACTIVITY_TRACK_READS and self._event_bus and memory:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.MEMORY,
                entity_id=memory_id,
                action=ActionType.READ,
                snapshot=memory.model_dump(mode="json"),
            )

        return memory

    async def find_obsolete_matches(
            self,
            user_id: UUID,
            memory_id: int,
    ) -> list[ObsoleteMatch]:
        if not settings.OBSOLETE_WARNING_ENABLED:
            return []

        try:
            matches = await self.memory_repo.find_obsolete_matches(
                user_id=user_id,
                memory_id=memory_id,
                limit=3,
                min_similarity=settings.OBSOLETE_WARNING_THRESHOLD,
            )
        except Exception as exc:  # noqa: BLE001 - create must not fail on warning lookup
            logger.warning(
                "find_obsolete_matches failed for memory %s: %s",
                memory_id,
                exc,
            )
            return []

        return [
            ObsoleteMatch(
                id=m.id,
                title=m.title,
                similarity=round(sim, 4),
                obsolete_reason=m.obsolete_reason,
                superseded_by=m.superseded_by,
                obsoleted_at=m.obsoleted_at,
                project_ids=m.project_ids,
            )
            for m, sim in matches
        ]

    async def list_memories(
            self,
            user_id: UUID,
            limit: int = 10,
            offset: int = 0,
            project_ids: list[int] | None = None,
            include_obsolete: bool = False,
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
        """Retrieve memories with pagination, sorting, and filtering.

        Args:
            user_id: User ID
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
        return await self.memory_repo.list_memories(
            user_id=user_id,
            limit=limit,
            offset=offset,
            project_ids=project_ids,
            include_obsolete=include_obsolete,
            sort_by=sort_by,
            sort_order=sort_order,
            tags=tags,
            importance_min=importance_min,
            created_since=created_since,
            q=q,
            importance_max=importance_max,
            updated_from=updated_from,
            updated_to=updated_to,
        )

    async def get_memory_links_incident_to(
            self,
            user_id: UUID,
            memory_ids: list[int],
            project_ids: list[int] | None = None,
    ) -> list[tuple[int, int]]:
        """Links touching any of ``memory_ids``, for graph overview edges.

        See ``MemoryRepository.get_memory_links_incident_to``. Scoped to the same
        filtered memory set the caller pages over, so a link whose endpoints land
        on different pages is still reported, and it is reported on every page
        that holds one of its endpoints.
        """
        return await self.memory_repo.get_memory_links_incident_to(
            user_id=user_id,
            memory_ids=memory_ids,
            project_ids=project_ids,
        )

    async def list_titles_by_ids(
            self,
            user_id: UUID,
            memory_ids: list[int],
    ) -> list[MemoryTitleEntry]:
        """Resolve memory ids to titles, omitting ids the caller cannot read."""
        return await self.memory_repo.list_titles_by_ids(
            user_id=user_id,
            memory_ids=memory_ids,
        )

    async def link_memories(
            self,
            user_id: UUID,
            memory_id: int,
            related_ids: list[int],
    ) -> list[int] | MemoryLinkResult:
        """Creates a bidirectional links between memories

        Duplicate links and self-links are automatically removed

        Args:
            user_id: User ID for isolation
            memory_id: Source memory id
            related_ids: List of target memory IDs to link

        Returns:
            List of target memory IDs that were successfully linked
        """
        if self.has_link_plugin("link"):
            async def emit_created(result: MemoryLinkResult) -> None:
                for target_id in result.created_ids:
                    await self._emit_event(
                        user_id=user_id, entity_type=EntityType.LINK, entity_id=0,
                        action=ActionType.CREATED,
                        snapshot={"source_id": memory_id, "target_id": target_id},
                        metadata={"source_id": memory_id, "target_id": target_id},
                    )

            return await self._link_plugin.link(
                user_id, memory_id, related_ids, on_persisted=emit_created,
            )

        source_memory = await self.memory_repo.get_memory_by_id(
            memory_id=memory_id,
            user_id=user_id,
        )

        links_created = await self.memory_repo.create_links_batch(
            user_id=user_id,
            source_id=source_memory.id,
            target_ids=related_ids,
        )

        # Emit link.created events for each link
        for target_id in links_created:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.LINK,
                entity_id=0,  # Links use metadata for source/target
                action=ActionType.CREATED,
                snapshot={"source_id": memory_id, "target_id": target_id},
                metadata={"source_id": memory_id, "target_id": target_id},
            )

        return links_created

    async def unlink_memories(
            self,
            user_id: UUID,
            memory_id: int,
            target_id: int,
    ) -> bool | MemoryLinkResult:
        """Remove link between two memories.

        Args:
            user_id: User ID for isolation
            memory_id: Source memory ID
            target_id: Target memory ID to unlink

        Returns:
            True if link was removed, False if link didn't exist

        Raises:
            NotFoundError: If source memory doesn't exist
        """
        if self.has_link_plugin("unlink"):
            return await self.unlink_memories_batch(user_id, memory_id, [target_id])
        # Verify source memory exists (raises NotFoundError if not)
        await self.get_memory(user_id=user_id, memory_id=memory_id)

        success = await self.memory_repo.unlink_memories(
            user_id=user_id,
            source_id=memory_id,
            target_id=target_id,
        )

        # Emit link.deleted event
        if success:
            await self._emit_event(
                user_id=user_id,
                entity_type=EntityType.LINK,
                entity_id=0,
                action=ActionType.DELETED,
                snapshot={"source_id": memory_id, "target_id": target_id},
                metadata={"source_id": memory_id, "target_id": target_id},
            )

        return success

    def has_link_plugin(self, operation: str) -> bool:
        return self._link_plugin is not None and self._link_plugin.active(operation)

    async def unlink_memories_batch(
        self, user_id: UUID, memory_id: int, target_ids: list[int],
    ) -> MemoryLinkResult:
        """Preflight every MCP unlink target before the first deletion."""
        if not self.has_link_plugin("unlink"):
            raise ValueError("No unlink plugin registered")
        async def emit_deleted(result: MemoryLinkResult) -> None:
            for outcome in result.outcomes:
                if outcome.status == "removed":
                    await self._emit_event(
                        user_id=user_id, entity_type=EntityType.LINK, entity_id=0,
                        action=ActionType.DELETED,
                        snapshot={"source_id": memory_id, "target_id": outcome.target_id},
                        metadata={"source_id": memory_id, "target_id": outcome.target_id},
                    )

        return await self._link_plugin.unlink(
            user_id, memory_id, target_ids, on_persisted=emit_deleted,
        )

    async def _fetch_linked_memories(
            self,
            user_id,
            primary_memories: list[Memory],
            max_links_per_primary: int,
            project_ids: list[int] | None,
    ) -> list[LinkedMemory]:
        """Fetch linked memories for each primary result

        Args:
            user_id: User ID for whom to link the memories for
            primary memories: list of the primary Memories objects to link from
            max_links_per_primary: Maximum links per primary memory
        
        Returns:
            List of LinkedMemory objects
        """
        linked_memories = []
        seen_ids = {m.id for m in primary_memories}

        for primary in primary_memories:
            try:
                links = await self.memory_repo.get_linked_memories(
                    memory_id=primary.id,
                    user_id=user_id,
                    project_ids=project_ids,
                    max_links=max_links_per_primary,
                )

                for linked_memory in links:
                    if linked_memory.id in seen_ids:
                        continue

                    linked_memories.append(
                        LinkedMemory(
                            memory=linked_memory,
                            link_source_id=primary.id,
                        ),
                    )

                    seen_ids.add(linked_memory.id)
            except Exception:
                logger.warning(
                    "failed to fetch memories",
                    exc_info=True,
                    extra={
                        "primary_id": primary.id,
                    },
                )

        return linked_memories


    async def _apply_token_budget(
            self,
            primary_memories: list[Memory],
            linked_memories: list[LinkedMemory],
            max_tokens: int,
            max_memories: int,
    ) -> tuple[list[Memory], list[LinkedMemory], int, bool]:
        """Apply token budget and count limits to memory results

        Strategy: 
        1. Prioritise primary memories (sorted by importance)
        2. Add linked memories if space remains
        3. Enforce hard limit of max_total_count memories

        Args:
            primary_memories: List of Memory objects of the primary memories
            linked_memories: List of LinkedMemory objects of the linked memories
            max_tokens: maximum total tokens allowed
            max_memories: the maximum number of Memory objects to return

        Returns:
            Tuple of (list primary memories, list linked memories, token count and was truncated)
        """
        truncated_primary, primary_tokens, primary_truncated = await self.truncate_memories_by_budget(
            memories=primary_memories,
            max_tokens=max_tokens,
            max_count=max_memories,
        )

        remaining_tokens = max_tokens - primary_tokens
        remaining_count = max_memories - len(truncated_primary)

        if primary_truncated:
            return truncated_primary, [], primary_tokens, True

        truncated_linked = []
        linked_tokens = 0
        linked_truncated = False

        if linked_memories:
            linked_memory_objects = [lm.memory for lm in linked_memories]
            truncated_memory_objects, linked_tokens, linked_truncated = await self.truncate_memories_by_budget(
                memories=linked_memory_objects,
                max_tokens=remaining_tokens,
                max_count=remaining_count,
            )

            truncated_ids = {m.id for m in truncated_memory_objects}
            truncated_linked = [lm for lm in linked_memories if lm.memory.id in truncated_ids]

        total_tokens = primary_tokens + linked_tokens

        return truncated_primary, truncated_linked, total_tokens, linked_truncated

    def _count_memory_tokens(self, memory: Memory) -> int:
        """Count total tokens for a memory

        Args:
            Memory object to count tokens for

        Returns:
            token count
        """
        text_parts = [
            memory.title,
            memory.content,
            memory.context,
            " ".join(memory.keywords),
            " ".join(memory.tags),
        ]

        total_text = " ".join(text_parts)

        token_counter = TokenCounter()

        return token_counter.count_tokens(total_text)

    async def truncate_memories_by_budget(
            self,
            memories: list[Memory],
            max_tokens: int,
            max_count: int,
    ) -> tuple[list[Memory], int, bool]:
        """Truncate memory list to fit within token budget

        Prioritises by importance score (higher = kept first)

        Args:
            memories: List of Memory Objects
            max_tokens: Maximum allowed tokens

        Returns:
            Tuple of (truncated memories, actual_token_count, was_truncated)
        """
        if not memories:
            return [], 0, False

        sorted_memories = sorted(
            memories,
            key=lambda m: m.importance,
            reverse=True,
        )

        sorted_memories = sorted_memories[:max_count]

        selected = []
        running_total = 0

        for memory in sorted_memories:
            memory_tokens = self._count_memory_tokens(memory=memory)

            if running_total + memory_tokens > max_tokens:
                logger.info(
                    "Truncated returned memories",
                    extra={
                        "returned memories": len(selected),
                        "skipped memories": len(memories) - len(selected),
                        "total returned tokens": running_total,
                    },
                )

                return selected, running_total, True

            selected.append(memory)
            running_total += memory_tokens

        return selected, running_total, False

    async def handle_memory_access_event(self, event: ActivityEvent) -> None:
        """Record memory access from memory.read / memory.queried events."""
        if not event.user_id:
            return
        try:
            user_id = UUID(event.user_id)
        except (ValueError, TypeError):
            logger.warning(
                "handle_memory_access_event: invalid user_id",
                extra={"user_id": event.user_id},
            )
            return

        memory_ids: list[int] = []
        if event.action == ActionType.READ:
            memory_ids = [event.entity_id]
        elif event.action == ActionType.QUERIED:
            snapshot = event.snapshot or {}
            memory_ids = list(snapshot.get("result_ids") or [])
            memory_ids.extend(snapshot.get("linked_ids") or [])
        else:
            return

        if not memory_ids:
            return
        try:
            await self.memory_repo.record_memory_access(user_id=user_id, memory_ids=memory_ids)
        except Exception as exc:  # noqa: BLE001 - intentional broad guard
            logger.warning(
                "record_memory_access failed in handle_memory_access_event",
                extra={"user_id": str(user_id), "count": len(memory_ids), "error": str(exc)},
            )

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
            entity_type: Type of entity (memory, link, etc.)
            entity_id: ID of the entity
            action: Action that occurred (created, updated, deleted)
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

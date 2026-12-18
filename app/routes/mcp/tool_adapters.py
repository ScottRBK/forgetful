"""Tool Adapters - Bridge between services and tool registry

This module provides adapter classes that wrap service methods as registry-compatible
callables, ensuring user context is properly extracted and preserved.
"""

import math
from datetime import UTC, datetime
from typing import Any

from fastmcp import Context
from fastmcp.exceptions import ToolError

from app.config.logging_config import logging
from app.config.settings import settings
from app.exceptions import (
    BundleReadDeniedError,
    ConflictError,
    PlanPluginRejectedError,
    PlanPluginStateChangedError,
    PlanPluginUnavailableError,
    PreconditionFailedError,
    WritePluginRejectedError,
    WritePluginUnavailableError,
)
from app.middleware.auth import get_user_from_auth
from app.models.code_artifact_models import (
    CodeArtifact,
    CodeArtifactCreate,
    CodeArtifactUpdate,
)
from app.models.document_models import Document, DocumentCreate, DocumentUpdate
from app.models.entity_models import (
    Entity,
    EntityCreate,
    EntityRelationship,
    EntityRelationshipCreate,
    EntityRelationshipUpdate,
    EntityType,
    EntityUpdate,
)
from app.models.memory_models import (
    Memory,
    MemoryCreate,
    MemoryQueryCompactResult,
    MemoryQueryRequest,
    MemoryQueryResult,
    MemoryUpdate,
    QueryMemoryResponseFormat,
)
from app.models.project_models import (
    Project,
    ProjectCreate,
    ProjectStatus,
    ProjectType,
    ProjectUpdate,
)
from app.models.user_models import UserResponse, UserUpdate
from app.models.write_plugin_models import MemoryLinkResult
from app.routes.mcp.pagination import clamp_list_pagination
from app.routes.mcp.query_memory_format import (
    project_query_memory_result,
    require_query_memory_response_format,
)
from app.routes.plan_plugin_responses import (
    CriterionWriteResponse,
    PlanningDeleteResponse,
    PlanWriteResponse,
    TaskDependencyWriteResponse,
    TaskTransitionResponse,
    TaskWriteResponse,
)
from app.routes.write_plugin_responses import (
    CodeArtifactDeleteResponse,
    CodeArtifactWriteResponse,
    DocumentDeleteResponse,
    DocumentWriteResponse,
    EntityDeleteResponse,
    EntityRelationshipWriteResponse,
    EntityWriteResponse,
    FileDeleteResponse,
    FileWriteResponse,
    MemoryCreateWriteResponse,
    MemoryLifecycleResponse,
    MemoryUpdateResponse,
    SkillDeleteResponse,
    SkillWriteResponse,
)
from app.services.code_artifact_service import CodeArtifactService
from app.services.document_service import DocumentService
from app.services.entity_service import EntityService
from app.services.memory_service import MemoryService
from app.services.project_service import ProjectService
from app.services.re_embedding_service import ReEmbeddingService
from app.services.user_service import UserService
from app.utils.bundle_validation import safe_bundle_validation
from app.utils.pydantic_helper import filter_none_values

logger = logging.getLogger(__name__)


def _coerce_int_id(val: Any, param_name: str = "id") -> int:
    """Validate and convert an ID to integer without lossy truncation.

    Rejects booleans, non-integer floats (e.g. 1.9, NaN, Inf), invalid strings,
    and non-numeric types.
    """
    if val is None:
        raise ValueError(f"{param_name} cannot be None")
    if isinstance(val, bool):
        raise ValueError(f"{param_name} must be an integer, got bool ({val})")
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            raise ValueError(f"{param_name} must be an integer, got fractional float {val}")
        return int(val)
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            raise ValueError(f"{param_name} cannot be empty string")
        try:
            return int(cleaned)
        except (ValueError, TypeError):
            raise ValueError(f"{param_name} must be a valid integer, got {val!r}")
    raise ValueError(f"{param_name} must be an integer, got {type(val).__name__}")


def _coerce_int_ids(vals: Any, param_name: str = "ids") -> list[int]:
    """Validate and convert a collection or scalar of IDs into a list of ints."""
    if vals is None:
        return []
    if isinstance(vals, (list, tuple, set)):
        return [_coerce_int_id(x, param_name) for x in vals]
    return [_coerce_int_id(vals, param_name)]


# ============================================================================
# User Tool Adapters
# ============================================================================


class UserToolAdapters:
    """Wraps user service methods as registry-compatible callables"""

    def __init__(self, user_service: UserService):
        self.user_service = user_service

    async def get_current_user(self, ctx: Context) -> UserResponse:
        """Adapter for get_current_user tool"""
        user = await get_user_from_auth(ctx)
        logger.info(
            "Successfully retrieved current user",
            extra={
                "user": user.name,
                "user_id": user.id,
                "external_id": user.external_id,
            },
        )
        return UserResponse(**user.model_dump())

    async def update_user_notes(self, user_notes: str, ctx: Context) -> UserResponse:
        """Adapter for update_user_notes tool"""
        user = await get_user_from_auth(ctx)

        user_update = UserUpdate(external_id=user.external_id, notes=user_notes)

        updated_user = await self.user_service.update_user(user_update=user_update)
        return UserResponse(**updated_user.model_dump())


def create_user_adapters(user_service: UserService) -> dict[str, Any]:
    """Create all user tool adapters and return as dict"""
    adapters = UserToolAdapters(user_service)
    return {
        "get_current_user": adapters.get_current_user,
        "update_user_notes": adapters.update_user_notes,
    }


# ============================================================================
# Memory Tool Adapters
# ============================================================================


class MemoryToolAdapters:
    """Wraps memory service methods as registry-compatible callables"""

    def __init__(
        self, memory_service: MemoryService, user_service: UserService,
        re_embedding_service: ReEmbeddingService,
    ):
        self.memory_service = memory_service
        self.user_service = user_service
        self.re_embedding_service = re_embedding_service

    async def create_memory(
        self,
        title: str,
        content: str,
        context: str,
        keywords: list[str],
        tags: list[str],
        importance: int,
        ctx: Context,
        project_ids: list[int] | None = None,
        code_artifact_ids: list[int] | None = None,
        document_ids: list[int] | None = None,
        file_ids: list[int] | None = None,
        # Provenance tracking fields
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> MemoryCreateWriteResponse:
        """Adapter for create_memory tool"""
        logger.info("MCP Tool Called -> create memory", extra={"title": title})

        user = await get_user_from_auth(ctx)

        if project_ids is not None:
            project_ids = [_coerce_int_id(x, "project_ids") for x in project_ids]
        if code_artifact_ids is not None:
            code_artifact_ids = [_coerce_int_id(x, "code_artifact_ids") for x in code_artifact_ids]
        if document_ids is not None:
            document_ids = [_coerce_int_id(x, "document_ids") for x in document_ids]
        if file_ids is not None:
            file_ids = _coerce_int_ids(file_ids, "file_ids")

        memory_data = MemoryCreate(
            title=title,
            content=content,
            context=context,
            keywords=keywords,
            tags=tags,
            importance=importance,
            project_ids=project_ids,
            code_artifact_ids=code_artifact_ids,
            document_ids=document_ids,
            file_ids=file_ids,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.memory_service.create_memory(
                user_id=user.id, memory_data=memory_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        memory = write_result.memory
        similar_memories = write_result.similar_memories
        obsolete_matches = await self.memory_service.find_obsolete_matches(
            user_id=user.id,
            memory_id=memory.id,
        )

        logger.info(
            "MCP Tool Call -> create memory completed",
            extra={
                "user_id": user.id,
                "memory_id": memory.id,
                "title": memory.title,
                "linked_memory_ids": memory.linked_memory_ids,
                "similar_memories_count": len(similar_memories),
            },
        )

        return MemoryCreateWriteResponse(
            id=memory.id,
            title=memory.title,
            version=memory.version,
            linked_memory_ids=memory.linked_memory_ids,
            project_ids=memory.project_ids,
            code_artifact_ids=memory.code_artifact_ids,
            document_ids=memory.document_ids,
            file_ids=memory.file_ids,
            similar_memories=similar_memories,
            obsolete_matches=obsolete_matches,
            plugin_warnings=write_result.plugin_warnings,
            link_outcomes=write_result.link_outcomes,
        )

    async def query_memory(
        self,
        query: str,
        ctx: Context,
        query_context: str | None = None,
        k: int = 3,
        include_links: bool = True,
        max_links_per_primary: int = 5,
        importance_threshold: int | None = None,
        project_ids: list[int] | None = None,
        strict_project_filter: bool = False,
        response_format: QueryMemoryResponseFormat = "full",
    ) -> MemoryQueryResult | MemoryQueryCompactResult:
        """Adapter for query_memory tool"""
        response_format = require_query_memory_response_format(response_format)
        # Required rather than optional here: an agent is the caller that can state a
        # reason, and the shared model now accepts None for REST. execute_forgetful_tool
        # passes arguments without annotation checks, so an explicit null or a non-string
        # can reach this guard, as can an omitted argument now that it defaults to None.
        # Reject every form that carries no reason with the one validation error, rather
        # than failing on a missing argument or on calling a string method on None.
        if not isinstance(query_context, str) or not query_context.strip():
            raise ToolError(
                "VALIDATION_ERROR: query_context must explain why the search is being performed",
            )

        logger.info(
            "MCP Tool -> query_memory",
            extra={"query": query[:50], "k": k, "include_links": include_links},
        )

        user = await get_user_from_auth(ctx)

        k = max(1, min(k, 20))

        if importance_threshold is not None:
            importance_threshold = max(1, min(importance_threshold, 10))

        if project_ids is not None:
            project_ids = [_coerce_int_id(x, "project_ids") for x in project_ids]

        result = await self.memory_service.query_memory(
            user_id=user.id,
            memory_query=MemoryQueryRequest(
                query=query,
                query_context=query_context,
                k=k,
                include_links=include_links,
                token_context_threshold=settings.MEMORY_TOKEN_BUDGET,
                max_links_per_primary=max_links_per_primary,
                importance_threshold=importance_threshold,
                project_ids=project_ids,
                strict_project_filter=strict_project_filter,
            ),
        )

        logger.info(
            "MCP Tool -> query memory completed",
            extra={
                "total_memories_returned": result.total_count,
                "token_count": result.token_count,
                "response_format": response_format,
            },
        )

        return project_query_memory_result(result, response_format)

    async def update_memory(
        self,
        ctx: Context,
        memory_id: int | None = None,
        id: int | None = None,
        title: str | None = None,
        content: str | None = None,
        context: str | None = None,
        keywords: list[str] | None = None,
        tags: list[str] | None = None,
        importance: int | None = None,
        project_ids: list[int] | None = None,
        code_artifact_ids: list[int] | None = None,
        document_ids: list[int] | None = None,
        file_ids: list[int] | None = None,
        # Provenance tracking fields
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        **kwargs,
    ) -> MemoryUpdateResponse | None:
        """Adapter for update_memory tool"""
        mid = memory_id if memory_id is not None else id
        if mid is None:
            raise ValueError("update_memory requires memory_id (or id)")
        mid = _coerce_int_id(mid, "memory_id")
        logger.info("MCP Tool -> update_memory", extra={"memory_id": mid})

        # Concurrency token: canonical `version`, `expected_version` alias.
        # Previously both fell into **kwargs and were silently discarded.
        if version is None and "expected_version" in kwargs:
            version = kwargs.pop("expected_version")
        if version is not None:
            version = _coerce_int_id(version, "version")

        user = await get_user_from_auth(ctx)

        if importance is not None:
            importance = max(1, min(importance, 10))

        if project_ids is not None:
            project_ids = [_coerce_int_id(x, "project_ids") for x in project_ids]
        if code_artifact_ids is not None:
            code_artifact_ids = [_coerce_int_id(x, "code_artifact_ids") for x in code_artifact_ids]
        if document_ids is not None:
            document_ids = [_coerce_int_id(x, "document_ids") for x in document_ids]
        if file_ids is not None:
            file_ids = _coerce_int_ids(file_ids, "file_ids")

        updated_dict = filter_none_values(
            title=title,
            content=content,
            context=context,
            keywords=keywords,
            tags=tags,
            importance=importance,
            version=version,
            project_ids=project_ids,
            code_artifact_ids=code_artifact_ids,
            document_ids=document_ids,
            file_ids=file_ids,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        updated_memory = MemoryUpdate(**updated_dict)

        try:
            write_result = await self.memory_service.update_memory(
                user_id=user.id,
                memory_id=mid,
                updated_memory=updated_memory,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        except ConflictError as exc:
            raise ToolError(f"MEMORY_VERSION_CONFLICT: {exc}") from None
        except PreconditionFailedError as exc:
            raise ToolError(f"MEMORY_PRECONDITION_FAILED: {exc}") from None
        refreshed_memory = write_result.memory

        if refreshed_memory is None:
            return None
        return MemoryUpdateResponse(
            **refreshed_memory.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def link_memories(
        self,
        ctx: Context,
        memory_id: int | None = None,
        related_ids: list[int] | int | None = None,
        source_id: int | None = None,
        target_id: int | None = None,
        target_ids: list[int] | int | None = None,
        related_id: int | None = None,
        memory_id_1: int | None = None,
        memory_id_2: int | None = None,
        from_id: int | None = None,
        to_id: int | None = None,
        from_memory_id: int | None = None,
        to_memory_id: int | None = None,
        memory_ids: list[int] | None = None,
        ids: list[int] | None = None,
        id: int | None = None,
        linked_ids: list[int] | int | None = None,
        related_memory_ids: list[int] | int | None = None,
        **kwargs,
    ) -> dict:
        """Adapter for link_memories tool with alias resilience"""
        src: int | None = None
        targets: list[int] = []

        if memory_ids is not None:
            if not isinstance(memory_ids, (list, tuple, set)) or len(memory_ids) < 2:
                raise ValueError("link_memories memory_ids must contain at least 2 IDs [source, target, ...]")
            src = _coerce_int_id(memory_ids[0], "memory_ids[0]")
            targets = [_coerce_int_id(x, "memory_ids") for x in memory_ids[1:]]
        elif ids is not None:
            if not isinstance(ids, (list, tuple, set)) or len(ids) < 2:
                raise ValueError("link_memories ids must contain at least 2 IDs [source, target, ...]")
            src = _coerce_int_id(ids[0], "ids[0]")
            targets = [_coerce_int_id(x, "ids") for x in ids[1:]]
        else:
            raw_src = memory_id if memory_id is not None else (
                source_id if source_id is not None else (
                    from_id if from_id is not None else (
                        from_memory_id if from_memory_id is not None else (
                            memory_id_1 if memory_id_1 is not None else id
                        )
                    )
                )
            )
            if raw_src is not None:
                src = _coerce_int_id(raw_src, "memory_id")

            raw_targets = (
                related_ids
                if related_ids is not None
                else (
                    target_ids
                    if target_ids is not None
                    else (
                        target_id
                        if target_id is not None
                        else (
                            related_id
                            if related_id is not None
                            else (
                                to_id
                                if to_id is not None
                                else (
                                    to_memory_id
                                    if to_memory_id is not None
                                    else (
                                        memory_id_2
                                        if memory_id_2 is not None
                                        else (
                                            linked_ids
                                            if linked_ids is not None
                                            else related_memory_ids
                                        )
                                    )
                                )
                            )
                        )
                    )
                )
            )

            if raw_targets is not None:
                targets = _coerce_int_ids(raw_targets, "related_ids")

        if src is None:
            raise ValueError("link_memories requires memory_id (or source_id)")
        if not targets:
            raise ValueError("related_ids cannot be empty")

        cleaned_related_ids = [rid for rid in dict.fromkeys(targets) if rid != src]

        if not cleaned_related_ids:
            raise ValueError("Cannot link memory to itself")

        logger.info(
            "MCP Tool -> link_memories",
            extra={"memory_id": src, "related_ids": cleaned_related_ids},
        )

        user = await get_user_from_auth(ctx)

        try:
            links_created = await self.memory_service.link_memories(
                user_id=user.id,
                memory_id=src,
                related_ids=cleaned_related_ids,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        logger.info(
            "MCP Tool - memories linked",
            extra={"memory_id": src, "memories_linked": links_created},
        )

        if isinstance(links_created, MemoryLinkResult):
            return {
                "linked_memory_ids": links_created.created_ids,
                **links_created.response_fields(),
            }
        return {"linked_memory_ids": links_created}

    async def unlink_memories(
        self,
        ctx: Context,
        source_id: int | None = None,
        target_id: int | None = None,
        memory_id: int | None = None,
        related_id: int | None = None,
        related_ids: list[int] | int | None = None,
        target_ids: list[int] | int | None = None,
        memory_ids: list[int] | None = None,
        ids: list[int] | None = None,
        memory_id_1: int | None = None,
        memory_id_2: int | None = None,
        from_id: int | None = None,
        to_id: int | None = None,
        from_memory_id: int | None = None,
        to_memory_id: int | None = None,
        id: int | None = None,
        linked_ids: list[int] | int | None = None,
        related_memory_ids: list[int] | int | None = None,
        **kwargs,
    ) -> dict:
        """Adapter for unlink_memories tool with alias resilience"""
        src: int | None = None
        targets: list[int] = []

        if memory_ids is not None:
            if not isinstance(memory_ids, (list, tuple, set)) or len(memory_ids) < 2:
                raise ValueError("unlink_memories memory_ids must contain at least 2 IDs [source, target, ...]")
            src = _coerce_int_id(memory_ids[0], "memory_ids[0]")
            targets = [_coerce_int_id(x, "memory_ids") for x in memory_ids[1:]]
        elif ids is not None:
            if not isinstance(ids, (list, tuple, set)) or len(ids) < 2:
                raise ValueError("unlink_memories ids must contain at least 2 IDs [source, target, ...]")
            src = _coerce_int_id(ids[0], "ids[0]")
            targets = [_coerce_int_id(x, "ids") for x in ids[1:]]
        else:
            raw_src = source_id if source_id is not None else (
                memory_id if memory_id is not None else (
                    from_id if from_id is not None else (
                        from_memory_id if from_memory_id is not None else (
                            memory_id_1 if memory_id_1 is not None else id
                        )
                    )
                )
            )
            if raw_src is not None:
                src = _coerce_int_id(raw_src, "source_id")

            raw_targets = (
                target_id
                if target_id is not None
                else (
                    related_id
                    if related_id is not None
                    else (
                        target_ids
                        if target_ids is not None
                        else (
                            related_ids
                            if related_ids is not None
                            else (
                                to_id
                                if to_id is not None
                                else (
                                    to_memory_id
                                    if to_memory_id is not None
                                    else (
                                        memory_id_2
                                        if memory_id_2 is not None
                                        else (
                                            linked_ids
                                            if linked_ids is not None
                                            else related_memory_ids
                                        )
                                    )
                                )
                            )
                        )
                    )
                )
            )
            if raw_targets is not None:
                targets = _coerce_int_ids(raw_targets, "target_id")

        if src is None:
            raise ValueError("unlink_memories requires source_id (or memory_id)")
        if not targets:
            raise ValueError("unlink_memories requires target_id (or related_ids)")

        cleaned_targets = [tid for tid in dict.fromkeys(targets) if tid != src]
        if not cleaned_targets:
            raise ValueError("Cannot unlink memory from itself or no valid target IDs provided")

        logger.info(
            "MCP Tool -> unlink_memories",
            extra={"source_id": src, "target_ids": cleaned_targets},
        )

        user = await get_user_from_auth(ctx)

        fields = {}
        if getattr(self.memory_service, "has_link_plugin", lambda _: False)("unlink"):
            try:
                result = await self.memory_service.unlink_memories_batch(
                    user_id=user.id, memory_id=src, target_ids=cleaned_targets,
                )
            except WritePluginRejectedError as exc:
                raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
            except WritePluginUnavailableError as exc:
                raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
            all_success = result.all_removed
            fields = result.response_fields()
        else:
            all_success = True
            for tgt in cleaned_targets:
                success = await self.memory_service.unlink_memories(
                    user_id=user.id,
                    memory_id=src,
                    target_id=tgt,
                )
                if not success:
                    all_success = False

        logger.info(
            "MCP Tool - memories unlinked",
            extra={"source_id": src, "target_ids": cleaned_targets, "success": all_success},
        )

        return {"success": all_success, **fields}

    async def get_memory(
        self,
        ctx: Context,
        memory_id: int | None = None,
        id: int | None = None,
        **kwargs,
    ) -> Memory:
        """Adapter for get_memory tool"""
        mid = memory_id if memory_id is not None else id
        if mid is None:
            raise ValueError("get_memory requires memory_id (or id)")
        mid = _coerce_int_id(mid, "memory_id")
        logger.info("MCP Tool -> get_memory", extra={"memory_id": mid})

        user = await get_user_from_auth(ctx)

        memory = await self.memory_service.get_memory(
            user_id=user.id, memory_id=mid,
        )

        logger.info(
            "MCP Tool - successfully retrieved memory",
            extra={"memory_id": memory.id, "user_id": user.id},
        )

        return memory

    async def mark_memory_obsolete(
        self,
        ctx: Context,
        memory_id: int | None = None,
        id: int | None = None,
        *,
        reason: str,
        superseded_by: int | None = None,
        **kwargs,
    ) -> dict:
        """Adapter for mark_memory_obsolete tool"""
        mid = memory_id if memory_id is not None else id
        if mid is None:
            raise ValueError("mark_memory_obsolete requires memory_id (or id)")
        mid = _coerce_int_id(mid, "memory_id")
        if superseded_by is not None:
            superseded_by = _coerce_int_id(superseded_by, "superseded_by")
        logger.info("MCP Tool -> mark_memory_obsolete", extra={"memory_id": mid})

        user = await get_user_from_auth(ctx)

        try:
            result = await self.memory_service.mark_memory_obsolete(
                user_id=user.id,
                memory_id=mid,
                reason=reason,
                superseded_by=superseded_by,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return MemoryLifecycleResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump(mode="json")

    async def unobsolete_memory(
        self,
        ctx: Context,
        memory_id: int | None = None,
        id: int | None = None,
        **kwargs,
    ) -> dict:
        """Adapter for unobsolete_memory tool"""
        mid = memory_id if memory_id is not None else id
        if mid is None:
            raise ValueError("unobsolete_memory requires memory_id (or id)")
        mid = _coerce_int_id(mid, "memory_id")
        logger.info("MCP Tool -> unobsolete_memory", extra={"memory_id": mid})

        user = await get_user_from_auth(ctx)

        try:
            result = await self.memory_service.unobsolete_memory(user_id=user.id, memory_id=mid)
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return MemoryLifecycleResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump(mode="json")

    async def get_recent_memories(
        self,
        ctx: Context,
        limit: int = 10,
        offset: int = 0,
        project_ids: list[int] | None = None,
        include_obsolete: bool = False,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        tags: list[str] | None = None,
        importance_min: int | None = None,
        created_since: str | None = None,
    ) -> dict:
        """Adapter for get_recent_memories tool"""
        user = await get_user_from_auth(ctx)
        limit, offset = clamp_list_pagination(limit, offset)

        if importance_min is not None and (
            isinstance(importance_min, bool)
            or not isinstance(importance_min, int)
            or not 1 <= importance_min <= 10
        ):
            raise ToolError("importance_min must be an integer between 1 and 10")

        since = None
        if created_since is not None:
            if not isinstance(created_since, str):
                raise ToolError("created_since must be an ISO 8601 timestamp with a timezone")
            try:
                since = datetime.fromisoformat(created_since.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ToolError(
                    "created_since must be an ISO 8601 timestamp with a timezone",
                ) from exc
            if "T" not in created_since or since.tzinfo is None or since.utcoffset() is None:
                raise ToolError("created_since must be an ISO 8601 timestamp with a timezone")
            since = since.astimezone(UTC)

        if project_ids is not None:
            project_ids = [_coerce_int_id(x, "project_ids") for x in project_ids]

        logger.info(
            "MCP Tool -> get_recent_memories",
            extra={
                "limit": limit,
                "offset": offset,
                "project_ids": project_ids,
                "include_obsolete": include_obsolete,
                "sort_by": sort_by,
                "sort_order": sort_order,
                "tags": tags,
                "importance_min": importance_min,
                "created_since": created_since,
            },
        )

        # Envelope the list in a dict (like the list_* tools) so an empty result keeps
        # an object root: a bare [] carries no MCP structured content and collapses to
        # null on the remote wire. total_count is already computed by the service.
        memories, total_count = await self.memory_service.list_memories(
            user_id=user.id,
            limit=limit,
            offset=offset,
            project_ids=project_ids,
            include_obsolete=include_obsolete,
            sort_by=sort_by,
            sort_order=sort_order,
            tags=tags,
            importance_min=importance_min,
            created_since=since,
        )

        return {"memories": memories, "total_count": total_count}

    async def rebuild_embeddings(
        self,
        ctx: Context,
        memory_ids: list[int] | None = None,
        project_id: int | None = None,
    ) -> dict[str, Any]:
        """Adapter for `rebuild_embeddings` MCP tool (issue #39).

        Re-runs the embedding pipeline on a *user-scoped* subset of memories
        without ever resetting global vector storage. Designed to refresh
        explicit ids, a single project, or all caller-owned memories instead
        of forcing the destructive `--re-embed` full-migration path used by
        `re_embed_all`.

        Returns a structured result so callers can act on partial success:
        `rebuilt_ids`, `skipped_ids`, `failed`.
        """
        if memory_ids is not None:
            memory_ids = [_coerce_int_id(x, "memory_ids") for x in memory_ids]
        if project_id is not None:
            project_id = _coerce_int_id(project_id, "project_id")

        logger.info(
            "MCP Tool -> rebuild_embeddings",
            extra={
                "memory_ids": memory_ids,
                "project_id": project_id,
            },
        )

        user = await get_user_from_auth(ctx)
        service = self.re_embedding_service
        try:
            await service.validate_targeted_scope(user.id, memory_ids, project_id)
        except ValueError as exc:
            raise ToolError(f"VALIDATION_ERROR: {exc}") from exc

        result = await service.rebuild_targeted(
            user_id=user.id,
            memory_ids=memory_ids,
            project_id=project_id,
        )
        response = {
            "rebuilt_ids": result.rebuilt_ids,
            "skipped_ids": result.skipped_ids,
            "failed": result.failed,
        }
        if getattr(result, "link_outcomes", None) is not None:
            response["link_outcomes"] = result.link_outcomes
        if getattr(result, "plugin_warnings", []):
            response["plugin_warnings"] = result.plugin_warnings
        return response


def create_memory_adapters(
    memory_service: MemoryService, user_service: UserService,
    re_embedding_service: ReEmbeddingService,
) -> dict[str, Any]:
    """Create all memory tool adapters and return as dict"""
    adapters = MemoryToolAdapters(memory_service, user_service, re_embedding_service)
    return {
        "create_memory": adapters.create_memory,
        "query_memory": adapters.query_memory,
        "update_memory": adapters.update_memory,
        "link_memories": adapters.link_memories,
        "unlink_memories": adapters.unlink_memories,
        "get_memory": adapters.get_memory,
        "mark_memory_obsolete": adapters.mark_memory_obsolete,
        "unobsolete_memory": adapters.unobsolete_memory,
        "get_recent_memories": adapters.get_recent_memories,
        "rebuild_embeddings": adapters.rebuild_embeddings,
    }


# ============================================================================
# Project Tool Adapters
# ============================================================================


class ProjectToolAdapters:
    """Wraps project service methods as registry-compatible callables"""

    def __init__(self, project_service: ProjectService, user_service: UserService):
        self.project_service = project_service
        self.user_service = user_service

    async def create_project(
        self,
        name: str,
        description: str,
        project_type: ProjectType,
        ctx: Context,
        status: ProjectStatus = ProjectStatus.ACTIVE,
        repo_name: str | None = None,
        last_encoding_point: str | None = None,
        notes: str | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> Project:
        """Adapter for create_project tool"""
        user = await get_user_from_auth(ctx)

        project_data = ProjectCreate(
            name=name,
            description=description,
            project_type=project_type,
            status=status,
            repo_name=repo_name,
            last_encoding_point=last_encoding_point,
            notes=notes,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        project = await self.project_service.create_project(
            user_id=user.id, project_data=project_data,
        )

        return project

    async def update_project(
        self,
        project_id: int,
        ctx: Context,
        name: str | None = None,
        description: str | None = None,
        project_type: ProjectType | None = None,
        status: ProjectStatus | None = None,
        repo_name: str | None = None,
        last_encoding_point: str | None = None,
        notes: str | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> Project:
        """Adapter for update_project tool"""
        project_id = _coerce_int_id(project_id, "project_id")
        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            name=name,
            description=description,
            project_type=project_type,
            status=status,
            repo_name=repo_name,
            last_encoding_point=last_encoding_point,
            notes=notes,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        project_data = ProjectUpdate(**updated_dict)

        project = await self.project_service.update_project(
            user_id=user.id,
            project_id=project_id,
            project_data=project_data,
        )

        return project

    async def delete_project(self, project_id: int, ctx: Context) -> dict:
        """Adapter for delete_project tool"""
        project_id = _coerce_int_id(project_id, "project_id")
        user = await get_user_from_auth(ctx)

        result = await self.project_service.delete_project(
            user_id=user.id, project_id=project_id,
        )

        return {"success": result, "project_id": project_id}

    async def list_projects(
        self,
        ctx: Context,
        status: str | None = None,
        repo_name: str | None = None,
        name: str | None = None,
    ) -> dict:
        """Adapter for list_projects tool"""
        user = await get_user_from_auth(ctx)

        # Convert string to enum if provided
        status_enum = ProjectStatus(status) if status else None

        result = await self.project_service.list_projects(
            user_id=user.id,
            status=status_enum,
            repo_name=repo_name,
            name=name,
        )

        count = len(result)
        return {
            "projects": result,
            "total_count": count,
            "count": count,
            "name_filter": name,
        }

    async def get_project(self, project_id: int, ctx: Context) -> Project:
        """Adapter for get_project tool"""
        project_id = _coerce_int_id(project_id, "project_id")
        user = await get_user_from_auth(ctx)

        project = await self.project_service.get_project(
            user_id=user.id, project_id=project_id,
        )

        return project


def create_project_adapters(
    project_service: ProjectService, user_service: UserService,
) -> dict[str, Any]:
    """Create all project tool adapters and return as dict"""
    adapters = ProjectToolAdapters(project_service, user_service)
    return {
        "create_project": adapters.create_project,
        "update_project": adapters.update_project,
        "delete_project": adapters.delete_project,
        "list_projects": adapters.list_projects,
        "get_project": adapters.get_project,
    }


# ============================================================================
# CodeArtifact Tool Adapters
# ============================================================================


class CodeArtifactToolAdapters:
    """Wraps code artifact service methods as registry-compatible callables"""

    def __init__(
        self, code_artifact_service: CodeArtifactService, user_service: UserService,
    ):
        self.code_artifact_service = code_artifact_service
        self.user_service = user_service

    async def create_code_artifact(
        self,
        title: str,
        description: str,
        code: str,
        language: str,
        ctx: Context,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> CodeArtifact:
        """Adapter for create_code_artifact tool"""
        user = await get_user_from_auth(ctx)

        artifact_data = CodeArtifactCreate(
            title=title,
            description=description,
            code=code,
            language=language,
            tags=tags or [],
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.code_artifact_service.create_code_artifact(
                user_id=user.id, artifact_data=artifact_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return CodeArtifactWriteResponse(
            **write_result.artifact.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def get_code_artifact(self, artifact_id: int, ctx: Context) -> CodeArtifact:
        """Adapter for get_code_artifact tool"""
        user = await get_user_from_auth(ctx)

        artifact = await self.code_artifact_service.get_code_artifact(
            user_id=user.id, artifact_id=artifact_id,
        )

        return artifact

    async def list_code_artifacts(
        self,
        ctx: Context,
        project_id: int | None = None,
        language: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Adapter for list_code_artifacts tool"""
        user = await get_user_from_auth(ctx)

        result = await self.code_artifact_service.list_code_artifacts(
            user_id=user.id,
            project_id=project_id,
            language=language,
            tags=tags,
        )

        return {"code_artifacts": result, "total_count": len(result)}

    async def update_code_artifact(
        self,
        artifact_id: int,
        ctx: Context,
        title: str | None = None,
        description: str | None = None,
        code: str | None = None,
        language: str | None = None,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        expected_version: int | None = None,
    ) -> CodeArtifact:
        """Adapter for update_code_artifact tool"""
        if version is None:
            version = expected_version
        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            title=title,
            description=description,
            code=code,
            language=language,
            tags=tags,
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
            version=version,
        )

        artifact_data = CodeArtifactUpdate(**updated_dict)

        try:
            write_result = await self.code_artifact_service.update_code_artifact(
                user_id=user.id,
                artifact_id=artifact_id,
                artifact_data=artifact_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        except ConflictError as exc:
            raise ToolError(f"CODE_ARTIFACT_VERSION_CONFLICT: {exc}") from None
        except PreconditionFailedError as exc:
            raise ToolError(f"CODE_ARTIFACT_PRECONDITION_FAILED: {exc}") from None

        return CodeArtifactWriteResponse(
            **write_result.artifact.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_code_artifact(self, artifact_id: int, ctx: Context) -> dict:
        """Adapter for delete_code_artifact tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.code_artifact_service.delete_code_artifact(
                user_id=user.id, artifact_id=artifact_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = CodeArtifactDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": artifact_id}


def create_code_artifact_adapters(
    code_artifact_service: CodeArtifactService, user_service: UserService,
) -> dict[str, Any]:
    """Create all code artifact tool adapters and return as dict"""
    adapters = CodeArtifactToolAdapters(code_artifact_service, user_service)
    return {
        "create_code_artifact": adapters.create_code_artifact,
        "get_code_artifact": adapters.get_code_artifact,
        "list_code_artifacts": adapters.list_code_artifacts,
        "update_code_artifact": adapters.update_code_artifact,
        "delete_code_artifact": adapters.delete_code_artifact,
    }


# ============================================================================
# Document Tool Adapters
# ============================================================================


class DocumentToolAdapters:
    """Wraps document service methods as registry-compatible callables"""

    def __init__(self, document_service: DocumentService, user_service: UserService):
        self.document_service = document_service
        self.user_service = user_service

    async def create_document(
        self,
        title: str,
        description: str,
        content: str,
        ctx: Context,
        document_type: str = "text",
        filename: str | None = None,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> Document:
        """Adapter for create_document tool"""
        user = await get_user_from_auth(ctx)

        document_data = DocumentCreate(
            title=title,
            description=description,
            content=content,
            document_type=document_type,
            filename=filename,
            tags=tags or [],
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.document_service.create_document(
                user_id=user.id, document_data=document_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return DocumentWriteResponse(
            **write_result.document.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def get_document(self, document_id: int, ctx: Context) -> Document:
        """Adapter for get_document tool"""
        user = await get_user_from_auth(ctx)

        document = await self.document_service.get_document(
            user_id=user.id, document_id=document_id,
        )

        return document

    async def list_documents(
        self,
        ctx: Context,
        project_id: int | None = None,
        document_type: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Adapter for list_documents tool"""
        user = await get_user_from_auth(ctx)

        result = await self.document_service.list_documents(
            user_id=user.id,
            project_id=project_id,
            document_type=document_type,
            tags=tags,
        )

        return {"documents": result, "total_count": len(result)}

    async def update_document(
        self,
        document_id: int,
        ctx: Context,
        title: str | None = None,
        description: str | None = None,
        content: str | None = None,
        document_type: str | None = None,
        filename: str | None = None,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        expected_version: int | None = None,
    ) -> Document:
        """Adapter for update_document tool"""
        if version is None:
            version = expected_version
        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            title=title,
            description=description,
            content=content,
            document_type=document_type,
            filename=filename,
            tags=tags,
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
            version=version,
        )

        document_data = DocumentUpdate(**updated_dict)

        try:
            write_result = await self.document_service.update_document(
                user_id=user.id,
                document_id=document_id,
                document_data=document_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        except ConflictError as exc:
            raise ToolError(f"DOCUMENT_VERSION_CONFLICT: {exc}") from None
        except PreconditionFailedError as exc:
            raise ToolError(f"DOCUMENT_PRECONDITION_FAILED: {exc}") from None

        return DocumentWriteResponse(
            **write_result.document.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_document(self, document_id: int, ctx: Context) -> dict:
        """Adapter for delete_document tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.document_service.delete_document(
                user_id=user.id, document_id=document_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = DocumentDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": document_id}

    async def get_document_memories(self, document_id: int, ctx: Context) -> dict:
        """Adapter for get_document_memories tool"""
        document_id = _coerce_int_id(document_id, "document_id")
        user = await get_user_from_auth(ctx)

        memory_ids, count, memories = await self.document_service.get_document_memories(
            user_id=user.id, document_id=document_id,
        )

        return {
            "memory_ids": memory_ids,
            "count": count,
            "memories": [{"id": mid, "title": title} for mid, title in memories],
        }


def create_document_adapters(
    document_service: DocumentService, user_service: UserService,
) -> dict[str, Any]:
    """Create all document tool adapters and return as dict"""
    adapters = DocumentToolAdapters(document_service, user_service)
    return {
        "create_document": adapters.create_document,
        "get_document": adapters.get_document,
        "list_documents": adapters.list_documents,
        "update_document": adapters.update_document,
        "delete_document": adapters.delete_document,
        "get_document_memories": adapters.get_document_memories,
    }


# ============================================================================
# Entity Tool Adapters
# ============================================================================


class EntityToolAdapters:
    """Wraps entity service methods as registry-compatible callables"""

    def __init__(self, entity_service: EntityService, user_service: UserService):
        self.entity_service = entity_service
        self.user_service = user_service

    async def create_entity(
        self,
        name: str,
        entity_type: str,
        ctx: Context,
        custom_type: str | None = None,
        notes: str | None = None,
        tags: list[str] | None = None,
        aka: list[str] | None = None,
        project_ids: list[int] | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> Entity:
        """Adapter for create_entity tool"""
        user = await get_user_from_auth(ctx)

        # Use filter_none_values to avoid passing None for fields with defaults
        entity_dict = filter_none_values(
            name=name,
            entity_type=entity_type,
            custom_type=custom_type,
            notes=notes,
            tags=tags,
            aka=aka,
            project_ids=project_ids,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )
        entity_data = EntityCreate(**entity_dict)

        try:
            write_result = await self.entity_service.create_entity(
                user_id=user.id, entity_data=entity_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return EntityWriteResponse(
            **write_result.entity.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def get_entity(self, entity_id: int, ctx: Context) -> Entity:
        """Adapter for get_entity tool"""
        user = await get_user_from_auth(ctx)

        entity = await self.entity_service.get_entity(
            user_id=user.id, entity_id=entity_id,
        )

        return entity

    async def list_entities(
        self,
        ctx: Context,
        project_ids: list[int] | None = None,
        entity_type: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Adapter for list_entities tool"""
        user = await get_user_from_auth(ctx)

        # Convert string to enum if provided
        entity_type_enum = EntityType(entity_type) if entity_type else None

        # MCP adapter returns all entities (no pagination params exposed)
        entities, total = await self.entity_service.list_entities(
            user_id=user.id,
            project_ids=project_ids,
            entity_type=entity_type_enum,
            tags=tags,
            limit=10000,  # High limit to return all entities for MCP
        )

        return {"entities": entities, "total_count": total}

    async def search_entities(
        self,
        query: str,
        ctx: Context,
        entity_type: str | None = None,
        tags: list[str] | None = None,
        limit: int = 20,
    ) -> dict:
        """Adapter for search_entities tool"""
        user = await get_user_from_auth(ctx)

        # Convert string to enum if provided
        entity_type_enum = EntityType(entity_type) if entity_type else None

        result = await self.entity_service.search_entities(
            user_id=user.id,
            search_query=query,
            entity_type=entity_type_enum,
            tags=tags,
            limit=limit,
        )

        return {
            "entities": result,
            "total_count": len(result),
            "search_query": query,
            "filters": {"entity_type": entity_type, "tags": tags, "limit": limit},
        }

    async def update_entity(
        self,
        entity_id: int,
        ctx: Context,
        name: str | None = None,
        entity_type: str | None = None,
        custom_type: str | None = None,
        notes: str | None = None,
        tags: list[str] | None = None,
        aka: list[str] | None = None,
        project_ids: list[int] | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> Entity:
        """Adapter for update_entity tool"""
        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            name=name,
            entity_type=entity_type,
            custom_type=custom_type,
            notes=notes,
            tags=tags,
            aka=aka,
            project_ids=project_ids,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        entity_data = EntityUpdate(**updated_dict)

        try:
            write_result = await self.entity_service.update_entity(
                user_id=user.id,
                entity_id=entity_id,
                entity_data=entity_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return EntityWriteResponse(
            **write_result.entity.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_entity(self, entity_id: int, ctx: Context) -> dict:
        """Adapter for delete_entity tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.entity_service.delete_entity(
                user_id=user.id, entity_id=entity_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = EntityDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": entity_id}

    async def link_entity_to_memory(
        self, entity_id: int, memory_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_entity_to_memory tool"""
        user = await get_user_from_auth(ctx)

        result = await self.entity_service.link_entity_to_memory(
            user_id=user.id, entity_id=entity_id, memory_id=memory_id,
        )

        return {"success": result}

    async def unlink_entity_from_memory(
        self, entity_id: int, memory_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_entity_from_memory tool"""
        user = await get_user_from_auth(ctx)

        result = await self.entity_service.unlink_entity_from_memory(
            user_id=user.id, entity_id=entity_id, memory_id=memory_id,
        )

        return {"success": result}

    async def link_entity_to_project(
        self, entity_id: int, project_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_entity_to_project tool"""
        user = await get_user_from_auth(ctx)

        result = await self.entity_service.link_entity_to_project(
            user_id=user.id, entity_id=entity_id, project_id=project_id,
        )

        return {"success": result}

    async def unlink_entity_from_project(
        self, entity_id: int, project_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_entity_from_project tool"""
        user = await get_user_from_auth(ctx)

        result = await self.entity_service.unlink_entity_from_project(
            user_id=user.id, entity_id=entity_id, project_id=project_id,
        )

        return {"success": result}

    async def create_entity_relationship(
        self,
        source_entity_id: int,
        target_entity_id: int,
        relationship_type: str,
        ctx: Context,
        strength: float | None = None,
        confidence: float | None = None,
        metadata: dict[str, Any] | None = None,
        # Provenance (no confidence - already has its own parameter)
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> EntityRelationship:
        """Adapter for create_entity_relationship tool"""
        user = await get_user_from_auth(ctx)

        relationship_data = EntityRelationshipCreate(
            source_entity_id=source_entity_id,
            target_entity_id=target_entity_id,
            relationship_type=relationship_type,
            strength=strength,
            confidence=confidence,
            metadata=metadata,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.entity_service.create_entity_relationship(
                user_id=user.id, relationship_data=relationship_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return EntityRelationshipWriteResponse(
            **write_result.relationship.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def get_entity_relationships(
        self,
        entity_id: int,
        ctx: Context,
        direction: str | None = None,
        relationship_type: str | None = None,
    ) -> dict:
        """Adapter for get_entity_relationships tool"""
        user = await get_user_from_auth(ctx)

        result = await self.entity_service.get_entity_relationships(
            user_id=user.id,
            entity_id=entity_id,
            direction=direction,
            relationship_type=relationship_type,
        )

        return {"relationships": result}

    async def update_entity_relationship(
        self,
        relationship_id: int,
        ctx: Context,
        relationship_type: str | None = None,
        strength: float | None = None,
        confidence: float | None = None,
        metadata: dict[str, Any] | None = None,
        # Provenance (no confidence - already has its own parameter)
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ) -> EntityRelationship:
        """Adapter for update_entity_relationship tool"""
        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            relationship_type=relationship_type,
            strength=strength,
            confidence=confidence,
            metadata=metadata,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        relationship_data = EntityRelationshipUpdate(**updated_dict)

        try:
            write_result = await self.entity_service.update_entity_relationship(
                user_id=user.id,
                relationship_id=relationship_id,
                relationship_data=relationship_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return EntityRelationshipWriteResponse(
            **write_result.relationship.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_entity_relationship(
        self, relationship_id: int, ctx: Context,
    ) -> dict:
        """Adapter for delete_entity_relationship tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.entity_service.delete_entity_relationship(
                user_id=user.id, relationship_id=relationship_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = EntityDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": relationship_id}

    async def get_entity_memories(self, entity_id: int, ctx: Context) -> dict:
        """Adapter for get_entity_memories tool"""
        user = await get_user_from_auth(ctx)

        memory_ids, count, memories = await self.entity_service.get_entity_memories(
            user_id=user.id, entity_id=entity_id,
        )

        return {
            "memory_ids": memory_ids,
            "count": count,
            "memories": [{"id": mid, "title": title} for mid, title in memories],
        }

    async def get_memory_entities(self, memory_id: int, ctx: Context) -> dict:
        """Adapter for get_memory_entities tool"""
        user = await get_user_from_auth(ctx)

        entity_ids, count, entities = await self.entity_service.get_memory_entities(
            user_id=user.id, memory_id=memory_id,
        )

        return {
            "entity_ids": entity_ids,
            "count": count,
            "entities": [
                {"id": entity_id, "name": name, "entity_type": entity_type}
                for entity_id, name, entity_type in entities
            ],
        }


def create_entity_adapters(
    entity_service: EntityService, user_service: UserService,
) -> dict[str, Any]:
    """Create all entity tool adapters and return as dict"""
    adapters = EntityToolAdapters(entity_service, user_service)
    return {
        "create_entity": adapters.create_entity,
        "get_entity": adapters.get_entity,
        "list_entities": adapters.list_entities,
        "search_entities": adapters.search_entities,
        "update_entity": adapters.update_entity,
        "delete_entity": adapters.delete_entity,
        "link_entity_to_memory": adapters.link_entity_to_memory,
        "unlink_entity_from_memory": adapters.unlink_entity_from_memory,
        "link_entity_to_project": adapters.link_entity_to_project,
        "unlink_entity_from_project": adapters.unlink_entity_from_project,
        "create_entity_relationship": adapters.create_entity_relationship,
        "get_entity_relationships": adapters.get_entity_relationships,
        "update_entity_relationship": adapters.update_entity_relationship,
        "delete_entity_relationship": adapters.delete_entity_relationship,
        "get_entity_memories": adapters.get_entity_memories,
        "get_memory_entities": adapters.get_memory_entities,
    }


# ============================================================================
# Plan Tool Adapters
# ============================================================================


class PlanToolAdapters:
    """Wraps plan service methods as registry-compatible callables"""

    def __init__(self, plan_service, user_service):
        self.plan_service = plan_service
        self.user_service = user_service

    async def create_plan(
        self,
        title: str,
        project_id: int,
        ctx: Context,
        goal: str | None = None,
        context: str | None = None,
        status: str = "draft",
        external_ref: str | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ):
        from app.models.plan_models import PlanCreate, PlanStatus
        user = await get_user_from_auth(ctx)
        plan_data = PlanCreate(
            title=title,
            project_id=project_id,
            goal=goal,
            context=context,
            status=PlanStatus(status),
            external_ref=external_ref,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )
        try:
            result = await self.plan_service.create_plan(user_id=user.id, plan_data=plan_data)
        except PlanPluginRejectedError as exc:
            raise ToolError(f"PLAN_PLUGIN_REJECTED: {exc}") from None
        except PlanPluginUnavailableError as exc:
            raise ToolError(f"PLAN_PLUGIN_UNAVAILABLE: {exc}") from None
        return PlanWriteResponse(**result.plan.model_dump(), plugin_warnings=result.plugin_warnings)

    async def update_plan(
        self,
        plan_id: int,
        ctx: Context,
        title: str | None = None,
        goal: str | None = None,
        context: str | None = None,
        status: str | None = None,
        external_ref: str | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        expected_version: int | None = None,
    ):
        from app.models.plan_models import PlanStatus, PlanUpdate
        if version is None:
            version = expected_version
        user = await get_user_from_auth(ctx)
        updated_dict = filter_none_values(
            title=title, goal=goal, context=context,
            status=PlanStatus(status) if status else None,
            external_ref=external_ref,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
            version=version,
        )
        plan_data = PlanUpdate(**updated_dict)
        try:
            result = await self.plan_service.update_plan(
                user_id=user.id, plan_id=plan_id, plan_data=plan_data,
            )
        except PlanPluginRejectedError as exc:
            raise ToolError(f"PLAN_PLUGIN_REJECTED: {exc}") from None
        except PlanPluginUnavailableError as exc:
            raise ToolError(f"PLAN_PLUGIN_UNAVAILABLE: {exc}") from None
        except PlanPluginStateChangedError as exc:
            raise ToolError(f"PLAN_PLUGIN_STATE_CHANGED: {exc}") from None
        except ConflictError as exc:
            if getattr(exc, "error_code", None) == "version_conflict":
                raise ToolError(f"PLAN_VERSION_CONFLICT: {exc}") from None
            raise
        except PreconditionFailedError as exc:
            raise ToolError(f"PLAN_PRECONDITION_FAILED: {exc}") from None
        if result.plan is None:
            return None
        return PlanWriteResponse(**result.plan.model_dump(), plugin_warnings=result.plugin_warnings)

    async def delete_plan(self, plan_id: int, ctx: Context):
        user = await get_user_from_auth(ctx)
        try:
            result = await self.plan_service.delete_plan(user_id=user.id, plan_id=plan_id)
        except PlanPluginRejectedError as exc:
            raise ToolError(f"PLAN_PLUGIN_REJECTED: {exc}") from None
        except PlanPluginUnavailableError as exc:
            raise ToolError(f"PLAN_PLUGIN_UNAVAILABLE: {exc}") from None
        return PlanningDeleteResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump()

    async def get_plan(self, plan_id: int, ctx: Context):
        user = await get_user_from_auth(ctx)
        return await self.plan_service.get_plan(user_id=user.id, plan_id=plan_id)

    async def list_plans(
        self,
        ctx: Context,
        project_id: int | None = None,
        status: str | None = None,
        external_ref: str | None = None,
    ):
        from app.models.plan_models import PlanStatus
        user = await get_user_from_auth(ctx)
        status_enum = PlanStatus(status) if status else None
        plans = await self.plan_service.list_plans(
            user_id=user.id, project_id=project_id, status=status_enum,
            external_ref=external_ref,
        )
        return {"plans": plans, "total_count": len(plans)}


def create_plan_adapters(plan_service, user_service) -> dict[str, Any]:
    """Create all plan tool adapters and return as dict"""
    adapters = PlanToolAdapters(plan_service, user_service)
    return {
        "create_plan": adapters.create_plan,
        "update_plan": adapters.update_plan,
        "delete_plan": adapters.delete_plan,
        "get_plan": adapters.get_plan,
        "list_plans": adapters.list_plans,
    }


# ============================================================================
# Task Tool Adapters
# ============================================================================


class TaskToolAdapters:
    """Wraps task service methods as registry-compatible callables"""

    def __init__(self, task_service, user_service):
        self.task_service = task_service
        self.user_service = user_service

    async def create_task(
        self,
        title: str,
        plan_id: int,
        ctx: Context,
        description: str | None = None,
        priority: str = "P2",
        assigned_agent: str | None = None,
        criteria: list[dict[str, Any]] | None = None,
        dependency_ids: list[int] | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ):
        from app.models.plan_models import CriterionCreate, TaskCreate, TaskPriority
        user = await get_user_from_auth(ctx)
        criteria_models = None
        if criteria:
            criteria_models = [CriterionCreate(**c) for c in criteria]
        task_data = TaskCreate(
            title=title,
            plan_id=plan_id,
            description=description,
            priority=TaskPriority(priority),
            assigned_agent=assigned_agent,
            criteria=criteria_models,
            dependency_ids=dependency_ids,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )
        try:
            write_result = await self.task_service.create_task(
                user_id=user.id, task_data=task_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return TaskWriteResponse(
            **write_result.task.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def update_task(
        self,
        task_id: int,
        ctx: Context,
        title: str | None = None,
        description: str | None = None,
        priority: str | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        expected_version: int | None = None,
    ):
        from app.models.plan_models import TaskPriority, TaskUpdate
        if version is None:
            version = expected_version
        user = await get_user_from_auth(ctx)
        updated_dict = filter_none_values(
            title=title, description=description,
            priority=TaskPriority(priority) if priority else None,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
            version=version,
        )
        task_data = TaskUpdate(**updated_dict)
        try:
            write_result = await self.task_service.update_task(
                user_id=user.id, task_id=task_id, task_data=task_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        except ConflictError as exc:
            if getattr(exc, "error_code", None) == "version_conflict":
                raise ToolError(f"TASK_VERSION_CONFLICT: {exc}") from None
            raise
        except PreconditionFailedError as exc:
            raise ToolError(f"TASK_PRECONDITION_FAILED: {exc}") from None
        if not write_result:
            return None
        return TaskWriteResponse(
            **write_result.task.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_task(self, task_id: int, ctx: Context):
        task_id = _coerce_int_id(task_id, "task_id")
        user = await get_user_from_auth(ctx)
        try:
            result = await self.task_service.delete_task(user_id=user.id, task_id=task_id)
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return PlanningDeleteResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump()

    async def get_task(self, task_id: int, ctx: Context):
        user = await get_user_from_auth(ctx)
        return await self.task_service.get_task(user_id=user.id, task_id=task_id)

    async def query_tasks(
        self,
        plan_id: int,
        ctx: Context,
        state: str | None = None,
        priority: str | None = None,
        assigned_agent: str | None = None,
    ):
        from app.models.plan_models import TaskPriority, TaskState
        user = await get_user_from_auth(ctx)
        state_enum = TaskState(state) if state else None
        priority_enum = TaskPriority(priority) if priority else None
        tasks = await self.task_service.list_tasks(
            user_id=user.id, plan_id=plan_id,
            state=state_enum, priority=priority_enum,
            assigned_agent=assigned_agent,
        )
        return {"tasks": tasks, "total_count": len(tasks)}

    @staticmethod
    def _action_id(value: Any, field: str) -> int:
        try:
            return _coerce_int_id(value, field)
        except ValueError:
            raise ToolError(
                f"{field} must be an integer, integral float, or integer string "
                f"(got {type(value).__name__}); correct it and retry",
            ) from None

    @staticmethod
    def _action_version(value: Any) -> int:
        if type(value) is not int:
            raise ToolError(
                f"version must be an integer task version (got {type(value).__name__}); "
                "call get_task and retry with its current version",
            )
        return value

    async def claim_task(
        self,
        task_id: int,
        agent_id: str,
        version: int,
        ctx: Context,
    ):
        """Claim a task after validating the MCP action arguments."""
        version = self._action_version(version)
        if not isinstance(agent_id, str):
            raise ToolError(
                f"agent_id must be a string (got {type(agent_id).__name__}); "
                "correct it and retry",
            )
        task_id = self._action_id(task_id, "task_id")
        user = await get_user_from_auth(ctx)
        try:
            claim_result = await self.task_service.claim_task(
                user_id=user.id, task_id=task_id,
                agent_id=agent_id, expected_version=version,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return TaskTransitionResponse(
            **claim_result.task.model_dump(), plugin_warnings=claim_result.plugin_warnings,
        )

    async def transition_task(
        self,
        task_id: int,
        state: str,
        version: int,
        ctx: Context,
    ):
        """Transition a task after validating the MCP action arguments."""
        from app.models.plan_models import TaskState
        version = self._action_version(version)
        allowed_states = ", ".join(item.value for item in TaskState)
        if not isinstance(state, str):
            raise ToolError(
                f"state must be a string with one of: {allowed_states} "
                f"(got {type(state).__name__}); correct it and retry",
            )
        try:
            new_state = TaskState(state)
        except ValueError:
            raise ToolError(
                f"state must be one of: {allowed_states}; correct it and retry",
            ) from None
        task_id = self._action_id(task_id, "task_id")
        user = await get_user_from_auth(ctx)
        try:
            result = await self.task_service.transition_task(
                user_id=user.id, task_id=task_id,
                new_state=new_state, expected_version=version,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return TaskTransitionResponse(**result.task.model_dump(), plugin_warnings=result.plugin_warnings)

    async def add_criterion(
        self,
        task_id: int,
        description: str,
        ctx: Context,
    ):
        from app.models.plan_models import CriterionCreate
        user = await get_user_from_auth(ctx)
        try:
            write_result = await self.task_service.add_criterion(
                user_id=user.id, task_id=task_id,
                criterion_data=CriterionCreate(description=description),
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return CriterionWriteResponse(
            **write_result.criterion.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def verify_criterion(
        self,
        criterion_id: int,
        met: bool,
        ctx: Context,
    ):
        from app.models.plan_models import CriterionUpdate
        user = await get_user_from_auth(ctx)
        try:
            write_result = await self.task_service.update_criterion(
                user_id=user.id, criterion_id=criterion_id,
                criterion_data=CriterionUpdate(met=met),
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return CriterionWriteResponse(
            **write_result.criterion.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_criterion(self, criterion_id: int, ctx: Context):
        user = await get_user_from_auth(ctx)
        try:
            result = await self.task_service.delete_criterion(
                user_id=user.id, criterion_id=criterion_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return PlanningDeleteResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump()

    async def add_dependency(
        self,
        task_id: int,
        depends_on_task_id: int,
        ctx: Context,
    ):
        """Add a dependency after validating both MCP task identifiers."""
        task_id = self._action_id(task_id, "task_id")
        depends_on_task_id = self._action_id(depends_on_task_id, "depends_on_task_id")
        user = await get_user_from_auth(ctx)
        try:
            write_result = await self.task_service.add_dependency(
                user_id=user.id, task_id=task_id,
                depends_on_task_id=depends_on_task_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return TaskDependencyWriteResponse(
            **write_result.dependency.model_dump(),
            plugin_warnings=write_result.plugin_warnings,
        )

    async def remove_dependency(
        self,
        task_id: int,
        depends_on_task_id: int,
        ctx: Context,
    ):
        user = await get_user_from_auth(ctx)
        try:
            result = await self.task_service.remove_dependency(
                user_id=user.id, task_id=task_id,
                depends_on_task_id=depends_on_task_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        return PlanningDeleteResponse(
            success=result.success, plugin_warnings=result.plugin_warnings,
        ).model_dump()


def create_task_adapters(task_service, user_service) -> dict[str, Any]:
    """Create all task tool adapters and return as dict"""
    adapters = TaskToolAdapters(task_service, user_service)
    return {
        "create_task": adapters.create_task,
        "update_task": adapters.update_task,
        "delete_task": adapters.delete_task,
        "get_task": adapters.get_task,
        "query_tasks": adapters.query_tasks,
        "claim_task": adapters.claim_task,
        "transition_task": adapters.transition_task,
        "add_criterion": adapters.add_criterion,
        "verify_criterion": adapters.verify_criterion,
        "delete_criterion": adapters.delete_criterion,
        "add_dependency": adapters.add_dependency,
        "remove_dependency": adapters.remove_dependency,
    }


# ============================================================================
# File Tool Adapters
# ============================================================================


class FileToolAdapters:
    """Wraps file service methods as registry-compatible callables"""

    def __init__(self, file_service, user_service: UserService):
        self.file_service = file_service
        self.user_service = user_service

    async def create_file(
        self,
        filename: str,
        description: str,
        data: str,
        mime_type: str,
        ctx: Context,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ):
        """Adapter for create_file tool"""
        from app.models.file_models import FileCreate

        user = await get_user_from_auth(ctx)

        file_data = FileCreate(
            filename=filename,
            description=description,
            data=data,
            mime_type=mime_type,
            tags=tags or [],
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.file_service.create_file(
                user_id=user.id, file_data=file_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return FileWriteResponse(
            **write_result.file.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def get_file(self, file_id: int, ctx: Context):
        """Adapter for get_file tool"""
        user = await get_user_from_auth(ctx)

        file = await self.file_service.get_file(
            user_id=user.id, file_id=file_id,
        )

        return file

    async def list_files(
        self,
        ctx: Context,
        project_id: int | None = None,
        mime_type: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Adapter for list_files tool"""
        user = await get_user_from_auth(ctx)

        result = await self.file_service.list_files(
            user_id=user.id,
            project_id=project_id,
            mime_type=mime_type,
            tags=tags,
        )

        return {"files": result, "total_count": len(result)}

    async def update_file(
        self,
        file_id: int,
        ctx: Context,
        filename: str | None = None,
        description: str | None = None,
        data: str | None = None,
        mime_type: str | None = None,
        tags: list[str] | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
        version: int | None = None,
        expected_version: int | None = None,
    ):
        """Adapter for update_file tool"""
        if version is None:
            version = expected_version
        from app.models.file_models import FileUpdate

        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            filename=filename,
            description=description,
            data=data,
            mime_type=mime_type,
            tags=tags,
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
            version=version,
        )

        file_data = FileUpdate(**updated_dict)

        try:
            write_result = await self.file_service.update_file(
                user_id=user.id,
                file_id=file_id,
                file_data=file_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None
        except ConflictError as exc:
            raise ToolError(f"FILE_VERSION_CONFLICT: {exc}") from None
        except PreconditionFailedError as exc:
            raise ToolError(f"FILE_PRECONDITION_FAILED: {exc}") from None

        return FileWriteResponse(
            **write_result.file.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_file(self, file_id: int, ctx: Context) -> dict:
        """Adapter for delete_file tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.file_service.delete_file(
                user_id=user.id, file_id=file_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = FileDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": file_id}

    async def get_file_memories(self, file_id: int, ctx: Context) -> dict:
        """Adapter for get_file_memories tool"""
        file_id = _coerce_int_id(file_id, "file_id")
        user = await get_user_from_auth(ctx)

        memory_ids, count, memories = await self.file_service.get_file_memories(
            user_id=user.id, file_id=file_id,
        )

        return {
            "memory_ids": memory_ids,
            "count": count,
            "memories": [{"id": mid, "title": title} for mid, title in memories],
        }


def create_file_adapters(file_service, user_service: UserService) -> dict[str, Any]:
    """Create all file tool adapters and return as dict"""
    adapters = FileToolAdapters(file_service, user_service)
    return {
        "create_file": adapters.create_file,
        "get_file": adapters.get_file,
        "list_files": adapters.list_files,
        "update_file": adapters.update_file,
        "delete_file": adapters.delete_file,
        "get_file_memories": adapters.get_file_memories,
    }


# ============================================================================
# Skill Tool Adapters
# ============================================================================


class SkillToolAdapters:
    """Wraps skill service methods as registry-compatible callables"""

    def __init__(self, skill_service, user_service: UserService):
        self.skill_service = skill_service
        self.user_service = user_service

    async def create_skill(
        self,
        name: str,
        description: str,
        content: str,
        ctx: Context,
        license: str | None = None,
        compatibility: str | None = None,
        allowed_tools: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        importance: int = 7,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ):
        """Adapter for create_skill tool"""
        from app.models.skill_models import SkillCreate

        user = await get_user_from_auth(ctx)

        skill_data = SkillCreate(
            name=name,
            description=description,
            content=content,
            license=license,
            compatibility=compatibility,
            allowed_tools=allowed_tools,
            metadata=metadata,
            tags=tags or [],
            importance=importance,
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        try:
            write_result = await self.skill_service.create_skill(
                user_id=user.id, skill_data=skill_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def get_skill(self, skill_id: int, ctx: Context):
        """Adapter for get_skill tool"""
        user = await get_user_from_auth(ctx)

        skill = await self.skill_service.get_skill(
            user_id=user.id, skill_id=skill_id,
        )

        return skill

    async def list_skills(
        self,
        ctx: Context,
        project_id: int | None = None,
        tags: list[str] | None = None,
        importance_threshold: int | None = None,
    ) -> dict:
        """Adapter for list_skills tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.list_skills(
            user_id=user.id,
            project_id=project_id,
            tags=tags,
            importance_threshold=importance_threshold,
        )

        return {"skills": result, "total_count": len(result)}

    async def update_skill(
        self,
        skill_id: int,
        ctx: Context,
        name: str | None = None,
        description: str | None = None,
        content: str | None = None,
        license: str | None = None,
        compatibility: str | None = None,
        allowed_tools: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        importance: int | None = None,
        project_id: int | None = None,
        # Provenance
        source_repo: str | None = None,
        source_files: list[str] | None = None,
        source_url: str | None = None,
        confidence: float | None = None,
        encoding_agent: str | None = None,
        encoding_version: str | None = None,
        agent_id: str | None = None,
        agent_version: str | None = None,
        agent_model: str | None = None,
    ):
        """Adapter for update_skill tool"""
        from app.models.skill_models import SkillUpdate

        user = await get_user_from_auth(ctx)

        updated_dict = filter_none_values(
            name=name,
            description=description,
            content=content,
            license=license,
            compatibility=compatibility,
            allowed_tools=allowed_tools,
            metadata=metadata,
            tags=tags,
            importance=importance,
            project_id=project_id,
            source_repo=source_repo,
            source_files=source_files,
            source_url=source_url,
            confidence=confidence,
            encoding_agent=encoding_agent,
            encoding_version=encoding_version,
            agent_id=agent_id,
            agent_version=agent_version,
            agent_model=agent_model,
        )

        skill_data = SkillUpdate(**updated_dict)

        try:
            write_result = await self.skill_service.update_skill(
                user_id=user.id,
                skill_id=skill_id,
                skill_data=skill_data,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def delete_skill(self, skill_id: int, ctx: Context) -> dict:
        """Adapter for delete_skill tool"""
        user = await get_user_from_auth(ctx)

        try:
            delete_result = await self.skill_service.delete_skill(
                user_id=user.id, skill_id=skill_id,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        response = SkillDeleteResponse(
            success=delete_result.deleted, plugin_warnings=delete_result.plugin_warnings,
        )
        return {**response.model_dump(), "deleted_id": skill_id}

    async def search_skills(
        self,
        query: str,
        ctx: Context,
        k: int = 5,
        project_id: int | None = None,
    ) -> dict:
        """Adapter for search_skills tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.search_skills(
            user_id=user.id,
            query=query,
            k=k,
            project_id=project_id,
        )

        return {
            "skills": result,
            "total_count": len(result),
            "search_query": query,
        }

    async def import_skill(
        self,
        skill_md_content: str,
        ctx: Context,
        project_id: int | None = None,
        importance: int = 7,
    ):
        """Adapter for import_skill tool"""
        user = await get_user_from_auth(ctx)

        try:
            write_result = await self.skill_service.import_skill(
                user_id=user.id,
                skill_md_content=skill_md_content,
                project_id=project_id,
                importance=importance,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

        return SkillWriteResponse(
            **write_result.skill.model_dump(), plugin_warnings=write_result.plugin_warnings,
        )

    async def export_skill(self, skill_id: int, ctx: Context) -> str:
        """Adapter for export_skill tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.export_skill(
            user_id=user.id, skill_id=skill_id,
        )

        return result

    async def link_skill_to_memory(
        self, skill_id: int, memory_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_skill_to_memory tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.link_skill_to_memory(
            user_id=user.id, skill_id=skill_id, memory_id=memory_id,
        )

        return result

    async def unlink_skill_from_memory(
        self, skill_id: int, memory_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_skill_from_memory tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.unlink_skill_from_memory(
            user_id=user.id, skill_id=skill_id, memory_id=memory_id,
        )

        return result

    async def link_skill_to_file(
        self, skill_id: int, file_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_skill_to_file tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.link_skill_to_file(
            user_id=user.id, skill_id=skill_id, file_id=file_id,
        )

        return result

    async def unlink_skill_from_file(
        self, skill_id: int, file_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_skill_from_file tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.unlink_skill_from_file(
            user_id=user.id, skill_id=skill_id, file_id=file_id,
        )

        return result

    async def link_skill_to_code_artifact(
        self, skill_id: int, code_artifact_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_skill_to_code_artifact tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.link_skill_to_code_artifact(
            user_id=user.id, skill_id=skill_id, code_artifact_id=code_artifact_id,
        )

        return result

    async def unlink_skill_from_code_artifact(
        self, skill_id: int, code_artifact_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_skill_from_code_artifact tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.unlink_skill_from_code_artifact(
            user_id=user.id, skill_id=skill_id, code_artifact_id=code_artifact_id,
        )

        return result

    async def link_skill_to_document(
        self, skill_id: int, document_id: int, ctx: Context,
    ) -> dict:
        """Adapter for link_skill_to_document tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.link_skill_to_document(
            user_id=user.id, skill_id=skill_id, document_id=document_id,
        )

        return result

    async def unlink_skill_from_document(
        self, skill_id: int, document_id: int, ctx: Context,
    ) -> dict:
        """Adapter for unlink_skill_from_document tool"""
        user = await get_user_from_auth(ctx)

        result = await self.skill_service.unlink_skill_from_document(
            user_id=user.id, skill_id=skill_id, document_id=document_id,
        )

        return result

    @staticmethod
    def _require_bundle_resource_tools(ctx, kinds: set[str], *, write: bool) -> None:
        from app.routes.mcp.scope_resolver import get_effective_scopes

        permitted, _ = get_effective_scopes(ctx)
        names = {"document": "document", "code_artifact": "code_artifact", "file": "file"}
        prefix = "create_" if write else "get_"
        required = {prefix + names[kind] for kind in kinds}
        missing = required - permitted
        if missing:
            raise PermissionError("Bundle requires permission for: " + ", ".join(sorted(missing)))

    @safe_bundle_validation
    async def import_skill_bundle(
        self, bundle: dict, ctx: Context,
        project_id: int | None = None, importance: int = 7,
    ):
        """Import a new skill package and supporting resources atomically.

        Use import_skill for SKILL.md alone. Activity errors can occur after
        commit; an error response alone does not prove nothing was saved.
        """
        from app.models.skill_bundle_models import SkillBundle

        parsed = SkillBundle.model_validate(bundle)
        self._require_bundle_resource_tools(ctx, {r.kind for r in parsed.resources}, write=True)
        user = await get_user_from_auth(ctx)
        try:
            return await self.skill_service.import_skill_bundle(
                user.id, parsed, project_id=project_id, importance=importance,
            )
        except WritePluginRejectedError as exc:
            raise ToolError(f"WRITE_PLUGIN_REJECTED: {exc}") from None
        except WritePluginUnavailableError as exc:
            raise ToolError(f"WRITE_PLUGIN_UNAVAILABLE: {exc}") from None

    @safe_bundle_validation
    async def export_skill_bundle(
        self, skill_id: int, ctx: Context, members: list[dict] | None = None,
    ):
        """Export portable JSON with current resource contents.

        Omit members for stored membership; an explicit list replaces selection
        for this read only. IDs must be owned and linked; [] selects none.
        Deleted/unlinked stored members fail. Use export_skill for text alone.
        """
        from app.models.skill_bundle_models import SkillBundleMember

        parsed = None if members is None else [SkillBundleMember.model_validate(m) for m in members]
        if parsed is not None:
            self._require_bundle_resource_tools(ctx, {m.kind for m in parsed}, write=False)
        user = await get_user_from_auth(ctx)
        from app.routes.mcp.scope_resolver import get_effective_scopes

        permitted, _ = get_effective_scopes(ctx)
        allowed_kinds = frozenset(k for k in ("document", "code_artifact", "file") if "get_" + k in permitted)
        try:
            bundle = await self.skill_service.export_skill_bundle(user.id, skill_id, parsed, allowed_kinds=allowed_kinds)
        except BundleReadDeniedError as error:
            self._require_bundle_resource_tools(ctx, set(error.kinds), write=False)
            raise
        self._require_bundle_resource_tools(ctx, {r.kind for r in bundle.resources}, write=False)
        return bundle

    async def get_skill_links(self, skill_id: int, ctx: Context) -> dict:
        """Adapter for get_skill_links tool"""
        user = await get_user_from_auth(ctx)

        links = await self.skill_service.get_skill_links(
            user_id=user.id, skill_id=skill_id,
        )

        return {
            "memory_ids": links.memory_ids,
            "file_ids": links.file_ids,
            "code_artifact_ids": links.code_artifact_ids,
            "document_ids": links.document_ids,
            "total_count": (
                len(links.memory_ids) + len(links.file_ids)
                + len(links.code_artifact_ids) + len(links.document_ids)
            ),
        }


def create_skill_adapters(skill_service, user_service: UserService) -> dict[str, Any]:
    """Create all skill tool adapters and return as dict"""
    adapters = SkillToolAdapters(skill_service, user_service)
    return {
        "create_skill": adapters.create_skill,
        "get_skill": adapters.get_skill,
        "list_skills": adapters.list_skills,
        "update_skill": adapters.update_skill,
        "delete_skill": adapters.delete_skill,
        "search_skills": adapters.search_skills,
        "import_skill": adapters.import_skill,
        "import_skill_bundle": adapters.import_skill_bundle,
        "export_skill_bundle": adapters.export_skill_bundle,
        "export_skill": adapters.export_skill,
        "link_skill_to_memory": adapters.link_skill_to_memory,
        "unlink_skill_from_memory": adapters.unlink_skill_from_memory,
        "link_skill_to_file": adapters.link_skill_to_file,
        "unlink_skill_from_file": adapters.unlink_skill_from_file,
        "link_skill_to_code_artifact": adapters.link_skill_to_code_artifact,
        "unlink_skill_from_code_artifact": adapters.unlink_skill_from_code_artifact,
        "link_skill_to_document": adapters.link_skill_to_document,
        "unlink_skill_from_document": adapters.unlink_skill_from_document,
        "get_skill_links": adapters.get_skill_links,
    }

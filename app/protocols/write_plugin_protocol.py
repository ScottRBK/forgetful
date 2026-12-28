"""One administrator registration with explicit per-phase, per-operation handlers."""

import inspect
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol, get_args

from app.models.write_plugin_models import (
    CodeArtifactDeletedRequest,
    CodeArtifactOperation,
    CodeArtifactSavedRequest,
    CodeArtifactWriteRequest,
    CriterionDeletedRequest,
    CriterionSavedRequest,
    DependencyAddedRequest,
    DependencyRemovedRequest,
    DocumentDeletedRequest,
    DocumentOperation,
    DocumentSavedRequest,
    DocumentWriteRequest,
    EntityDeletedRequest,
    EntityOperation,
    EntityRelationshipDeletedRequest,
    EntityRelationshipOperation,
    EntityRelationshipSavedRequest,
    EntityRelationshipWriteRequest,
    EntitySavedRequest,
    EntityWriteRequest,
    FileDeletedRequest,
    FileOperation,
    FileSavedRequest,
    FileWriteRequest,
    MemoryLifecycleRequest,
    MemoryLinkOperation,
    MemoryLinkRequest,
    MemoryLinkSavedRequest,
    MemoryOperation,
    MemorySavedRequest,
    MemoryWriteRequest,
    PluginWarning,
    SkillDeletedRequest,
    SkillOperation,
    SkillSavedRequest,
    SkillWriteRequest,
    TaskDeletedRequest,
    TaskOperation,
    TaskSavedRequest,
    TaskWriteRequest,
    WriteDecision,
)


class BeforeSave(Protocol):
    async def __call__(self, request: MemoryWriteRequest | MemoryLifecycleRequest) -> WriteDecision:
        ...


class AfterSave(Protocol):
    async def __call__(self, request: MemorySavedRequest) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class MemoryPlugin:
    before_save: Mapping[MemoryOperation, BeforeSave] = field(default_factory=dict)
    after_save: Mapping[MemoryOperation, AfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(MemoryOperation):
                    raise ValueError(f"{phase} contains an unsupported memory operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            # Freeze a copy: changing the administrator's original dict cannot alter dispatch.
            object.__setattr__(self, phase, MappingProxyType(handlers))


class EntityBeforeSave(Protocol):
    async def __call__(self, request: EntityWriteRequest) -> WriteDecision:
        ...


class EntityAfterSave(Protocol):
    async def __call__(
        self, request: EntitySavedRequest | EntityDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class EntityPlugin:
    before_save: Mapping[EntityOperation, EntityBeforeSave] = field(default_factory=dict)
    after_save: Mapping[EntityOperation, EntityAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(EntityOperation):
                    raise ValueError(f"{phase} contains an unsupported entity operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class DocumentBeforeSave(Protocol):
    async def __call__(self, request: DocumentWriteRequest) -> WriteDecision:
        ...


class DocumentAfterSave(Protocol):
    async def __call__(
        self, request: DocumentSavedRequest | DocumentDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class DocumentPlugin:
    before_save: Mapping[DocumentOperation, DocumentBeforeSave] = field(default_factory=dict)
    after_save: Mapping[DocumentOperation, DocumentAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(DocumentOperation):
                    raise ValueError(f"{phase} contains an unsupported document operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class EntityRelationshipBeforeSave(Protocol):
    async def __call__(self, request: EntityRelationshipWriteRequest) -> WriteDecision:
        ...


class EntityRelationshipAfterSave(Protocol):
    async def __call__(
        self, request: EntityRelationshipSavedRequest | EntityRelationshipDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class EntityRelationshipPlugin:
    before_save: Mapping[EntityRelationshipOperation, EntityRelationshipBeforeSave] = field(
        default_factory=dict,
    )
    after_save: Mapping[EntityRelationshipOperation, EntityRelationshipAfterSave] = field(
        default_factory=dict,
    )

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(EntityRelationshipOperation):
                    raise ValueError(
                        f"{phase} contains an unsupported entity-relationship operation",
                    )
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class MemoryLinkBeforeSave(Protocol):
    async def __call__(self, request: MemoryLinkRequest) -> WriteDecision:
        ...


class MemoryLinkAfterSave(Protocol):
    async def __call__(self, request: MemoryLinkSavedRequest) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class MemoryLinkPlugin:
    before_save: Mapping[MemoryLinkOperation, MemoryLinkBeforeSave] = field(default_factory=dict)
    after_save: Mapping[MemoryLinkOperation, MemoryLinkAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(MemoryLinkOperation):
                    raise ValueError(f"{phase} contains an unsupported memory-link operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class CodeArtifactBeforeSave(Protocol):
    async def __call__(self, request: CodeArtifactWriteRequest) -> WriteDecision:
        ...


class CodeArtifactAfterSave(Protocol):
    async def __call__(
        self, request: CodeArtifactSavedRequest | CodeArtifactDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class CodeArtifactPlugin:
    """One administrator registration for code artifact create, update and delete."""

    before_save: Mapping[CodeArtifactOperation, CodeArtifactBeforeSave] = field(
        default_factory=dict,
    )
    after_save: Mapping[CodeArtifactOperation, CodeArtifactAfterSave] = field(
        default_factory=dict,
    )

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(CodeArtifactOperation):
                    raise ValueError(
                        f"{phase} contains an unsupported code artifact operation",
                    )
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class FileBeforeSave(Protocol):
    async def __call__(self, request: FileWriteRequest) -> WriteDecision:
        ...


class FileAfterSave(Protocol):
    async def __call__(
        self, request: FileSavedRequest | FileDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class FilePlugin:
    """One administrator registration for file create, update and delete."""

    before_save: Mapping[FileOperation, FileBeforeSave] = field(default_factory=dict)
    after_save: Mapping[FileOperation, FileAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(FileOperation):
                    raise ValueError(f"{phase} contains an unsupported file operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class SkillBeforeSave(Protocol):
    async def __call__(self, request: SkillWriteRequest) -> WriteDecision:
        ...


class SkillAfterSave(Protocol):
    async def __call__(
        self, request: SkillSavedRequest | SkillDeletedRequest,
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class SkillPlugin:
    """One administrator registration for skill create, update and delete."""

    before_save: Mapping[SkillOperation, SkillBeforeSave] = field(default_factory=dict)
    after_save: Mapping[SkillOperation, SkillAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(SkillOperation):
                    raise ValueError(f"{phase} contains an unsupported skill operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))


class TaskBeforeSave(Protocol):
    async def __call__(self, request: TaskWriteRequest) -> WriteDecision:
        ...


class TaskAfterSave(Protocol):
    async def __call__(
        self,
        request: (
            TaskSavedRequest | TaskDeletedRequest | CriterionSavedRequest
            | CriterionDeletedRequest | DependencyAddedRequest | DependencyRemovedRequest
        ),
    ) -> PluginWarning | None:
        ...


@dataclass(frozen=True)
class TaskPlugin:
    """One administrator registration for the hooked task write paths."""

    before_save: Mapping[TaskOperation, TaskBeforeSave] = field(default_factory=dict)
    after_save: Mapping[TaskOperation, TaskAfterSave] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for phase in ("before_save", "after_save"):
            handlers = getattr(self, phase)
            if not isinstance(handlers, Mapping):
                raise ValueError(f"{phase} must be an operation-to-handler mapping")
            handlers = dict(handlers)
            for operation, handler in handlers.items():
                if operation not in get_args(TaskOperation):
                    raise ValueError(f"{phase} contains an unsupported task operation")
                if not inspect.iscoroutinefunction(handler):
                    raise ValueError(f"{phase} handlers must be async functions")
                try:
                    inspect.signature(handler).bind(object())
                except (TypeError, ValueError):
                    raise ValueError(f"{phase} handlers must accept one context argument") from None
            object.__setattr__(self, phase, MappingProxyType(handlers))

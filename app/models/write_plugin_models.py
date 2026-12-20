"""Detached contexts and results for trusted Memory, Entity, Document, Code Artifact,
File, Skill, and Task write plugins."""

from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    EntityUpdate,
)
from app.models.file_models import File, FileCreate, FileUpdate
from app.models.memory_models import Memory, MemoryCreate, MemorySummary, MemoryUpdate
from app.models.plan_models import (
    Criterion,
    CriterionCreate,
    CriterionUpdate,
    Task,
    TaskCreate,
    TaskDependency,
    TaskDependencyCreate,
    TaskState,
    TaskUpdate,
)
from app.models.skill_models import Skill, SkillCreate, SkillUpdate

MemoryOperation = Literal["create", "update", "obsolete", "restore"]


class MemoryWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create from update."""

    operation: Literal["create", "update"]
    user_id: UUID
    submitted: MemoryCreate | MemoryUpdate
    previous: Memory | None
    proposed: MemoryCreate


class MemoryLifecycleSubmission(BaseModel):
    """Parsed lifecycle input; restore supplies only the memory ID."""

    memory_id: int
    reason: str | None = None
    superseded_by: int | None = None


class MemoryLifecycleState(BaseModel):
    """Proposed lifecycle fields. Persistence assigns the obsolescence timestamp."""

    is_obsolete: bool
    obsolete_reason: str | None
    superseded_by: int | None


class MemoryLifecycleRequest(BaseModel):
    operation: Literal["obsolete", "restore"]
    user_id: UUID
    submitted: MemoryLifecycleSubmission
    previous: Memory
    proposed: MemoryLifecycleState


class WriteDecision(BaseModel):
    """A client-safe decision. No replacement payload or persistence capability."""

    model_config = ConfigDict(extra="forbid", revalidate_instances="always")

    outcome: Literal["allow", "warn", "reject"]
    message: str | None = None
    code: str | None = None

    @model_validator(mode="after")
    def require_message(self) -> Self:
        if self.outcome != "allow" and (not self.message or not self.message.strip()):
            raise ValueError("warn and reject decisions require a nonblank message")
        return self


class PluginWarning(BaseModel):
    """Advisory result: a saved write cannot be rejected."""

    model_config = ConfigDict(extra="forbid", revalidate_instances="always")

    outcome: Literal["warn"] = "warn"
    message: str
    code: str | None = None

    @model_validator(mode="after")
    def require_message(self) -> Self:
        if not self.message.strip():
            raise ValueError("warnings require a nonblank message")
        return self


class MemorySavedRequest(BaseModel):
    """Persisted snapshots; similarity is unavailable except on auto-linked creates."""

    operation: MemoryOperation
    user_id: UUID
    previous: Memory | None
    saved: Memory
    similar_memories: list[MemorySummary] | None = None


class MemoryCreateResult(BaseModel):
    memory: Memory
    similar_memories: list[MemorySummary] = Field(default_factory=list)
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)
    link_outcomes: list["MemoryLinkOutcome"] | None = None


class MemoryUpdateResult(BaseModel):
    memory: Memory | None
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class MemoryLifecycleResult(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


EntityOperation = Literal["create", "update", "delete"]


class EntityDeleteSubmission(BaseModel):
    entity_id: int


class EntityWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create, update, and delete."""

    operation: EntityOperation
    user_id: UUID
    submitted: EntityCreate | EntityUpdate | EntityDeleteSubmission
    previous: Entity | None
    proposed: EntityCreate | None


class EntitySavedRequest(BaseModel):
    operation: Literal["create", "update"]
    user_id: UUID
    saved: Entity
    previous: Entity | None


class EntityDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_entity_id: int
    previous: Entity


class EntityWriteResult(BaseModel):
    entity: Entity
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class EntityDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


DocumentOperation = Literal["create", "update", "delete"]


class DocumentDeleteSubmission(BaseModel):
    document_id: int


class DocumentWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create, update, and delete."""

    operation: DocumentOperation
    user_id: UUID
    submitted: DocumentCreate | DocumentUpdate | DocumentDeleteSubmission
    previous: Document | None
    proposed: DocumentCreate | None


class DocumentSavedRequest(BaseModel):
    operation: Literal["create", "update"]
    user_id: UUID
    saved: Document
    previous: Document | None


class DocumentDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_document_id: int
    previous: Document


class DocumentWriteResult(BaseModel):
    document: Document
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class DocumentDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


CodeArtifactOperation = Literal["create", "update", "delete"]


class CodeArtifactDeleteSubmission(BaseModel):
    artifact_id: int


class CodeArtifactWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create, update, and delete."""

    operation: CodeArtifactOperation
    user_id: UUID
    submitted: CodeArtifactCreate | CodeArtifactUpdate | CodeArtifactDeleteSubmission
    previous: CodeArtifact | None
    proposed: CodeArtifactCreate | None


class CodeArtifactSavedRequest(BaseModel):
    operation: Literal["create", "update"]
    user_id: UUID
    saved: CodeArtifact
    previous: CodeArtifact | None


class CodeArtifactDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_artifact_id: int
    previous: CodeArtifact


class CodeArtifactWriteResult(BaseModel):
    artifact: CodeArtifact
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class CodeArtifactDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


FileOperation = Literal["create", "update", "delete"]


class FileDeleteSubmission(BaseModel):
    file_id: int


class FileWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create, update, and delete."""

    operation: FileOperation
    user_id: UUID
    submitted: FileCreate | FileUpdate | FileDeleteSubmission
    previous: File | None
    proposed: FileCreate | None


class FileSavedRequest(BaseModel):
    operation: Literal["create", "update"]
    user_id: UUID
    saved: File
    previous: File | None


class FileDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_file_id: int
    previous: File


class FileWriteResult(BaseModel):
    file: File
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class FileDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


SkillOperation = Literal["create", "update", "delete"]


class SkillDeleteSubmission(BaseModel):
    skill_id: int


class SkillWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes create, update, and delete."""

    operation: SkillOperation
    user_id: UUID
    submitted: SkillCreate | SkillUpdate | SkillDeleteSubmission
    previous: Skill | None
    proposed: SkillCreate | None


class SkillSavedRequest(BaseModel):
    operation: Literal["create", "update"]
    user_id: UUID
    saved: Skill
    previous: Skill | None


class SkillDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_skill_id: int
    previous: Skill


class SkillWriteResult(BaseModel):
    skill: Skill
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class SkillDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


TaskOperation = Literal[
    "create",
    "update",
    "transition",
    "claim",
    "delete",
    "criterion_add",
    "criterion_update",
    "criterion_delete",
    "dependency_add",
    "dependency_remove",
]


class TaskDeleteSubmission(BaseModel):
    task_id: int


class TaskTransitionSubmission(BaseModel):
    """A state change, which TaskUpdate deliberately cannot express."""

    task_id: int
    state: TaskState
    expected_version: int


class TaskClaimSubmission(BaseModel):
    """A claim: assign an agent and move to doing in one version-checked write."""

    task_id: int
    agent_id: str
    expected_version: int


class CriterionAddSubmission(BaseModel):
    """A new acceptance criterion, with the task it belongs to."""

    task_id: int
    criterion: CriterionCreate


class CriterionUpdateSubmission(BaseModel):
    """A criterion patch; the identity travels with it because the route is id-scoped."""

    criterion_id: int
    criterion: CriterionUpdate


class CriterionDeleteSubmission(BaseModel):
    criterion_id: int


class DependencyRemoveSubmission(BaseModel):
    """An edge identified by both endpoints; the row id is not part of the API."""

    task_id: int
    depends_on_task_id: int


class TaskWriteRequest(BaseModel):
    """Detached domain snapshots; operation distinguishes every hooked write.

    ``proposed`` is a ``TaskCreate`` for metadata writes and a full ``Task`` for a state
    transition or claim. A state change cannot be represented as a ``TaskCreate`` because
    that model has no state field, so those operations carry the complete post-write task
    instead. Criterion and dependency operations carry the criterion or edge they change,
    because they alter what completing the task requires without rewriting the task row.
    ``proposed`` is ``None`` on delete, and on a dependency removal.
    """

    operation: TaskOperation
    user_id: UUID
    submitted: (
        TaskCreate | TaskUpdate | TaskTransitionSubmission | TaskClaimSubmission
        | TaskDeleteSubmission | CriterionAddSubmission | CriterionUpdateSubmission
        | CriterionDeleteSubmission | TaskDependencyCreate | DependencyRemoveSubmission
    )
    previous: Task | Criterion | TaskDependency | None
    proposed: TaskCreate | Task | CriterionCreate | Criterion | TaskDependencyCreate | None


class TaskSavedRequest(BaseModel):
    operation: Literal["create", "update", "transition", "claim"]
    user_id: UUID
    saved: Task
    previous: Task | None


class TaskDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_task_id: int
    previous: Task


class CriterionSavedRequest(BaseModel):
    """A stored criterion, after an add or an update."""

    operation: Literal["criterion_add", "criterion_update"]
    user_id: UUID
    task_id: int
    saved: Criterion
    previous: Criterion | None


class CriterionDeletedRequest(BaseModel):
    operation: Literal["criterion_delete"] = "criterion_delete"
    user_id: UUID
    deleted_criterion_id: int
    previous: Criterion


class DependencyAddedRequest(BaseModel):
    """A stored dependency edge."""

    operation: Literal["dependency_add"] = "dependency_add"
    user_id: UUID
    saved: TaskDependency


class DependencyRemovedRequest(BaseModel):
    """A removed edge; the prior snapshot carries both endpoints and the row id."""

    operation: Literal["dependency_remove"] = "dependency_remove"
    user_id: UUID
    previous: TaskDependency


class TaskWriteResult(BaseModel):
    task: Task
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class CriterionWriteResult(BaseModel):
    criterion: Criterion
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class CriterionDeleteResult(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class DependencyWriteResult(BaseModel):
    dependency: TaskDependency
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class DependencyDeleteResult(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


EntityRelationshipOperation = Literal["create", "update", "delete"]


class EntityRelationshipDeleteSubmission(BaseModel):
    relationship_id: int


class EntityRelationshipWriteRequest(BaseModel):
    """Detached snapshots of the relationship and its owned source/target entities."""

    operation: EntityRelationshipOperation
    user_id: UUID
    submitted: (
        EntityRelationshipCreate | EntityRelationshipUpdate | EntityRelationshipDeleteSubmission
    )
    previous: EntityRelationship | None
    proposed: EntityRelationshipCreate | None
    source: Entity
    target: Entity


class EntityRelationshipSavedRequest(BaseModel):
    """Confirmed relationship; endpoint snapshots are read before persistence."""

    operation: Literal["create", "update"]
    user_id: UUID
    saved: EntityRelationship
    previous: EntityRelationship | None
    source: Entity
    target: Entity


class EntityRelationshipDeletedRequest(BaseModel):
    operation: Literal["delete"] = "delete"
    user_id: UUID
    deleted_relationship_id: int
    previous: EntityRelationship
    source: Entity
    target: Entity


class EntityRelationshipWriteResult(BaseModel):
    relationship: EntityRelationship
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


class EntityRelationshipDeleteResult(BaseModel):
    deleted: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)


MemoryLinkOperation = Literal["link", "unlink"]


class MemoryLinkOutcome(BaseModel):
    target_id: int
    status: Literal["created", "rejected", "skipped", "removed", "noop"]


class MemoryLinkRequest(BaseModel):
    operation: MemoryLinkOperation
    user_id: UUID
    origin: Literal["manual", "automatic"]
    source: Memory
    target: Memory


class MemoryLinkSavedRequest(BaseModel):
    """Detached preflight snapshots and confirmed outcomes, not an atomic DB view."""
    operation: MemoryLinkOperation
    user_id: UUID
    origin: Literal["manual", "automatic"]
    pairs: list[MemoryLinkRequest]
    outcomes: list[MemoryLinkOutcome]


class MemoryLinkResult(BaseModel):
    operation: MemoryLinkOperation
    outcomes: list[MemoryLinkOutcome] = Field(default_factory=list)
    plugin_warnings: list[PluginWarning] = Field(default_factory=list)

    @property
    def created_ids(self) -> list[int]:
        return [item.target_id for item in self.outcomes if item.status == "created"]

    @property
    def all_removed(self) -> bool:
        return bool(self.outcomes) and all(item.status == "removed" for item in self.outcomes)

    def response_fields(self) -> dict:
        fields = {"link_outcomes": [item.model_dump(mode="json") for item in self.outcomes]}
        if self.plugin_warnings:
            fields["plugin_warnings"] = [item.model_dump(mode="json") for item in self.plugin_warnings]
        return fields


MemoryCreateResult.model_rebuild()

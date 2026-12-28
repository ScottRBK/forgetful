"""Write-only response extensions; stored/read memories never carry plugin warnings."""

from pydantic import BaseModel, Field

from app.models.code_artifact_models import CodeArtifact
from app.models.document_models import Document
from app.models.entity_models import Entity, EntityRelationship
from app.models.file_models import File
from app.models.memory_models import Memory, MemoryCreateResponse
from app.models.skill_models import Skill
from app.models.write_plugin_models import MemoryLinkOutcome, PluginWarning


class MemoryCreateWriteResponse(MemoryCreateResponse):
    link_outcomes: list[MemoryLinkOutcome] | None = Field(default=None, exclude_if=lambda v: v is None)
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class MemoryUpdateResponse(Memory):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class MemoryLifecycleResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class EntityWriteResponse(Entity):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class EntityRelationshipWriteResponse(EntityRelationship):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class EntityDeleteResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class DocumentWriteResponse(Document):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class DocumentDeleteResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class CodeArtifactWriteResponse(CodeArtifact):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class CodeArtifactDeleteResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class FileWriteResponse(File):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class FileDeleteResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class SkillWriteResponse(Skill):
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)


class SkillDeleteResponse(BaseModel):
    success: bool
    plugin_warnings: list[PluginWarning] = Field(default_factory=list, exclude_if=lambda v: not v)

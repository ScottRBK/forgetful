"""Startup-only loading of trusted administrator Python; no sandbox or file uploads."""

import importlib

from app.config.settings import Settings
from app.protocols.write_plugin_protocol import (
    CodeArtifactPlugin,
    DocumentPlugin,
    EntityPlugin,
    EntityRelationshipPlugin,
    FilePlugin,
    MemoryLinkPlugin,
    MemoryPlugin,
    SkillPlugin,
    TaskPlugin,
)


def load_write_plugin(config: Settings) -> MemoryPlugin | None:
    reference = config.MEMORY_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("MEMORY_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"MEMORY_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"MEMORY_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, MemoryPlugin):
        raise ValueError("MEMORY_WRITE_PLUGIN must reference a MemoryPlugin registration")
    return plugin


def load_entity_plugin(config: Settings) -> EntityPlugin | None:
    reference = config.ENTITY_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("ENTITY_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"ENTITY_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"ENTITY_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, EntityPlugin):
        raise ValueError("ENTITY_WRITE_PLUGIN must reference an EntityPlugin registration")
    return plugin


def load_document_plugin(config: Settings) -> DocumentPlugin | None:
    reference = config.DOCUMENT_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("DOCUMENT_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"DOCUMENT_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"DOCUMENT_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, DocumentPlugin):
        raise ValueError("DOCUMENT_WRITE_PLUGIN must reference a DocumentPlugin registration")
    return plugin


def load_memory_link_plugin(config: Settings) -> MemoryLinkPlugin | None:
    reference = config.MEMORY_LINK_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("MEMORY_LINK_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"MEMORY_LINK_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"MEMORY_LINK_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, MemoryLinkPlugin):
        raise ValueError("MEMORY_LINK_PLUGIN must reference a MemoryLinkPlugin registration")
    return plugin


def load_entity_relationship_plugin(config: Settings) -> EntityRelationshipPlugin | None:
    reference = config.ENTITY_RELATIONSHIP_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError(
            "ENTITY_RELATIONSHIP_PLUGIN must be an importable module:object reference",
        )
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"ENTITY_RELATIONSHIP_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"ENTITY_RELATIONSHIP_PLUGIN attribute lookup failed for {reference}: "
            f"{type(exc).__name__}",
        ) from None
    if not isinstance(plugin, EntityRelationshipPlugin):
        raise ValueError(
            "ENTITY_RELATIONSHIP_PLUGIN must reference an EntityRelationshipPlugin registration",
        )
    return plugin


def load_code_artifact_plugin(config: Settings) -> CodeArtifactPlugin | None:
    reference = config.CODE_ARTIFACT_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError(
            "CODE_ARTIFACT_WRITE_PLUGIN must be an importable module:object reference",
        )
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"CODE_ARTIFACT_WRITE_PLUGIN import failed for {module_name}: "
            f"{type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            "CODE_ARTIFACT_WRITE_PLUGIN attribute lookup failed for "
            f"{reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, CodeArtifactPlugin):
        raise ValueError(
            "CODE_ARTIFACT_WRITE_PLUGIN must reference a CodeArtifactPlugin registration",
        )
    return plugin


def load_file_plugin(config: Settings) -> FilePlugin | None:
    reference = config.FILE_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("FILE_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"FILE_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"FILE_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, FilePlugin):
        raise ValueError("FILE_WRITE_PLUGIN must reference a FilePlugin registration")
    return plugin


def load_skill_plugin(config: Settings) -> SkillPlugin | None:
    reference = config.SKILL_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("SKILL_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"SKILL_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"SKILL_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, SkillPlugin):
        raise ValueError("SKILL_WRITE_PLUGIN must reference a SkillPlugin registration")
    return plugin


def load_task_plugin(config: Settings) -> TaskPlugin | None:
    reference = config.TASK_WRITE_PLUGIN.strip()
    if not reference:
        return None
    module_name, separator, object_name = reference.partition(":")
    if (not separator or not object_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("TASK_WRITE_PLUGIN must be an importable module:object reference")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ValueError(
            f"TASK_WRITE_PLUGIN import failed for {module_name}: {type(exc).__name__}",
        ) from None
    try:
        plugin = getattr(module, object_name)
    except Exception as exc:
        raise ValueError(
            f"TASK_WRITE_PLUGIN attribute lookup failed for {reference}: {type(exc).__name__}",
        ) from None
    if not isinstance(plugin, TaskPlugin):
        raise ValueError("TASK_WRITE_PLUGIN must reference a TaskPlugin registration")
    return plugin

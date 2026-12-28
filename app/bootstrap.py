"""Composition root for the Forgetful runtime.

Extracted from main.lifespan() (docs/dev/cli_plan.md phase 1) so every front door —
MCP server, REST API, and CLI — builds the identical adapter/repo/service/registry
stack from one place. Heavy imports stay inside functions to keep module import cheap.
"""
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from app.config.logging_config import logging
from app.config.settings import settings
from app.routes.mcp.tool_metadata_registry import register_all_tools_metadata
from app.routes.mcp.tool_registry import ToolRegistry

logger = logging.getLogger(__name__)


def create_backup_service(database_type: str | None = None):
    """Wire the backup workflow to the configured database implementation."""
    from app.repositories.backup_adapter import DatabaseBackupAdapter
    from app.services.backup_service import BackupService

    return BackupService(DatabaseBackupAdapter(database_type))


def get_embedding_adapter():
    """Create embedding adapter based on settings."""
    from app.repositories.embeddings.embedding_adapter import (
        AzureOpenAIAdapter,
        FastEmbeddingAdapter,
        GoogleEmbeddingsAdapter,
        OllamaEmbeddingsAdapter,
        OpenAIEmbeddingsAdapter,
    )

    if settings.EMBEDDING_PROVIDER == "Azure":
        return AzureOpenAIAdapter(max_concurrency=settings.EMBEDDING_MAX_CONCURRENCY)
    if settings.EMBEDDING_PROVIDER == "Google":
        return GoogleEmbeddingsAdapter()
    if settings.EMBEDDING_PROVIDER == "OpenAI":
        return OpenAIEmbeddingsAdapter(max_concurrency=settings.EMBEDDING_MAX_CONCURRENCY)
    if settings.EMBEDDING_PROVIDER == "Ollama":
        return OllamaEmbeddingsAdapter()
    return FastEmbeddingAdapter(
        providers=settings.embedding_onnx_providers,
        max_concurrency=settings.EMBEDDING_MAX_CONCURRENCY,
    )


def get_reranker_adapter():
    """Create reranker adapter if enabled."""
    if not settings.RERANKING_ENABLED:
        return None
    if settings.RERANKING_PROVIDER == "HTTP":
        from app.repositories.embeddings.reranker_adapter import HttpRerankAdapter
        return HttpRerankAdapter()
    # Default: FastEmbed
    from app.repositories.embeddings.reranker_adapter import (
        FastEmbedCrossEncoderAdapter,
    )
    return FastEmbedCrossEncoderAdapter(
        threads=settings.RERANKING_THREADS,
        workers=settings.RERANKING_WORKERS,
        providers=settings.reranking_onnx_providers,
        cache_dir=settings.FASTEMBED_CACHE_DIR,
    )


def check_first_run_models():
    """Log message on first run when models need to be downloaded."""
    cache_dir = Path(settings.FASTEMBED_CACHE_DIR)
    if not cache_dir.exists() or not any(cache_dir.iterdir()):
        if settings.FASTEMBED_LOCAL_FILES_ONLY:
            logger.info(
                "FastEmbed local-files-only mode enabled - models must already exist in cache",
                extra={"cache_dir": settings.FASTEMBED_CACHE_DIR},
            )
            return
        logger.info("First run detected - downloading embedding models. This may take a minute...")


def create_db_adapter():
    """Create database adapter based on settings."""
    if settings.DATABASE == "Postgres":
        from app.repositories.postgres.postgres_adapter import PostgresDatabaseAdapter
        return PostgresDatabaseAdapter()
    if settings.DATABASE == "SQLite":
        from app.repositories.sqlite.sqlite_adapter import SqliteDatabaseAdapter
        return SqliteDatabaseAdapter()
    raise ValueError(f"Unsupported DATABASE setting: {settings.DATABASE}. Must be 'Postgres' or 'SQLite'")


def create_repositories(db_adapter, embeddings_adapter, reranker_adapter):
    """Create all repositories based on database setting."""
    if settings.DATABASE == "Postgres":
        from app.repositories.postgres.activity_repository import (
            PostgresActivityRepository,
        )
        from app.repositories.postgres.code_artifact_repository import (
            PostgresCodeArtifactRepository,
        )
        from app.repositories.postgres.document_repository import (
            PostgresDocumentRepository,
        )
        from app.repositories.postgres.entity_repository import PostgresEntityRepository
        from app.repositories.postgres.memory_repository import PostgresMemoryRepository
        from app.repositories.postgres.project_repository import (
            PostgresProjectRepository,
        )
        from app.repositories.postgres.user_repository import PostgresUserRepository

        repos = {
            "user": PostgresUserRepository(db_adapter=db_adapter),
            "memory": PostgresMemoryRepository(
                db_adapter=db_adapter,
                embedding_adapter=embeddings_adapter,
                rerank_adapter=reranker_adapter,
            ),
            "project": PostgresProjectRepository(db_adapter=db_adapter),
            "code_artifact": PostgresCodeArtifactRepository(db_adapter=db_adapter),
            "document": PostgresDocumentRepository(db_adapter=db_adapter),
            "entity": PostgresEntityRepository(db_adapter=db_adapter),
            "activity": PostgresActivityRepository(db_adapter=db_adapter),
        }

        if settings.SESSIONS_ENABLED:
            from app.repositories.postgres import postgres_tables
            from app.repositories.session_repository import SqlSessionRepository
            repos["session"] = SqlSessionRepository(db_adapter, postgres_tables, sqlite=False)

        if settings.FILES_ENABLED:
            from app.repositories.postgres.file_repository import PostgresFileRepository
            repos["file"] = PostgresFileRepository(db_adapter=db_adapter)

        if settings.SKILLS_ENABLED:
            from app.repositories.postgres.skill_repository import (
                PostgresSkillRepository,
            )
            repos["skill"] = PostgresSkillRepository(
                db_adapter=db_adapter,
                embedding_adapter=embeddings_adapter,
                rerank_adapter=reranker_adapter,
            )

        if settings.PLANNING_ENABLED:
            from app.repositories.postgres.plan_repository import PostgresPlanRepository
            from app.repositories.postgres.task_repository import PostgresTaskRepository
            repos["plan"] = PostgresPlanRepository(db_adapter=db_adapter)
            repos["task"] = PostgresTaskRepository(db_adapter=db_adapter)

        return repos
    if settings.DATABASE == "SQLite":
        from app.repositories.sqlite.activity_repository import SqliteActivityRepository
        from app.repositories.sqlite.code_artifact_repository import (
            SqliteCodeArtifactRepository,
        )
        from app.repositories.sqlite.document_repository import SqliteDocumentRepository
        from app.repositories.sqlite.entity_repository import SqliteEntityRepository
        from app.repositories.sqlite.memory_repository import SqliteMemoryRepository
        from app.repositories.sqlite.project_repository import SqliteProjectRepository
        from app.repositories.sqlite.user_repository import SqliteUserRepository

        repos = {
            "user": SqliteUserRepository(db_adapter=db_adapter),
            "memory": SqliteMemoryRepository(
                db_adapter=db_adapter,
                embedding_adapter=embeddings_adapter,
                rerank_adapter=reranker_adapter,
            ),
            "project": SqliteProjectRepository(db_adapter=db_adapter),
            "code_artifact": SqliteCodeArtifactRepository(db_adapter=db_adapter),
            "document": SqliteDocumentRepository(db_adapter=db_adapter),
            "entity": SqliteEntityRepository(db_adapter=db_adapter),
            "activity": SqliteActivityRepository(db_adapter=db_adapter),
        }

        if settings.SESSIONS_ENABLED:
            from app.repositories.session_repository import SqlSessionRepository
            from app.repositories.sqlite import sqlite_tables
            repos["session"] = SqlSessionRepository(db_adapter, sqlite_tables, sqlite=True)

        if settings.FILES_ENABLED:
            from app.repositories.sqlite.file_repository import SqliteFileRepository
            repos["file"] = SqliteFileRepository(db_adapter=db_adapter)

        if settings.SKILLS_ENABLED:
            from app.repositories.sqlite.skill_repository import SqliteSkillRepository
            repos["skill"] = SqliteSkillRepository(
                db_adapter=db_adapter,
                embedding_adapter=embeddings_adapter,
                rerank_adapter=reranker_adapter,
            )

        if settings.PLANNING_ENABLED:
            from app.repositories.sqlite.plan_repository import SqlitePlanRepository
            from app.repositories.sqlite.task_repository import SqliteTaskRepository
            repos["plan"] = SqlitePlanRepository(db_adapter=db_adapter)
            repos["task"] = SqliteTaskRepository(db_adapter=db_adapter)

        return repos
    raise ValueError(f"Unsupported DATABASE setting: {settings.DATABASE}. Must be 'Postgres' or 'SQLite'")


@dataclass
class Services:
    """Service layer instances; feature-flagged services are None when disabled."""

    user: Any
    memory: Any
    project: Any
    code_artifact: Any
    document: Any
    entity: Any
    graph: Any
    activity: Any
    re_embedding: Any
    session: Any | None = None
    file: Any | None = None
    skill: Any | None = None
    plan: Any | None = None
    task: Any | None = None


@dataclass
class Runtime:
    """Everything a front door needs to execute tools against the registry."""

    db_adapter: Any
    repos: dict[str, Any]
    services: Services
    registry: ToolRegistry
    permitted_tools: set[str]
    instance_scopes: frozenset[str]
    event_bus: Any | None
    embedding_adapter: Any | None = None


async def build_runtime() -> Runtime:
    """Build the full runtime stack: adapters -> repos -> services -> registry -> scopes."""
    from app.config.plan_plugin import load_plan_plugin
    from app.config.write_plugin import (
        load_code_artifact_plugin,
        load_document_plugin,
        load_entity_plugin,
        load_entity_relationship_plugin,
        load_file_plugin,
        load_memory_link_plugin,
        load_skill_plugin,
        load_task_plugin,
        load_write_plugin,
    )
    from app.services.code_artifact_write_plugin_service import (
        CodeArtifactWritePluginService,
    )
    from app.services.document_write_plugin_service import DocumentWritePluginService
    from app.services.entity_relationship_plugin_service import (
        EntityRelationshipPluginService,
    )
    from app.services.entity_write_plugin_service import EntityWritePluginService
    from app.services.file_write_plugin_service import FileWritePluginService
    from app.services.memory_link_service import MemoryLinkService
    from app.services.plan_write_plugin_service import PlanWritePluginService
    from app.services.skill_write_plugin_service import SkillWritePluginService
    from app.services.task_write_plugin_service import TaskWritePluginService
    from app.services.write_plugin_service import WritePluginService

    link_registration = load_memory_link_plugin(settings)
    plugin = load_write_plugin(settings)
    entity_plugin = load_entity_plugin(settings)
    document_plugin = load_document_plugin(settings)
    relationship_registration = load_entity_relationship_plugin(settings)
    code_artifact_registration = load_code_artifact_plugin(settings)
    file_registration = load_file_plugin(settings)
    skill_registration = load_skill_plugin(settings)
    plan_registration = load_plan_plugin(settings)
    task_registration = load_task_plugin(settings)
    plugin_logger_states = {}
    for registration, reference in (
        (plugin, settings.MEMORY_WRITE_PLUGIN),
        (link_registration, settings.MEMORY_LINK_PLUGIN),
        (entity_plugin, settings.ENTITY_WRITE_PLUGIN),
        (document_plugin, settings.DOCUMENT_WRITE_PLUGIN),
        (relationship_registration, settings.ENTITY_RELATIONSHIP_PLUGIN),
        (code_artifact_registration, settings.CODE_ARTIFACT_WRITE_PLUGIN),
        (file_registration, settings.FILE_WRITE_PLUGIN),
        (skill_registration, settings.SKILL_WRITE_PLUGIN),
        (plan_registration, settings.PLAN_WRITE_PLUGIN),
        (task_registration, settings.TASK_WRITE_PLUGIN),
    ):
        if registration is None:
            continue
        configured_module = reference.strip().partition(":")[0]
        handlers = (*registration.before_save.values(), *registration.after_save.values())
        module_names = {configured_module}
        for handler in handlers:
            while isinstance(handler, partial):
                handler = handler.func
            module_names.add(handler.__module__)
        # Include re-exported handlers and existing child loggers, retaining intentional disables.
        for name, plugin_logger in logging.Logger.manager.loggerDict.copy().items():
            if isinstance(plugin_logger, logging.Logger) and any(
                name == module or name.startswith(module + ".") for module in module_names
            ):
                plugin_logger_states[plugin_logger] = plugin_logger.disabled
    write_plugin = (WritePluginService(
        plugin, mode=settings.MEMORY_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.MEMORY_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if plugin is not None else None)
    entity_write_plugin = (EntityWritePluginService(
        entity_plugin, mode=settings.ENTITY_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.ENTITY_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if entity_plugin is not None else None)
    document_write_plugin = (DocumentWritePluginService(
        document_plugin, mode=settings.DOCUMENT_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.DOCUMENT_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if document_plugin is not None else None)
    relationship_plugin = (EntityRelationshipPluginService(
        relationship_registration, mode=settings.ENTITY_RELATIONSHIP_PLUGIN_MODE,
        timeout_seconds=settings.ENTITY_RELATIONSHIP_PLUGIN_TIMEOUT_SECONDS,
    ) if relationship_registration is not None else None)

    code_artifact_write_plugin = (CodeArtifactWritePluginService(
        code_artifact_registration, mode=settings.CODE_ARTIFACT_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.CODE_ARTIFACT_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if code_artifact_registration is not None else None)

    file_write_plugin = (FileWritePluginService(
        file_registration, mode=settings.FILE_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.FILE_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if file_registration is not None else None)

    skill_write_plugin = (SkillWritePluginService(
        skill_registration, mode=settings.SKILL_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.SKILL_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if skill_registration is not None else None)

    plan_plugin = (PlanWritePluginService(
        plan_registration, mode=settings.PLAN_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.PLAN_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if plan_registration is not None else None)

    task_write_plugin = (TaskWritePluginService(
        task_registration, mode=settings.TASK_WRITE_PLUGIN_MODE,
        timeout_seconds=settings.TASK_WRITE_PLUGIN_TIMEOUT_SECONDS,
    ) if task_registration is not None else None)

    check_first_run_models()

    embeddings_adapter = get_embedding_adapter()
    try:
        reranker_adapter = get_reranker_adapter()
        logger.info("Embedding adapters initialized")

        db_adapter = create_db_adapter()

        if settings.DATABASE == "SQLite" and not settings.SQLITE_MEMORY:
            data_dir = Path(settings.SQLITE_PATH).parent
            data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"Data directory ensured: {data_dir}")

        await db_adapter.init_db()
        # Alembic fileConfig disables existing loggers; plugin failures must remain diagnosable.
        logging.getLogger("app.services.write_plugin_service").disabled = False
        logging.getLogger("app.services.entity_write_plugin_service").disabled = False
        logging.getLogger("app.services.document_write_plugin_service").disabled = False
        logging.getLogger("app.services.entity_relationship_plugin_service").disabled = False
        logging.getLogger("app.services.plan_write_plugin_service").disabled = False
        logging.getLogger("app.services.code_artifact_write_plugin_service").disabled = False
        logging.getLogger("app.services.file_write_plugin_service").disabled = False
        logging.getLogger("app.services.skill_write_plugin_service").disabled = False
        logging.getLogger("app.services.task_write_plugin_service").disabled = False
        logging.getLogger("app.services.memory_link_service").disabled = False
        # The UI mount warns when it is enabled without a bundle; that warning is
        # the only signal an operator gets, so keep it from being silenced here.
        logging.getLogger("app.routes.ui").disabled = False
        for plugin_logger, was_disabled in plugin_logger_states.items():
            plugin_logger.disabled = was_disabled
        logger.info("Database initialized")

        repos = create_repositories(db_adapter, embeddings_adapter, reranker_adapter)

        from app.events import EventBus
        from app.services.activity_service import ActivityService
        from app.services.code_artifact_service import CodeArtifactService
        from app.services.document_service import DocumentService
        from app.services.entity_service import EntityService
        from app.services.graph_service import GraphService
        from app.services.memory_service import MemoryService
        from app.services.project_service import ProjectService
        from app.services.re_embedding_service import ReEmbeddingService
        from app.services.user_service import UserService

        # Create activity service (always available for API queries)
        # Event bus only created when activity tracking is enabled
        activity_service = ActivityService(repos["activity"])
        event_bus = None

        if settings.ACTIVITY_ENABLED:
            event_bus = EventBus()
            event_bus.subscribe("*.*", activity_service.handle_event)
            logger.info("Activity tracking enabled - event bus initialized")
        else:
            logger.info("Activity tracking disabled (ACTIVITY_ENABLED=false) - API available but no events emitted")

        user_service = UserService(repos["user"])
        link_plugin = (MemoryLinkService(
            repos["memory"], link_registration, mode=settings.MEMORY_LINK_PLUGIN_MODE,
            timeout_seconds=settings.MEMORY_LINK_PLUGIN_TIMEOUT_SECONDS,
        ) if link_registration is not None else None)
        memory_service = MemoryService(
            repos["memory"], event_bus=event_bus, write_plugin=write_plugin, link_plugin=link_plugin,
        )
        re_embedding_service = ReEmbeddingService(
            repos["memory"], embeddings_adapter, link_plugin=link_plugin,
        )
        if event_bus is not None:
            memory_service.register_access_tracking_handlers(event_bus)
        project_service = ProjectService(repos["project"], event_bus=event_bus)
        code_artifact_service = CodeArtifactService(
            repos["code_artifact"], event_bus=event_bus,
            write_plugin=code_artifact_write_plugin,
        )
        document_service = DocumentService(
            repos["document"], event_bus=event_bus, write_plugin=document_write_plugin,
        )
        entity_service = EntityService(
            repos["entity"], event_bus=event_bus, write_plugin=entity_write_plugin,
            relationship_plugin=relationship_plugin,
        )
        # Conditionally create file service behind FILES_ENABLED
        file_service = None

        if settings.FILES_ENABLED:
            from app.services.file_service import FileService
            file_service = FileService(
                repos["file"], event_bus=event_bus, write_plugin=file_write_plugin,
            )
            logger.info("Files feature enabled")
        else:
            logger.info("Files feature disabled (FILES_ENABLED=false)")

        # Conditionally create skill service behind SKILLS_ENABLED
        skill_service = None

        if settings.SKILLS_ENABLED:
            from app.services.skill_service import SkillService
            skill_service = SkillService(
                repos["skill"], event_bus=event_bus, write_plugin=skill_write_plugin,
            )
            logger.info("Skills feature enabled")
        else:
            logger.info("Skills feature disabled (SKILLS_ENABLED=false)")

        # Conditionally create plan/task services behind PLANNING_ENABLED (built before GraphService
        # so they can be passed in as optional services)
        plan_service = None
        task_service = None

        if settings.PLANNING_ENABLED:
            from app.services.plan_service import PlanService
            from app.services.task_service import TaskService

            plan_service = PlanService(
                repos["plan"], event_bus=event_bus, plan_plugin=plan_plugin,
                project_repo=repos["project"],
            )
            task_service = TaskService(
                repos["task"], plan_service=plan_service, event_bus=event_bus,
                write_plugin=task_write_plugin,
            )
            logger.info("Planning feature enabled")
        else:
            logger.info("Planning feature disabled (PLANNING_ENABLED=false)")

        graph_service = GraphService(
            repos["memory"],
            repos["entity"],
            project_service=project_service,
            document_service=document_service,
            code_artifact_service=code_artifact_service,
            file_service=file_service,
            skill_service=skill_service,
            plan_service=plan_service,
            task_service=task_service,
        )

        session_service = None
        if settings.SESSIONS_ENABLED:
            from app.services.session_service import SessionService
            session_service = SessionService(repos["session"])

        registry = ToolRegistry()
        register_all_tools_metadata(
            registry=registry,
            session_service=session_service,
            user_service=user_service,
            memory_service=memory_service,
            re_embedding_service=re_embedding_service,
            project_service=project_service,
            code_artifact_service=code_artifact_service,
            document_service=document_service,
            entity_service=entity_service,
            plan_service=plan_service,
            task_service=task_service,
            file_service=file_service,
            skill_service=skill_service,
        )

        categories = registry.list_categories()
        total_tools = sum(categories.values())
        logger.info(f"Tool registration complete: {total_tools} tools across {len(categories)} categories")
        logger.info(f"Categories: {categories}")

        # Resolve instance-level scope ceiling
        from app.routes.mcp.scope_resolver import parse_scopes, resolve_permitted_tools
        instance_scopes = parse_scopes(settings.FORGETFUL_SCOPES)
        permitted_tools = resolve_permitted_tools(instance_scopes, registry)
        logger.info(f"Scoped permissions: scopes={list(instance_scopes)}, permitted_tools={len(permitted_tools)}")

        services = Services(
            user=user_service,
            memory=memory_service,
            project=project_service,
            code_artifact=code_artifact_service,
            document=document_service,
            entity=entity_service,
            graph=graph_service,
            activity=activity_service,
            re_embedding=re_embedding_service,
            session=session_service,
            file=file_service,
            skill=skill_service,
            plan=plan_service,
            task=task_service,
        )

        return Runtime(
            db_adapter=db_adapter,
            repos=repos,
            services=services,
            registry=registry,
            permitted_tools=permitted_tools,
            instance_scopes=instance_scopes,
            event_bus=event_bus,
            embedding_adapter=embeddings_adapter,
        )

    except BaseException:
        try:
            await _close_embedding_adapter(embeddings_adapter)
        except Exception:
            logger.exception("Failed to close embeddings after startup failure")
        raise


async def dispose_runtime(runtime: Runtime) -> None:
    """Drain in-flight events, then close the DB. Safe to call more than once.

    Draining matters for one-shot consumers (the CLI): activity handlers are
    fire-and-forget tasks, and asyncio.run() would cancel any still pending.
    """
    try:
        if runtime.event_bus is not None:
            await runtime.event_bus.wait_for_pending()
    finally:
        try:
            await _close_embedding_adapter(runtime.embedding_adapter)
        finally:
            await runtime.db_adapter.dispose()


async def _close_embedding_adapter(adapter) -> None:
    close = getattr(adapter, "aclose", None)
    if close is not None:
        await close()

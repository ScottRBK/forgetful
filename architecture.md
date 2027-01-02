# Forgetful architecture

Reviewable, agent-authored overview, checked against source on 2026-10-08, with boundary changes checked on 2026-10-17, Memory Plugin phases on 2026-10-19, and ACP sessions and scope enforcement on 2026-12-09.
This is a selective interpretation, not an exhaustive dependency inventory.
The component groupings below are inferred for readability; the described execution paths
and wiring were verified against source. Line numbers are inspection starting points and may drift.

Forgetful provides persistent, semantically searchable memories and related knowledge through
MCP tools, HTTP endpoints, and a CLI. Its intended boundary is
**routes → services → protocols → repositories/adapters**, as described in [AGENTS.md](AGENTS.md).
Protocols are Python contracts, not an extra runtime process: services call injected implementations.
SQL, vector storage, provider clients, and database sessions normally stay behind those contracts.
Operational exceptions are called out below rather than hidden by the diagram.

## Component view

```mermaid
flowchart TD
    MCP["MCP: three meta-tools"] --> Registry["ToolRegistry"]
    Local["Local CLI executor"] --> Registry
    Remote["Remote CLI executor"] --> MCP
    Registry --> ToolAdapters["Tool adapters: identity, models, results"]
    ToolAdapters --> Services["Domain services"]
    HTTP["HTTP custom routes"] --> Services
    Services --> Contracts["Repository protocols"]
    Services --> PlanPlugin["PlanWritePluginService: create/update/delete, including automatic completion"]
    Bootstrap --> PlanLoader["config.plan_plugin: trusted PlanPlugin loader"]
    PlanLoader -. supplies registration .-> PlanPlugin
    Services --> WritePlugin["WritePluginService: before_save and advisory after_save"]
    WritePlugin --> Callable["MemoryPlugin: explicit operation-to-handler mappings"]
    Services --> EntityWritePlugin["EntityWritePluginService: before_save and advisory after_save"]
    EntityWritePlugin --> EntityCallable["EntityPlugin: create, update, delete mappings"]
    Services --> RelationshipPlugin["EntityRelationshipPluginService: before_save and advisory after_save"]
    RelationshipPlugin --> RelationshipCallable["EntityRelationshipPlugin: create, update, delete mappings"]
    Services --> CodeArtifactPlugin["CodeArtifactWritePluginService: before_save and advisory after_save"]
    CodeArtifactPlugin --> CodeArtifactCallable["CodeArtifactPlugin: create, update, delete mappings"]
    Services --> FilePlugin["FileWritePluginService: before_save and advisory after_save"]
    FilePlugin --> FileCallable["FilePlugin: create, update, delete mappings"]
    Services --> SkillPlugin["SkillWritePluginService: before_save and advisory after_save"]
    SkillPlugin --> SkillCallable["SkillPlugin: create, update, delete mappings"]
    Services --> TaskPlugin["TaskWritePluginService: before_save and advisory after_save"]
    TaskPlugin --> TaskCallable["TaskPlugin: task, criterion and dependency operation mappings"]
    Bootstrap --> Loader["config.write_plugin: trusted module:object loaders"]
    Loader -. supplies registration .-> WritePlugin
    Loader -. supplies registration .-> EntityWritePlugin
    Loader -. supplies registration .-> RelationshipPlugin
    Loader -. supplies registration .-> CodeArtifactPlugin
    Loader -. supplies registration .-> FilePlugin
    Loader -. supplies registration .-> SkillPlugin
    Loader -. supplies registration .-> TaskPlugin
    SQLite["SQLite repositories"] -. implements .-> Contracts
    Postgres["PostgreSQL repositories"] -. implements .-> Contracts
    SQLite --> SQLiteDB["SQLite adapter and sqlite-vec"]
    Postgres --> PostgresDB["PostgreSQL adapter and pgvector"]
    SQLite --> Providers["Embedding and rerank adapters"]
    Postgres --> Providers
    Services --> Events["Optional EventBus"]
    Events --> Activity["ActivityService and memory access handler"]
    Activity --> Contracts
    Bootstrap["bootstrap.build_runtime"] -->|constructs and injects| Services
    Bootstrap -->|registers implementations| Registry
    Bootstrap -->|selects backend| SQLite
    Bootstrap -->|selects backend| Postgres
```

Boxes combine multiple classes/files; they are not declared packages or separate deployments.
Solid arrows show source-verified use or explicitly labelled startup wiring. Dotted arrows mean
structural implementation of a contract, not inheritance or a request passing through a protocol.
Only memory/skill repositories use the embedding/rerank branch. Health/auth routes and operational
commands have additional paths omitted here; the diagram does not assert universal layering.

## Entry points and lifecycle

| Inspection point | Responsibility |
| --- | --- |
| [main.py:46](main.py#L46) | Server lifespan configures logging, calls `build_runtime`, attaches services/registry/scopes to the FastMCP instance, then disposes the runtime on normal shutdown. Logging is deferred to protect STDIO transport. |
| [main.py:112](main.py#L112), [main.py:306](main.py#L306) | Construct FastMCP with configured authentication; serve over STDIO or HTTP. The CORS branch wraps the HTTP app with Starlette middleware and runs Uvicorn. |
| [bootstrap.py:224](app/bootstrap.py#L224) | Composition root: choose providers and database, initialize schema, construct repositories, services, optional events, tool registry, and instance scope ceiling. |
| [bootstrap.py:193](app/bootstrap.py#L193) | `Services` and `Runtime` collect the instances for front doors; optional services are `None` when disabled. This is explicit constructor injection, not a DI container. |
| [bootstrap.py:377](app/bootstrap.py#L377) | Drain pending event handlers before closing the database; especially relevant to one-shot CLI execution. |
| [parser.py:258](app/routes/cli/parser.py#L258) | Dispatch CLI serve, re-embed, tool discovery/calls, memory/project verbs, and authentication commands. |

The bootstrap factories select PostgreSQL or SQLite repositories at
[bootstrap.py:95](app/bootstrap.py#L95), passing embedding and rerank adapters to memory/skill repositories.
`FILES_ENABLED`, `SKILLS_ENABLED`, `PLANNING_ENABLED`, and `SESSIONS_ENABLED` control the corresponding
repositories, services, tool registration, and HTTP routes. `GraphService` receives memory/entity repositories
and selected services, including optional ones ([bootstrap.py:422](app/bootstrap.py#L422)).
The runtime owns the optional embedding adapter and closes its resources after
draining pending events, before database disposal. Startup failures also close the adapter;
the standalone re-embedding CLI closes it on every exit. FastEmbed uses one model and an
adapter-layer bounded executor shared by memory and skill operations. Admission precedes
submission; cancelled running inference remains counted until its worker finishes.
OpenAI and Azure OpenAI embedding HTTP calls each use one native async SDK client and a shared HTTP connection
pool capped by the same per-process setting. SDK retry backoff releases connection capacity.
This is a connection limit, not a logical-operation or request-rate limit; waiting callers
and remote processing after local cancellation are not bounded. Shutdown closes the SDK
client without draining in-flight OpenAI or Azure operations, through the same runtime,
startup-error and CLI exit paths.

Settings and validation live in [settings.py:33](app/config/settings.py#L33).

The [local executor:18](app/routes/cli/local_executor.py#L18) builds the same runtime, supplies a
CLI context, checks the instance's permitted tools, and executes the registry in process.
The [remote executor:67](app/routes/cli/remote_executor.py#L67) calls the server's three meta-tools
through an MCP client; it does not build a second local database stack.
Both conform to [ToolExecutor:10](app/protocols/executor.py#L10).

## MCP, HTTP, and identity

The server exposes three MCP meta-tools through [meta_tools.py:482](app/routes/mcp/meta_tools.py#L482).

1. `discover_forgetful_tools` lists permitted tool metadata, optionally by category.
2. `how_to_use_forgetful_tool` returns detailed metadata for a permitted tool.
3. `execute_forgetful_tool` checks the name/permissions, injects context, and dispatches it.

Feature flags and scopes determine which operations a caller can discover and execute.
Most handlers live in [tool_adapters.py](app/routes/mcp/tool_adapters.py#L182). Session handlers and
their metadata live together in [session_tools.py](app/routes/mcp/session_tools.py#L14).
[register_all_tools_metadata](app/routes/mcp/tool_metadata_registry.py#L939) registers each handler and its metadata.
[ToolRegistry.execute](app/routes/mcp/tool_registry.py#L188) looks up and awaits the handler.
Only the meta-tools register directly with FastMCP. [main.py:159](main.py#L159)

HTTP endpoints are FastMCP custom routes accepting Starlette requests, rather than a separate
FastAPI application despite the opening docstring in `main.py`.
[main.py:135](main.py#L135) mounts health, auth info, domain CRUD, graph, and activity routes.
Files, skills, plans, tasks, and sessions are conditional. The root service-info route starts at
[main.py:121](main.py#L121).

| Surface | Source and path |
| --- | --- |
| Health / auth discovery | [health.py:19](app/routes/api/health.py#L19) `/health`; [auth.py:32](app/routes/api/auth.py#L32) `/api/v1/auth/info`. |
| Public capability discovery | [capabilities.py:10](app/routes/api/capabilities.py#L10) `/.well-known`, beneath the deployment prefix; reads feature settings directly without identity resolution or domain I/O. |
| Domain operations | [memories.py:256](app/routes/api/memories.py#L256) validates a create request and calls `MemoryService` directly; other domain routes follow this broad shape. |
| Graph exploration | [graph.py:42](app/routes/api/graph.py#L42) assembles a broad graph using domain services; [graph.py:968](app/routes/api/graph.py#L968) delegates bounded subgraph traversal to `GraphService`. |
| Activity history / streaming | [activity.py:48](app/routes/api/activity.py#L48) queries persisted events; [activity.py:234](app/routes/api/activity.py#L234) streams per-user events via SSE. |

[build_auth_provider](app/config/auth.py#L107) selects GitHub/Google OAuth, JWT, introspection, or no authentication.
MCP resolves the user from a validated token or the default identity. HTTP verifies bearer tokens and caches
the user and token scopes. Both paths pass an internal user ID to services. [MCP identity](app/middleware/auth.py#L132), [HTTP identity](app/middleware/auth.py#L199)

All HTTP routes require authentication via `get_user_from_request` by default; only pre-login and infrastructure endpoints that never touch user or domain data (`GET /`, `GET /health`, `GET /api/v1/auth/info`, `GET /.well-known`) are intentionally public. [test_api_routes_require_auth.py](tests/e2e_sqlite/test_api_routes_require_auth.py#L31) enforces this across the registered route table, so any intentionally public route must be explicitly allow-listed in `PUBLIC_ROUTES`.

### MCP and session REST permissions

MCP and session REST share the claim parser in [app/utils/token_scopes.py](app/utils/token_scopes.py#L4).
It reads `scope` first, then `scp` if the first supplies no values. Unrecognised scope strings grant no permissions.
A single non-string item in a claim list invalidates the whole list, denying every MCP tool and session REST operation.

MCP intersects token permissions with the set of registered tools allowed by `FORGETFUL_SCOPES`.
If that set is empty, discovery returns zero tools and every tool call is denied, even for a token with `*`. This applies with sessions enabled or disabled.
For example, `FORGETFUL_SCOPES=read:files` with files disabled previously exposed all tools and now exposes none.
An uninitialised instance ceiling defaults to all registered tools. A token with no scope claim inherits the instance ceiling. [MCP scope resolver](app/routes/mcp/scope_resolver.py#L161)

All REST resource routes check `FORGETFUL_SCOPES` and the verified token's scopes for each operation, returning 403 on `PermissionError`.
Read routes (including POST searches and bundle export) accept `read:<category>`, `read`, or `*` within the instance ceiling; cross-resource `/api/v1/activity*` and `/api/v1/graph*` reads require `read` or `*`. Non-session writes accept `write:<category>`, `write`, or `*`, and tokens with no scope claim inherit the instance ceiling.
Authenticated session writes keep the stricter rule requiring the exact token grant `write:sessions` (`explicit_token_scope=True`); broad `write`, `*`, or absent scopes cannot authorise a session REST write.
Every cache hit rechecks the requested operation against the cached scopes and the instance ceiling. With authentication disabled, only the instance ceiling applies. [Session routes](app/routes/api/sessions.py#L45), [scope check](app/middleware/auth.py#L184), [cache hit](app/middleware/auth.py#L246)

## Memory write, retrieval, and linking

**Create:** route/tool adapter → `MemoryService.create_memory` → optional before-save decision → repository → embedding provider
and database. [memory_service.py:185](app/services/memory_service.py#L185) applies provenance
defaults, persists the memory, then optionally finds similar memories and creates links in a batch.
The repository builds embedding text and persists associations as part of its create operation:
[PostgreSQL:191](app/repositories/postgres/memory_repository.py#L191),
[SQLite:258](app/repositories/sqlite/memory_repository.py#L258).
Memory creation and subsequent automatic linking are separate repository calls, not one service-wide transaction.

Automatic linking uses the configured neighbor limit and similarity threshold, excluding obsolete
memories and the source memory ([PostgreSQL:456](app/repositories/postgres/memory_repository.py#L456),
[SQLite:516](app/repositories/sqlite/memory_repository.py#L516)). Explicit linking is a separate
service operation ([memory_service.py:631](app/services/memory_service.py#L631)); repository link
methods maintain the bidirectional memory relation and only link memories owned by the calling user.
Obsolescence is a soft state with reason and
optional replacement; create responses can additionally warn about similar obsolete memories
([memory_service.py:552](app/services/memory_service.py#L552)).

**Memory Link Plugin:** `MemoryLinkService` owns the domain policy for link/unlink, injected
by bootstrap into MemoryService and ReEmbeddingService. Before-handlers receive detached owned
pairs with no session held across awaits; manual batches preflight all pairs before any writes.
Automatic create/rebuild policy failures are advisory for already committed work. Actual per-pair
repository results determine transient outcomes; once-per-operation after-handlers see changed-pair
preflight snapshots plus all outcome IDs, without a transactional-current-state guarantee.
Manual link-created/deleted events and the memory-created event for automatic linking are
emitted before the advisory Link after-handler. Memory after-save still runs last. Rebuilds
emit no new activity events. Persistence and event emission are separate awaits: this does not
provide atomicity across per-pair commits, durable delivery, or a global event-order guarantee.
REST/MCP/CLI unwrap the same result while keeping legacy shapes when an operation is unregistered.
Registered operations include transient link outcomes even on warning-free success. FK cascades and physical database restore bypass hooks;
full vector reset does not write memory links. See [configuration](docs/configuration.md#memory-link-plugin).

**Plan Plugin:** `config.plan_plugin` validates one trusted `PlanPlugin` registration at startup,
including when planning is disabled. `PlanWritePluginService` dispatches explicit create/update/delete
maps with detached contexts; it cannot rewrite core input. `PlanService` retains ownership, status,
provenance and reference rules, rereading after a before-handler await. Serial successful mutations
invoke each registered phase once; absent plan CAS, concurrent callbacks can repeat. Transient write
results carry warnings to flat REST/MCP/CLI payloads without changing reads or stored models.
`TaskService` routes completion after task transition and deletion through this same policy. Rejection
or policy unavailability is advisory for the committed task; unrelated post-commit failures and genuine
cancellation retain existing propagation. Plan deletion cascades tasks/criteria/dependencies without
per-task hooks; project/user cascades do not dispatch Plan hooks. No durable delivery or rollback.

**Entity Plugin:** mirrors the Memory Plugin for entity create, update, and delete via
`load_entity_plugin`, `EntityPlugin`, and `EntityWritePluginService`. Handlers see detached entity
snapshots only; deleting an entity row cascades at the database to `entity_project_association`,
`memory_entity_association`, `entity_file_association`, and `entity_relationships` rows whose
`source_entity_id` / `target_entity_id` reference the entity, without separate plugin hooks.

**File Plugin:** mirrors the Memory Plugin for file create, update, and delete via
`load_file_plugin`, `FilePlugin`, and `FileWritePluginService`. Snapshot types carry full `File`
objects, so handlers see the base64 `data` payload bounded by `FILE_MAX_SIZE_BYTES` (10 MB
decoded); `FileSummary` is not used here. A PATCH that changes nothing skips both phases.
Deleting a file row cascades at the database to `memory_file_association`,
`entity_file_association`, `skill_file_association` and `skill_bundle_resources` (`file_id`
set to NULL) without separate plugin hooks.

**Entity Relationship Plugin:** a separate registration (`load_entity_relationship_plugin`,
`EntityRelationshipPlugin`, `EntityRelationshipPluginService`) for typed relationship create, update,
and delete in `EntityService`. Contexts carry detached relationship snapshots plus the owned source
and target entities, read after ownership checks and before persistence; the repository re-checks
ownership on write. Update/delete reread the relationship after a before-handler await. Entity
deletion cascades, memory links, and entity associations never dispatch relationship hooks.

**Code Artifact Plugin:** mirrors the Memory Plugin contract for code artifact create, update, and
delete via `load_code_artifact_plugin`, `CodeArtifactPlugin`, and
`CodeArtifactWritePluginService`. Handlers see detached snapshots; the update request carries the
full artifact as it will be after the write, not only the changed fields. Deleting an artifact row
cascades at the database to `memory_code_artifact_association` and
`skill_code_artifact_association`, and sets `skill_bundle_resources.code_artifact_id` to NULL,
without separate plugin hooks.

**Skill Plugin:** mirrors the Memory Plugin contract for skill create, update, and delete via
`load_skill_plugin`, `SkillPlugin`, and `SkillWritePluginService`, wired only when
`SKILLS_ENABLED` builds the service. Handlers see detached snapshots, and the update request carries
the full skill as it will be after the write. `import_skill` delegates to `create_skill` and so runs
the plugin, while `import_skill_bundle` fires `create` once for the skill row; its member resources
do not reach any plugin. Deleting a skill cascades its association rows and its
`skill_bundle_resources` rows, but leaves the documents, files and code artifacts those resources
referenced in place.

**Task Plugin:** mirrors the Memory Plugin contract for task create, metadata update, state
transition, claim and delete, plus criterion add/update/delete and dependency add/remove, via
`load_task_plugin`, `TaskPlugin`, and `TaskWritePluginService`, wired only when `PLANNING_ENABLED`
builds the service. A transition fires as `transition` and a claim as `claim`; both carry the full
post-write `Task` in `proposed`, because `TaskCreate` has no state field. Version checks, state-machine
validation, and the criterion and dependency rules run before any handler, and transition and claim
re-run those checks after the handler while create re-checks plan status, since no version guard covers
those gaps. A dependency add
re-runs its existence, same-plan and cycle checks after the handler, since no version guard covers
that insert. Deleting a task cascades its criteria and its dependency rows in both directions,
silently unblocking tasks that depended on it, without firing an edge hook for the rows the cascade
removed; deleting a plan cascades its tasks without a task hook.

**Memory Plugin:** `app/config/write_plugin.py` loads one trusted `module:object` registration before
costly resources. `MemoryPlugin` in `app/protocols/write_plugin_protocol.py` owns copied, frozen
`before_save` and `after_save` mappings from explicit operations to async handlers. Supported
operations are create, update, obsolete, and restore; an absent mapping skips that handler.
Invalid registrations fail startup. This replaces the unreleased function contract without a
compatibility layer. Bootstrap injects `WritePluginService`; services never import the loader.
`app/models/write_plugin_models.py` owns detached contexts, decisions, advisory warnings, and
internal write results. The existing `MEMORY_WRITE_PLUGIN*` settings remain.

Before create/update, the plugin gets separately detached submitted/previous/proposed snapshots,
with the writable candidate built by MemoryService after defaults and merging. Lifecycle contexts
use `MemoryLifecycleRequest` and `MemoryLifecycleState`: submitted ID/reason/replacement, full
previous memory, and proposed obsolete flag/reason/replacement. They do not pretend lifecycle state
is a `MemoryCreate`, or invent a database timestamp. Core permissions, ownership, validation, and
state checks still apply. Invalid operations skip policies; no-op updates skip both phases.
Repeating obsolete retains its existing mutation behavior, including a new obsolescence timestamp.

Enforce-mode rejection or before-handler failure blocks persistence/events; warn mode proceeds
with warnings. No session spans a handler await. After a before-update handler completes, the
service re-reads the owned memory and recomputes patch differences for embeddings and events.
A resulting no-op retains timestamp and warnings without an event or after handler. Lifecycle
mutations patch only lifecycle fields, refresh previous state after before-handler waits, and
retain the repository's conditional restore check. Original policy snapshots are not re-evaluated.
These measures remove avoidable stale overwrites caused by plugin waits; they do not make checks
atomic or prevent later concurrent changes, including the existing embedding-provider await race.
MemoryService still normalizes explicit-null updates before provenance/change detection (#95),
preserving submitted snapshots. Non-null skill association update limitations (#96) remain.

After successful persistence, existing create similarity/link work, and event emission,
`MemorySavedRequest` supplies detached user/operation/previous/saved state. Create reuses existing
scored `MemorySummary` matches (four-decimal scores); saved link IDs report actual resulting links.
Similarity is `None` for other operations or disabled auto-linking, and `[]` for a computed empty
search. No new similarity query is introduced. Obsolete reads back saved state for a registered
after handler; restore reuses its existing read. A missing post-obsolete snapshot warns without
fabricating saved state. These reads are separate repository calls, not transaction-wide snapshots.

After handlers return `PluginWarning` or nothing. Exception, malformed return, or cooperative
timeout produces a sanitized diagnostic and a generic advisory warning in either mode; it cannot
veto or roll back the saved write. External cancellation propagates even after persistence, so a
cancelled request or lost response may leave a completed write. Cancellation raised inside an
after handler or its awaited child becomes advisory when the request task has no cancellation
pending. Request cancellation in Memory, Entity and Plan before-handlers still propagates.
Link before-handlers differ: a cancelled child task without request cancellation is classified
as plugin unavailability, so manual warn mode can proceed; genuine request cancellation still
propagates. There are no durable queues,
retries, delivery guarantees, duplicate prevention, merging, or link/entity hooks.

`app/routes/write_plugin_responses.py` combines nonempty-only before/after warnings. Create/update
shapes stay intact; lifecycle results use an internal success/warnings model, unwrapped to
`{"success": true}` plus optional warnings by live MCP/local CLI and both REST lifecycle routes
(`DELETE` to obsolete, `POST .../restore`). Stored/read memories and event payloads have no
transient warnings. Before errors
remain `WRITE_PLUGIN_REJECTED` / `WRITE_PLUGIN_UNAVAILABLE` through MCP/CLI and 400/503 through REST.
REST DELETE validates supplied lifecycle field types before the service call, with or without a
plugin; absent-body defaults are preserved.
After failures return success with `MEMORY_PLUGIN_AFTER_SAVE_UNAVAILABLE`.
CLI memory-save rendering shows warnings with success.

**Document Plugin:** `load_document_plugin` in `app/config/write_plugin.py` mirrors the memory
loader. `DocumentPlugin` maps `create`, `update`, and `delete` to async handlers; bootstrap
injects `DocumentWritePluginService` into `DocumentService`. Delete on a missing document keeps the
existing repository call without plugin hooks (unlike entity delete early return). Document delete
DB cascades on memory/skill association tables and `SET NULL` on `project_id` when a project is
removed are outside plugin visibility.

Bootstrap restores the core diagnostic logger and pre-initialization states of existing loggers
for the configured module, every handler's defining module, and their children after Alembic's
logger-disabling setup. Re-exports, partial handlers, and intentionally disabled loggers are
preserved. Import errors identify module/reference, loading phase, and exception type. Runtime
diagnostics identify phase, operation, exception type, and before-save mode, without exception
text or memory snapshots.
See the [plugin contract](docs/configuration.md#memory-plugin) for administrator examples.

**Query:** [memory_service.py:77](app/services/memory_service.py#L77) asks the repository for
scored primary results, optionally expands one-hop links, deduplicates, and applies token/count
budgets. Project restrictions apply to primaries; linked memories use the same project filter only
when `strict_project_filter` is enabled. Budget allocation prioritizes primary results before links
([memory_service.py:767](app/services/memory_service.py#L767)). Within each tier, the budget helper
sorts by importance ([memory_service.py:844](app/services/memory_service.py#L844)); the final response
is not an untouched vector-ranking list. Scores are returned for retained primaries.

The repositories embed the query and search active, user-owned memories with optional importance
and project filters. PostgreSQL uses pgvector cosine distance
([memory_repository.py:142](app/repositories/postgres/memory_repository.py#L142)); SQLite joins
`memories` to `vec_memories` and computes cosine distance
([memory_repository.py:151](app/repositories/sqlite/memory_repository.py#L151)).
When reranking is enabled, they retrieve a larger candidate set and rerank when it exceeds `k`;
`query_context` enriches the rerank query, not the initial embedding query
([PostgreSQL:70](app/repositories/postgres/memory_repository.py#L70),
[SQLite:78](app/repositories/sqlite/memory_repository.py#L78)).
When `HYBRID_SEARCH_ENABLED` is true, both backends also run a keyword leg (SQLite FTS5;
PostgreSQL `tsvector` + GIN via Alembic `20261103_memory_search_tsv`), fuse the ranked id lists
with reciprocal rank fusion, then apply that same rerank pool. With the flag off, search stays
dense-only and `MemoryScore` omits `keyword_rank` / `fusion_score`.

## Resource list contracts

The seven REST lists covered by the [resource list contract](docs/api_reference.md#resource-list-pagination-and-migration) use explicit paged service and repository methods,
returning lightweight summaries plus a filtered total. Count and page selection stay
behind the repository protocols. The original full-list methods remain unchanged for
MCP, CLI, graph views and plan-completion checks; bounded REST defaults do not truncate
those internal collections. Sessions use a different paging contract. The session repository builds the complete
`sessions`, `total`, `limit`, and `offset` response that the service returns to REST, MCP, and the CLI. [SqlSessionRepository.list_sessions](app/repositories/session_repository.py#L165)

## Contracts, storage, and implementation variants

| Boundary | Implementations / inspection points |
| --- | --- |
| Domain persistence | [MemoryRepository:21](app/protocols/memory_protocol.py#L21) and sibling files in [app/protocols](app/protocols) define service-facing contracts. Pydantic domain/request/result models live in [app/models](app/models), separate from backend ORM tables. |
| PostgreSQL | [PostgresDatabaseAdapter:18](app/repositories/postgres/postgres_adapter.py#L18) owns async sessions, commit/rollback, initialization, and disposal. User sessions set `app.current_user_id`; repositories also apply user filters. Backend table definitions start at [postgres_tables.py:26](app/repositories/postgres/postgres_tables.py#L26). |
| SQLite | [SqliteDatabaseAdapter:46](app/repositories/sqlite/sqlite_adapter.py#L46) owns file/in-memory connections and sessions, loads sqlite-vec, and creates vector virtual tables plus an FTS5 external-content index for hybrid keyword search. Repository queries enforce user ownership. Relational tables start at [sqlite_tables.py:31](app/repositories/sqlite/sqlite_tables.py#L31). |
| Session storage | PostgreSQL and SQLite use one [SqlSessionRepository](app/repositories/session_repository.py#L44). Both register the same [session, record, and project association tables](app/repositories/session_tables.py) in their own SQLAlchemy metadata. |
| Schema lifecycle | Both database adapters run Alembic during `init_db`; backend selection and migration execution live in [alembic/env.py:1](alembic/env.py#L1), with revisions in [alembic/versions](alembic/versions). Vector-storage initialization also has adapter-specific work. |
| Embeddings | [EmbeddingsAdapter:6](app/protocols/embedding_protocol.py#L6) defines `generate_embedding` for stored content; search queries go through [generate_query_embedding](app/utils/embedding_helpers.py#L34), which applies `EMBEDDING_QUERY_INSTRUCTION` unless an adapter exposes its own `generate_query_embedding`. Implementations: local FastEmbed, Azure OpenAI, Google, OpenAI, and Ollama. Selection is explicit in [bootstrap.py:27](app/bootstrap.py#L27). |
| Reranking | [RerankAdapter:13](app/repositories/embeddings/reranker_adapter.py#L13) has local FastEmbed cross-encoder and HTTP implementations. [bootstrap.py:48](app/bootstrap.py#L48) selects one or disables reranking. |

Memory/skill update embeddings and skill search reranking do not retain a borrowed database
connection during provider waits. Skill description updates use a short owned-skill/project
precheck, then embed, then re-fetch and recheck in the write transaction. Description and vector
are saved atomically, including SQLite's separate vector table. Searches rerank detached summaries
of the original candidates without refetching. Re-embedding search validation reads a title, embeds
outside the session, then searches in a new session. These are connection-lifetime guarantees, not
locking or full concurrency guarantees; the memory snapshot race described above still applies.

The two persistence backends implement the same broad contracts but use different SQL/vector
mechanisms. This source review does not establish complete behavioral parity or transaction equivalence.
Provider availability, model cache contents, and live database policy configuration were not exercised.

## Other domain and operational components

These are explanatory groupings; they do not imply separate subsystems in the source tree.

| Group | Responsibilities and source anchors |
| --- | --- |
| ACP sessions | Create, update, append, and delete exist only on REST. MCP and the CLI share four owner-scoped registry tools (`list_sessions`, `get_session`, `list_session_records`, and `list_session_turns`). The [repository](app/protocols/session_protocol.py) and [service](app/services/session_service.py#L217) return session data as plain dictionaries. Reads decode stored ACP JSON, and reconstructed turns cite their source records. See [MCP and session REST permissions](#mcp-and-session-rest-permissions) and the [session API](docs/api_reference.md#sessions). |
| Organization and entities | [ProjectService:33](app/services/project_service.py#L33) manages project metadata; [EntityService:47](app/services/entity_service.py#L47) manages named entities, aliases, typed entity relationships, and links to memories/projects. Memory project membership is represented by `project_ids` associations. |
| Attached knowledge | [DocumentService:40](app/services/document_service.py#L40), [CodeArtifactService:40](app/services/code_artifact_service.py#L40), and optional [FileService:40](app/services/file_service.py#L40) manage long text, source snippets, and binary content. They use separate repository contracts and can be associated with memories. |
| Procedural knowledge | Optional [SkillService:72](app/services/skill_service.py#L72) supports CRUD, semantic search, Markdown/frontmatter import/export, and links to memories/files/documents/code artifacts. Skill repositories receive the same provider adapters as memory repositories. |
| Planning | Optional [PlanService:37](app/services/plan_service.py#L37) and [TaskService:46](app/services/task_service.py#L46) manage plans, task claims, criteria, and dependencies. [transition_task:223](app/services/task_service.py#L223) validates versions, state transitions, dependencies, and completion criteria; task completion can complete the parent plan. |
| Graph views | [GraphService:73](app/services/graph_service.py#L73) combines repository traversal with domain-service lookups. [get_subgraph:129](app/services/graph_service.py#L129) bounds depth/node count and asks `MemoryRepository.get_subgraph_nodes` for traversal results across supported object types. |
| Activity and usage | Optional [EventBus:28](app/events/event_bus.py#L28) dispatches background handlers and per-user streams. [ActivityService:24](app/services/activity_service.py#L24) persists and queries events; it remains queryable when event emission is disabled. Memory read/query events optionally update access counters via [memory_service.py:895](app/services/memory_service.py#L895). |
| Re-embedding | [ReEmbeddingService:40](app/services/re_embedding_service.py#L40) coordinates full storage reset/batch embedding/validation and targeted rebuilds, using a memory contract and embedding adapter. [main.py:153](main.py#L153) is the operational CLI path. |
| Backup | [BackupService:9](app/services/backup_service.py#L9) supplies the timestamp and delegates through `BackupAdapter`; [DatabaseBackupAdapter:15](app/repositories/backup_adapter.py#L15) owns SQLite file copying and PostgreSQL `pg_dump`/`psql`. [create_backup_service:19](app/bootstrap.py#L19) connects them. |

Startup constructs `ReEmbeddingService` and supplies it to MCP handlers; handlers call its
validation and rebuild methods without accessing `MemoryService.memory_repo`.
Embedding interfaces live in `app/protocols`; shared text preparation lives in `app/utils`.
User repositories translate duplicate external IDs to `ConflictError`, which `UserService`
handles by fetching the existing user after the failed transaction has rolled back.
Activity handling is asynchronous and not part of the domain write transaction; it is not a durable queue.

## Enforced import boundaries

The six contracts in `pyproject.toml` enforce these rules, including indirect imports:

| Source | Must not import |
| --- | --- |
| Models, protocols, events, utilities, settings, logging support, exceptions, version | Services, repositories, routes, bootstrap, authentication middleware/configuration, Memory/Plan Plugin loaders |
| Services | Repositories, routes, bootstrap, authentication middleware/configuration, Memory/Plan Plugin loaders |
| Repositories | Services, routes, bootstrap, authentication middleware/configuration, Memory/Plan Plugin loaders |
| Shared code above and services | `sqlalchemy`, `openai`, `google`, `fastembed`, `httpx`, `ollama`, `subprocess`, `shutil` |
| API/MCP routes, write response models, and authentication middleware | Repositories, bootstrap, or Memory/Plan Plugin loaders |
| CLI | Repositories, bootstrap, or Memory/Plan Plugin loaders, except the two startup imports below |

All Python files under `app` must be visible to the checker; a regression test verifies this.
Package markers are required, including for SQLite repositories, middleware, and utilities.
Bootstrap constructs implementations. The CLI has its own checked rule: only
`app.routes.cli.local_executor` and `app.routes.cli.context` may import bootstrap directly.
Other CLI modules may reach bootstrap through those startup imports, but may not import
repositories or bootstrap themselves. These exceptions belong only to the CLI rule;
API/MCP handlers still cannot reach bootstrap through CLI code.
Logging configuration may use `app.middleware.logging_middleware` as shared support.
Package initializers and generated version metadata are scanned; they are not extra application layers.
New source areas need an explicit decision about which rules apply.

`main.py` is a standalone startup/operational module, reviewed manually rather than scanned by
Import Linter; tests, migrations, and the evaluation harness are outside the production rules.
Static imports in functions, re-exports, and `TYPE_CHECKING` blocks are checked.
Dynamic imports, runtime attribute access, and arbitrary file/network operations are not checked;
review those in code review and cover behaviour with integration/E2E tests.
The import contracts list the external libraries they restrict. [session_models.py](app/models/session_models.py#L17)
imports the pinned Agent Client Protocol SDK's `acp.schema` types to validate incoming wire data.
The models keep the original JSON, including extension fields and explicit nulls, so reads can decode it without SDK validation.

Run `uv run lint-imports --no-cache` for the rules alone, or
`uv run pytest tests/architecture/` for the rules, source coverage, and deliberate-violation proofs.
The CI test job runs the latter; [validation notes](docs/dev/architecture-tests.md) describe the proofs.

## Tests and validation entry points

| Suite | What to inspect / run |
| --- | --- |
| Integration | [tests/integration](tests/integration) uses stubbed I/O for service workflows. Start at [test_memory_service.py:16](tests/integration/test_memory_service.py#L16), [test_bootstrap.py](tests/integration/test_bootstrap.py), and the scope, CLI, task, skill, graph, and event-bus tests. Run `uv run pytest tests/integration/`. |
| SQLite E2E | [tests/e2e_sqlite](tests/e2e_sqlite) exercises the stack with in-memory SQLite; [conftest.py:157](tests/e2e_sqlite/conftest.py#L157) builds the app and controls optional features. Run `uv run pytest tests/e2e_sqlite/`. |
| PostgreSQL E2E | [tests/e2e](tests/e2e) exercises the PostgreSQL stack; [conftest.py:265](tests/e2e/conftest.py#L265) manages the Docker database fixture. Run `uv run pytest -m e2e` with Docker available. |
| Agent walkthroughs | [test_harness/walkthrough.py:128](test_harness/walkthrough.py#L128) orchestrates agent sessions; this is evaluation infrastructure, not a production request path. Generated run workspaces are excluded from the map. |

Backend-sensitive changes should exercise both relevant E2E suites; contract/business-rule changes
should first use the focused integration tests. Source links identify tests, not evidence that those
suites have passed for any particular revision. Repository lint command: `uv tool run ruff check .`.

## Using the detailed map

The [Mycelium map](docs/assets/mycelium_class_diagram.md) is supporting detail, not required
reading in full. Do not load the entire file into context by default.
It is a historical snapshot: the October 17 boundary changes moved embedding/backup types and
rebuild wiring; use this overview and current source for those components. The map still
shows seven historical category `*_tools.py` modules in `app/routes/mcp/` that have since been deleted.
The current [session_tools.py](app/routes/mcp/session_tools.py) was added after that snapshot.

- Find the relevant declaration in the source index, reading that index in chunks if needed.
- Search its diagram identifier for connections and read the relevant line ranges.
- Expand to callers, contracts, alternative implementations, and tests as the task requires.
- Check relevant warnings and filtering notices. Missing edges do not establish independence.
- Verify important relationships against source; static call edges can be uncertain.

Useful IDs in this snapshot: `c0016` bootstrap, `c0276` main, `c0240` ToolRegistry,
`c0256` MemoryService, `c0120` MemoryRepository, `c0143` PostgreSQL memory repository,
`c0171` SQLite memory repository, `c0251` GraphService, and `c0264` TaskService.
The source index begins at [map line 4921](docs/assets/mycelium_class_diagram.md#L4921);
relationships at [5233](docs/assets/mycelium_class_diagram.md#L5233), warnings at
[8246](docs/assets/mycelium_class_diagram.md#L8246). IDs/positions can change on regeneration.

The map was freshly analyzed and exported using Mycelium 1.0.0 with
`--max-classes 1000 --test-path tests --test-path test_harness/runs`.
Repeating the export from the same map produced identical bytes. The output is nonempty and
contains one class diagram; it was checked as Markdown, without a rendered preview.
It contains 8,353 lines, 296 indexed boxes, 2,579 listed relationships,
and 106 extraction warnings. Test filtering removed 4,561 calls and 119 type relationships.
The box count is below the requested cap; full detail is not proof of complete extraction.

Warnings include unresolved or out-of-scope bases (`Protocol`, `BaseModel`, enums) and `EventBus`'s
`asyncio.Task` binding. These mostly name third-party/builtin types, but the diagnostics do not reliably
classify the origin of every unresolved reference. A concrete heuristic mismatch: the map attributes `TaskService.claim_task`
calling `_emit_event` to `PlanService`; source calls its own handler at
[task_service.py:336](app/services/task_service.py#L336), defined at [line 60](app/services/task_service.py#L60).
Runtime registration, decorators, and dynamic attributes require source inspection even when edges exist.

This overview is selective and does not replace source inspection. This map excludes `tests` and
`test_harness/runs`, but includes harness implementation and some debug scripts. Inspect test sources
or request a test-inclusive export when needed. Neither the overview nor the map establishes gap-free coverage.

## Maintenance

After **major code or architecture changes**, review the diagram and explanations and update them
if needed. Mycelium is optional; a source-verified manual update is acceptable. Preserve reviewed
explanations that remain accurate. Keep this overview at most 500 lines, with no column-width limit.
If the generated backup is refreshed, use fresh analysis, keep its JSON outside the repository,
and record exporter version/scope and material warnings. Recheck links and Mermaid rendering.


### Portable skill packages

SkillService validates portable bundles and emits existing activity events after commit. SkillRepository atomically stores all package records and reads exports in one snapshot transaction (metadata then bodies). Both native repositories share their ordinary row builders with bundle creation. The skill_bundle_resources table preserves paths and deleted-member tombstones separately from graph links; it does not store a copy of resource contents. REST retains identity/ownership authorization; MCP and local CLI also require the component resource tools. See [the bundle contract](docs/skill-bundles.md).

Export checks component permissions and the exact canonical UTF-8/decoded-binary budget before loading resource bodies. File-backed SQLite uses a scoped explicit read transaction; PostgreSQL uses scoped repeatable read. SQLite memory mode serializes ordinary, system and snapshot sessions on its shared connection; nested sessions fail explicitly. Import checks the persisted-equivalent canonical package before embedding or storing any records.

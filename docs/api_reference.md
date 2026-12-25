# REST API Reference

Forgetful exposes a REST API for web UI integration and external access.

**Base URL:** `http://localhost:8020/api/v1`

Health and capability discovery use the application base URL, outside `/api/v1`.

## Authentication

The REST API uses the **same authentication provider** as MCP routes. This means:

- If you've configured OAuth2/OIDC for MCP, the same tokens work for REST
- If auth is disabled (`FASTMCP_SERVER_AUTH` not set), REST endpoints use a default user
- All FastMCP auth providers are supported (JWT, OAuth2, GitHub, Google, Azure, etc.)

### When Auth is Enabled

Include a Bearer token in the Authorization header:

```
Authorization: Bearer <your-oauth-token>
```

The token is validated using `mcp.auth.verify_token()` - the same mechanism used for MCP tool authentication. User identity is extracted from the token's `sub` claim.

### When Auth is Disabled (Default)

If `FASTMCP_SERVER_AUTH` is not set, domain requests use a default user. No Authorization header is
required. Public capability discovery does not resolve or create a user.

### Configuration

Authentication is configured via FastMCP environment variables:

```bash
# Example: GitHub OAuth
FASTMCP_SERVER_AUTH=github
GITHUB_CLIENT_ID=your_client_id
GITHUB_CLIENT_SECRET=your_client_secret

# Example: Bearer token (simple API key)
FASTMCP_SERVER_AUTH=bearer
FASTMCP_SERVER_AUTH_SECRET=your-secret-key
```

See [FastMCP Auth Documentation](https://fastmcp.wiki/en/servers/auth/authentication) for all supported providers and configuration options.

## Common Response Codes

| Code | Description |
|------|-------------|
| 200 | Success |
| 201 | Created |
| 400 | Bad Request (validation error, including a non-integer path ID; `CyclicDependencyError`) |
| 401 | Unauthorized (missing/invalid token) |
| 403 | Forbidden (REST write refused while `REST_WRITES_ENABLED=false`: `{"error": "Writes are disabled on this instance"}`) |
| 404 | Not Found (also returned when a referenced `project_id` does not exist or belongs to another user) |
| 409 | Conflict (`ConflictError` -- version mismatch in optimistic concurrency) |
| 422 | Unprocessable Entity (`InvalidStateTransitionError`, `DependencyNotMetError`) |
| 500 | Internal Server Error |

---

## Health

### GET /health

Health check endpoint (no authentication required).

**Response:**
```json
{
  "status": "healthy",
  "timestamp": "2024-12-05T10:00:00Z",
  "service": "forgetful",
  "version": "0.3.0"
}
```

---

## Capability discovery

### GET /.well-known

Public JSON metadata describing which optional features the instance has enabled, and the field
limits that write requests must respect. No credentials are required, even when authentication is
enabled. All callers receive the same schema version, capability booleans and limits. The response
does not expose other configuration, such as retrieval or similarity tuning, or any user data.

The path is relative to the application's deployment base, not `/api/v1` or the MCP endpoint:

- Root deployment: `https://host/.well-known`.
- Deployment at `https://host/forgetful/`: `https://host/forgetful/.well-known`.

Preserve the deployment prefix when building this URL. `/forgetful/` is an example prefix, not a
hardcoded route. This project-specific endpoint is separate from OAuth's standard well-known routes.

**Response (example):**
```json
{
  "schema_version": 1,
  "capabilities": {
    "planning": true,
    "sessions": false,
    "skills": false,
    "files": true,
    "ui": false,
    "activity_stream": false,
    "rest_writes": true
  },
  "limits": {
    "memory": {
      "title": {"max_length": 200},
      "content": {"max_length": 2000},
      "context": {"max_length": 500},
      "keywords": {"max_items": 10},
      "tags": {"max_items": 10}
    },
    "plan": {"title": {"max_length": 500}},
    "file": {"filename": {"max_length": 255}, "data": {"max_decoded_bytes": 10485760}}
  }
}
```

The example shortens `limits`. The real response lists every bounded field of each type.

Each value maps directly to the settings singleton, except `ui`, which is true only when the flag is set **and** a bundle is present to mount:

| Capability | Setting | Meaning |
|------------|---------|---------|
| `planning` | `PLANNING_ENABLED` | Plans and tasks are enabled together. |
| `sessions` | `SESSIONS_ENABLED` | ACP session routes and recall tools are enabled. |
| `skills` | `SKILLS_ENABLED` | Skill operations are enabled. |
| `files` | `FILES_ENABLED` | File operations are enabled. |
| `ui` | `UI_ENABLED` and a bundle present | The built-in web UI is served at `/ui/`. Reported only when the mount would serve it. |
| `activity_stream` | `ACTIVITY_ENABLED` | Activity tracking and live streaming are enabled. |
| `rest_writes` | `REST_WRITES_ENABLED` | A client may offer write controls. |

`activity_stream: false` does not disable queries of previously stored activity history.

`rest_writes` is on by default. While it is `false`, every write on the
REST API is refused with HTTP 403 and `{"error": "Writes are disabled on this instance"}` before the
request reaches a service, so the refused request itself writes no row, runs no write plugin and
records no activity event. Reads are unaffected, and they are not side-effect free: with
`ACTIVITY_TRACK_READS` enabled, a search still records a queried activity event and a
single-memory read records a read event. The flag prevents content mutation over REST; it is
not a guarantee of an untouched database.

The flag gates the REST routes only and is not a security boundary. `/mcp` is served on the same
HTTP listener and is not gated, so with authentication disabled anyone who can reach the server
can still write through MCP. MCP and the CLI are exempt by design: they are the operator's own
tooling. Operators who want genuinely read-only access must configure authentication and issue
read-scoped tokens; the flag alone does not provide it.

Enabling `rest_writes` does not bypass authentication (when configured) or write plugins, which
still decide what any individual REST request may do. Token and instance scopes
(`FORGETFUL_SCOPES` and `scope`/`scp` claims) limit MCP tools and the REST session routes, which check
  `read:sessions` and `write:sessions`; other REST routes do not check them.

Discovery remains available when all optional features are disabled. Each request reads settings
without a server-side response cache, database queries, model calls, or user creation. Clients own
caching and refresh policy. These booleans describe configuration, not service health, the caller's
permissions, or a guarantee that a feature request will succeed. Feature routes keep their normal
authentication and authorization requirements.

### Field limits

`limits` maps each type to its bounded fields. Each field has one bound:

| Bound | Meaning |
|-------|---------|
| `max_length` | Maximum characters in a string field. |
| `max_items` | Maximum items in a list field. |
| `max_decoded_bytes` | Maximum decoded size of base64 content. |

The core types are `memory`, `entity`, `entity_relationship`, `document`, `code_artifact` and
`project`. Optional types appear only when their feature is enabled: `plan`, `task` and
`criterion` for planning, `file` for files, `skill` and `skill_bundle` for skills, and
`session` and `session_append` for session project and record counts.

Limits come from the same request models that validate writes, so a configured limit such as
`MEMORY_CONTENT_MAX_LENGTH` is published when the server starts. A value at the limit is accepted;
a value over it is rejected with HTTP 400. Fields with no length or count bound are not listed.

For schema version `1`, clients should ignore additional capability, type and field keys. A
missing `limits` key means the server does not publish limits. Only an explicit `false`
means disabled; a missing key, unsupported schema version, or unavailable document means unknown.
Older servers may not provide this endpoint. Clients may fall back to probing a feature route, but
must not treat authentication errors, routing errors, or temporary outages as a disabled feature.

Adding a capability does not change `schema_version`. A new key is a compatible change for clients
that follow the rule above, so a server can advertise a newly optional feature without a coordinated
release. Change the version only when the change is not additive: removing or renaming a capability,
or changing what an existing boolean means. A bump is a breaking release, because a client that
compares `schema_version` for equality against `1` will treat any other value as unsupported and stop
reporting capabilities altogether.

---

## Memories

### GET /api/v1/memories

List memories with pagination, sorting, and filtering.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | int | 20 | Results per page (1-100) |
| `offset` | int | 0 | Skip N results |
| `sort_by` | string | created_at | Sort field; see Sorting below |
| `sort_order` | string | desc | Sort direction: `asc`, `desc` |
| `project_id` | int | - | Filter by project |
| `importance_min` | int | - | Minimum importance (1-10) |
| `importance_max` | int | - | Maximum importance (1-10); must be >= `importance_min` |
| `q` | string | - | Literal substring filter over title, content and context |
| `updated_from` | string | - | Inclusive updated-at floor, ISO 8601 with timezone |
| `updated_to` | string | - | Inclusive updated-at ceiling, ISO 8601 with timezone |
| `tags` | string | - | Comma-separated tags |
| `include_obsolete` | bool | false | Include obsolete memories (maps to `obsolete=all` when `obsolete` is absent) |
| `obsolete` | string | active | `active` (default, not obsolete), `all`, or `obsolete` only; any other value returns 400. Takes precedence over `include_obsolete` |

Sorting is deterministic. Supported `sort_by` values are `created_at`, `updated_at`,
`importance`, `title` and `project_name`. `title` and `project_name` order by raw UTF-8
bytes (codepoint order), not by locale. Equal keys break by memory ID in the requested
direction. A memory sorts under the lowest name among its owned associated projects;
this key does not depend on `project_id`. Memories with no project come last in both
directions. Existing sorts are unchanged; `importance` still breaks ties by
`created_at` descending, then ID descending.

All filters combine with AND before counting and pagination. `importance_min` and
`importance_max` are inclusive; `importance_min` greater than `importance_max` returns
HTTP 400.

`q` matches a literal substring in title, content or context. Only ASCII letters are
case-insensitive: `A-Z` match `a-z`, and every other character must match exactly.
`q` is not trimmed, and `%`, `_` and `\` are literal characters. An absent or empty
`q` means no filter. A NUL character returns HTTP 400. This is a list filter, not
semantic search.

`updated_from` and `updated_to` accept ISO 8601 datetimes with `Z` or an offset,
compare in UTC, and include both endpoints. Naive, date-only, malformed, reversed or
invalid-offset values return HTTP 400. A raw `+` in a query string decodes as a space;
encode it as `%2B`, or send `Z`.

**Response:**
```json
{
  "memories": [
    {
      "id": 1,
      "title": "Memory title",
      "content": "Memory content...",
      "importance": 7,
      "tags": ["tag1", "tag2"],
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z",
      "linked_memory_ids": [2, 3],
      "project_ids": [1],
      "source_repo": "owner/repo",
      "source_files": ["path/to/file.py"],
      "source_url": "https://example.com/source",
      "confidence": 0.85,
      "encoding_agent": "claude-sonnet-4",
      "encoding_version": "1.0.0",
      "access_count": 0,
      "last_accessed_at": null
    }
  ],
  "total": 42,
  "limit": 20,
  "offset": 0
}
```

### GET /api/v1/memories/resolve

Resolve up to 100 memory IDs to their titles in one request. Intended for
rendering a set of references, such as the memories linked from another memory,
without fetching each record.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `ids` | string | yes | Comma-separated memory IDs to resolve (max 100) |

**Response:**
```json
{
  "memories": [
    {"id": 1, "title": "Memory title"},
    {"id": 4, "title": "Another memory"}
  ]
}
```

Results follow the requested order. An id sent twice is returned twice, in place.
Ids that are missing or owned by another user
are omitted, and the response never distinguishes those cases, so a caller
resolves the difference against the ids it sent. Obsolete memories are included:
a reference to a soft-deleted memory should still render the title it had, and
this lookup is not a list, so the list's obsolete filter does not apply. The `ids` parameter
may be repeated: all occurrences are combined in the order sent, and the 100-value limit
applies to the combined list. Each id must be between 1 and 2147483647. A missing `ids`, an
empty `ids=`, a value that is not a comma-separated list of integers in that range, or more
than 100 values returns HTTP 400. This path is matched before `/api/v1/memories/{id}`, so
a numeric suffix is never interpreted as a title lookup.

### GET /api/v1/memories/{id}

Get a single memory by ID.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `track_access` | boolean | `true` | Set to `false` or `0` to skip `memory.read` event emission and usage-counter updates for inspection/audit reads. Invalid values return HTTP 400. |

**Response:** Memory object (see above)

The object includes server-managed `access_count` (int, default 0) and `last_accessed_at`
(ISO datetime or null). Callers cannot set them on POST/PUT; incrementing them does not change
`updated_at`. On upstream, counters increment only when `memory.read` / `memory.queried` events fire
(`get_memory` / `query_memory`), which requires `ACTIVITY_TRACK_READS=true` and a wired EventBus
(default off → counters stay 0). Pass `?track_access=false` to opt out on a single GET. REST listing does not increment them.

### POST /api/v1/memories

Create a new memory.

A configured [Memory Plugin](configuration.md#memory-plugin) can allow, warn, or reject before
persistence, and advise after a successful save. Successful create, update, and DELETE responses
add `plugin_warnings` only when nonempty, for example:

```json
{"plugin_warnings": [{"outcome": "warn", "message": "Check the source.", "code": "source"}]}
```

This field augments the normal response; existing lists (including `obsolete_matches`) remain.
Warnings are not stored or returned by reads, lists, queries, or events. In enforce mode, rejection
returns **400** with `{"error": "<plugin message>"}`; before-handler failure/timeout returns **503**
with `{"error": "Memory Write Plugin unavailable."}`. In warn mode both proceed with warnings.
After-handler failures preserve success and add a generic warning with code
`MEMORY_PLUGIN_AFTER_SAVE_UNAVAILABLE`. Near-duplicate warnings use create's existing similarity
results after persistence; they do not prevent duplicates. External cancellation or network failure
can still lose a response after a write; verify state before retrying.


**Request Body:**
```json
{
  "title": "Memory title",
  "content": "Memory content...",
  "context": "Why this is being stored",
  "keywords": ["keyword1", "keyword2"],
  "tags": ["tag1"],
  "importance": 7,
  "project_ids": [1],
  "source_repo": "owner/repo",
  "source_files": ["path/to/file.py"],
  "source_url": "https://example.com/source",
  "confidence": 0.85,
  "encoding_agent": "claude-sonnet-4",
  "encoding_version": "1.0.0"
}
```

**Provenance Fields (all optional):**

| Field | Type | Description |
|-------|------|-------------|
| `source_repo` | string | Repository source (e.g., 'owner/repo', max 200 chars) |
| `source_files` | string[] | List of file paths that informed this memory |
| `source_url` | string | URL to original source material (max 2048 chars) |
| `confidence` | float | Encoding confidence score (0.0-1.0) |
| `encoding_agent` | string | Agent/process that created this memory (max 100 chars) |
| `encoding_version` | string | Version of encoding process/prompt (max 50 chars) |

**Response (201):**
```json
{
  "id": 1,
  "title": "Memory title",
  "linked_memory_ids": [],
  "project_ids": [1],
  "code_artifact_ids": [],
  "document_ids": [],
  "similar_memories": []
}
```

### PUT /api/v1/memories/{id}

Update an existing memory.

**Request Body:** (all fields optional)
```json
{
  "title": "Updated title",
  "content": "Updated content",
  "importance": 8,
  "tags": ["updated-tag"],
  "source_repo": "owner/repo",
  "source_files": ["path/to/file.py"],
  "source_url": "https://example.com/source",
  "confidence": 0.9,
  "encoding_agent": "manual-review",
  "encoding_version": "1.0.0"
}
```

Provenance fields can be added or updated after memory creation. See POST /api/v1/memories for field descriptions.

**Response:** Flat updated memory object, with `plugin_warnings` only when nonempty (see create
above). No-op updates skip both phases. Before rejection returns 400; unavailable returns 503.
An invalid merged candidate returns 400 through validation handling.

### DELETE /api/v1/memories/{id}

Mark a memory as obsolete (soft delete). Registered `obsolete` handlers run in both phases.
Before rejection/unavailability uses the same 400/503 responses as create. Successful responses
include `plugin_warnings` only when nonempty; after-handler failures remain successful.

When supplied, `reason` must be a string and `superseded_by` must be an integer or null. Omitted
fields default to `"Marked obsolete via API"` and null; omitting the body uses both defaults.
Malformed JSON, a non-object body, or invalid field types return 400 before changing the memory,
whether or not a plugin is configured.

**Request Body:** (optional)
```json
{
  "reason": "No longer relevant",
  "superseded_by": 42
}
```

**Response:**
```json
{
  "success": true
}
```

### POST /api/v1/memories/{id}/restore

Undo a soft delete. Clears `is_obsolete`, `obsolete_reason`, `superseded_by` and `obsoleted_at`, so
the memory returns to list, search and graph results. No request body is read.

This is the same transition the `unobsolete_memory` MCP tool performs. Restoring a memory that is
not obsolete is refused rather than treated as a no-op, because a caller asking for that write
holds a stale view of the memory. The embedding and the memory's links are left untouched.

Registered `restore` handlers run in both plugin phases, with the same 400/503 responses as the
other write routes and the same `plugin_warnings` field on success. A memory that does not exist
returns 404; a memory that is not obsolete returns 422 with the reason.

**Response:**
```json
{
  "success": true
}
```

Warnings appear only when a plugin supplies them:
```json
{
  "success": true,
  "plugin_warnings": [{"outcome": "warn", "message": "Review this memory's state.", "code": null}]
}
```

### POST /api/v1/memories/search

Semantic search across memories.

**Request Body:**
```json
{
  "query": "search query",
  "query_context": "why searching",
  "k": 10,
  "include_links": true,
  "importance_threshold": 5,
  "project_ids": [1, 2]
}
```

`query_context` is optional. Supplying it extends the rerank query to
`query: <query>, context: <query_context>`; omitting it reranks the query alone.

`obsolete` is optional: `active` (default, not obsolete), `all`, or `obsolete` only,
for primary results and linked neighbors alike; any other value returns 400. The
legacy `include_obsolete: true` maps to `all` when `obsolete` is absent.

**Response:**
```json
{
  "memories": [...],
  "total": 10
}
```

### POST /api/v1/memories/{id}/links

Link memories together (bidirectional).

**Request Body:**
```json
{
  "related_ids": [2, 3, 4]
}
```

**Response:**
```json
{
  "linked_ids": [2, 3, 4]
}
```

### GET /api/v1/memories/{id}/links

Get memories linked to this memory.

**Query Parameters:**
- `limit` (int, default 20): Max linked memories to return

**Response:**
```json
{
  "memory_id": 1,
  "linked_memories": [...]
}
```

### DELETE /api/v1/memories/{id}/links/{target_id}

Remove a link between two memories (bidirectional).

**Response:**
```json
{
  "success": true
}
```

---

## Resource list pagination and migration

Projects, Plans, Tasks, Documents, Code Artifacts, Files, and Skills return bounded
pages, including when no pagination arguments are supplied. Their defaults are
`limit=20` and `offset=0`; `limit` must be between 1 and 100 and `offset` must be
non-negative. These parameters use the same integer parsing and validation as the
Memories endpoint. Invalid values return HTTP 400:

- Non-integer `limit` or `offset`: `Invalid value for '<name>': must be an integer`.
- A limit outside 1–100: `limit must be between 1 and 100`.
- A negative offset: `offset must be non-negative`.

An offset of `2^63` or greater returns HTTP 500 on both SQLite and PostgreSQL,
matching the existing Memories endpoint; it is not a valid empty page.

Each response retains its resource array and summary fields, and includes `total`,
`limit`, and `offset`. `total` is the full count after ownership and all supplied
filters, even if the page is empty or the offset is beyond the end. It is not the
number of items on the page. Files, Skills, and Planning retain their feature flags;
Tasks still requires `plan_id` and remains scoped to that plan and the calling user.

Ordering is `created_at DESC, id DESC`, except Tasks, which uses
`created_at ASC, id ASC`. The ID breaks timestamp ties. For an unchanged dataset,
following pages with the same filters returns each matching item once. Separate
requests do not share a snapshot: concurrent changes can shift offset pages, so a
client needing a consistent collection should reload if it detects a change.

The list projection excludes full document content, artifact code, file data, and
skill content. Fetch an individual resource when its content is selected. Existing
tag matching is preserved: SQLite applies `LIKE` to serialized JSON tags, where
`%` and `_` are pattern characters; PostgreSQL uses array overlap. Wildcard and
quoted tag values can therefore match differently between backends. Pagination
does not change that existing distinction.

### Breaking default and UI rollout

These seven REST lists previously returned complete collections. A parameterless
request now returns at most 20 summaries. Clients must use the new paging metadata;
keeping the old array key does not make this default change backward compatible.
Migrate the UI **before deploying the bounded-default backend**. The backend change
alone does not establish that an external UI has migrated or been tested.

- List screens send `limit`/`offset`, render `total` and page controls, and reset the
  offset when filters change. Rendering a page needs no full-collection download.
- A task board must page each state deliberately, or explicitly collect all pages
  for its plan before treating the board as complete. Never split only the first
  page into columns and present it as the whole plan.
- Resolve a board's project name with `GET /api/v1/projects/{id}`, using the plan's
  `project_id`, rather than assuming it appears on the first Projects page.

The MCP list operations and local/remote CLI registry calls keep their existing
full-collection contracts. REST pagination does not add paging arguments to those
operations, and internal graph rendering and plan-completion checks still use the
complete service lists.

For a consumer that explicitly needs a whole collection, this example fetches one
bounded request at a time. Keep `filters` unchanged for the run. Authentication,
when enabled, belongs in the request headers as described above.

```python
import json
from urllib.parse import urlencode
from urllib.request import urlopen


def collect_pages(base_url, resource, array_key, filters, headers):
    from urllib.request import Request

    collected, seen = [], set()
    offset, expected_total = 0, None
    while True:
        query = urlencode({**filters, "limit": 100, "offset": offset})
        request = Request(f"{base_url}/{resource}?{query}", headers=headers)
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        if result["offset"] != offset or result["limit"] != 100:
            raise RuntimeError("Unexpected pagination metadata; do not render a partial collection")
        if expected_total is None:
            expected_total = result["total"]
        if result["total"] != expected_total:
            raise RuntimeError("Collection changed; reload")
        page = result[array_key]
        ids = [item["id"] for item in page]
        if len(set(ids)) != len(ids) or seen.intersection(ids):
            raise RuntimeError("Duplicate page items; reload")
        if not page and offset < expected_total:
            raise RuntimeError("No progress before collection completion")
        seen.update(ids)
        collected.extend(page)
        offset += len(page)
        if offset >= expected_total:
            if offset != expected_total:
                raise RuntimeError("Collection changed; reload")
            return collected


# Use only when this board intentionally needs every task of a plan.
# tasks = collect_pages("http://localhost:8020/api/v1", "tasks", "tasks",
#                       {"plan_id": 1}, {})
```

This detects missing progress, duplicates, and changed totals; it is not a
transactional snapshot guarantee under concurrent writes.

## Sessions

Enable `SESSIONS_ENABLED=true`. Each path is relative to `/api/v1/sessions`.
All resources belong to the resolved user. Authenticated writes require a producer
credential with an explicit `write:sessions` grant. Missing and foreign IDs return 404.

| Method | Path | Request and result |
| --- | --- | --- |
| POST | collection | Send `{"source":{"namespace":"my-store","agent_name":"opencode"},"info":{"sessionId":"native-id","cwd":"/repo"},"project_ids":[]}`. Returns `{id,created}`, 201 on creation or 200 on replay. |
| GET | collection | Filter by exact `project_id`, `cwd` or `agent`. Returns `sessions,total,limit,offset`. Default 20, maximum 100. Most recently stored change first. |
| GET | `/{id}` | Full source, ACP info, projects and storage timestamps. |
| PUT | `/{id}` | Replace `info` and/or `project_ids`. Omitted fields are retained. Supply `[]` to unlink every project. Native identity is immutable. |
| POST | `/{id}/records` | Send `{"records":[...]}`. A record has `kind` (prompt, update, result, error), raw ACP `payload`, `stream_id`, `record_id` and optional `request_id`, `sequence`, `occurred_at`. Returns `inserted,already_present`. Conflicting retries return 409 and roll back the batch. |
| GET | `/{id}/records` | Returns `records,next_cursor`. Default 20, maximum 100. Pass `full=true` to read original payloads. Previews carry `preview=true`. |
| GET | `/{id}/turns` | Returns `turns,next_cursor`. Default 10, maximum 50. Read messages, merged tool patches, stop reason/errors and source references. |
| DELETE | `/{id}` | Deletes the session, its records and memberships. Returns 204. |

Record and turn pages accept `stream_id`, `newest_first`, `limit`, and `cursor`.
Reuse ordering and stream when following a cursor. Records are ordered by receipt.
Within a stream, turns use source sequence when the window has a complete set
of unique sequence numbers. Otherwise they use receipt order and flag conflicting
sequence evidence. A new prompt starts a turn. A prior prompt without an outcome
stays partial. When explicit request IDs demonstrate overlapping turns, unkeyed
updates with multiple possible owners remain partial and unattributed. Turn views use at most 2,048 records and a 512 KiB history window per call. A turn
crossing a window or lacking a clear prompt/outcome is marked partial.
Request bodies are limited to 4 MiB, batches to 100 records, each record to 256 KiB
of compact ASCII JSON, each indexed identity component to 900 encoded bytes,
and membership to 1,000 project IDs. Source agent names allow 256 characters
and working directories 4,096.
Record responses have a 512 KiB budget. The session ID in a URL is Forgetful's integer
ID. Create/retry identity uses the owner, source namespace and native ACP sessionId.
[Example session and records](../test_harness/fixtures/session_recall.json).

## Projects

### GET /api/v1/projects

List one page of projects.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `status` | string | Filter by status: `active`, `archived`, `completed` |
| `repo_name` | string | Match equivalent repository addresses or literal identifiers |
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |

Repository lookup recognises equivalent HTTPS, SSH, and host-qualified addresses. For example,
`github.com/ScottRBK/forgetful`, `https://github.com/ScottRBK/forgetful.git`, and
`git@github.com:ScottRBK/forgetful.git` match each other. A trailing slash is optional.
Hostnames are case-insensitive; repository paths and explicit ports remain significant.
Hostless paths such as `group/subgroup/repo` do not imply GitHub or another host.
Unsupported or ambiguous forms use literal matching. Lookup counts every matching project before selecting a page and
can be combined with the status filter; it does not perform partial-name or fuzzy search.

**Response:** `ProjectSummary` items (lightweight; no `description` or `notes`).

```json
{
  "projects": [
    {
      "id": 1,
      "name": "Project Name",
      "project_type": "development",
      "status": "active",
      "repo_name": "owner/repo",
      "last_encoding_point": "5d41402abc4b2a76b9719d911017c592",
      "memory_count": 12,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```
Repository equivalence uses a lightweight scan of candidate project IDs and
repository names before the database counts and pages matching summaries. Its
metadata cost grows with the candidate projects; it is not constant-time lookup.


### GET /api/v1/projects/{id}

Get a single project by ID.

**Response:** Full `Project` object (includes `description`, `notes`, provenance fields, `memory_count`, and `last_encoding_point` when set). Shape differs from list `ProjectSummary` items.

### POST /api/v1/projects

Create a new project.

`repo_name` is an optional Git repository identifier or address (maximum 255 characters).
Nested paths, host-qualified identifiers, HTTPS/SSH addresses, and opaque values are accepted.
Surrounding whitespace is trimmed; the supplied format is otherwise preserved in responses.
An empty string clears the repository when updating a project. Invalid project fields return
HTTP 400 with JSON field locations and error messages.

**Request Body:**
```json
{
  "name": "Project Name",
  "description": "Project description",
  "project_type": "development",
  "repo_name": "owner/repo",
  "last_encoding_point": "5d41402abc4b2a76b9719d911017c592"
}
```

**Project Types:** `personal`, `work`, `learning`, `development`, `infrastructure`, `template`, `product`, `documentation`, `open-source`

**`last_encoding_point`:** Opaque, caller-managed checkpoint through which memories were last encoded for this project (e.g. a Git commit SHA). The server never infers or advances it; the encoding client updates it only after a successful run.

### PUT /api/v1/projects/{id}

Update an existing project.

**Request Body:** (all fields optional)
```json
{
  "name": "Updated Name",
  "description": "Updated description",
  "status": "completed",
  "last_encoding_point": "7d793037a0760186574b0282f2ebc2eb"
}
```

Omit `last_encoding_point` to leave the stored value unchanged; send an empty string to clear it.

### DELETE /api/v1/projects/{id}

Delete a project (preserves associated memories).

---

## Entities

### GET /api/v1/entities

List all entities.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `entity_type` | string | - | Filter by type: `Individual`, `Organization`, `Team`, `Device`, `System`, `Other` |
| `limit` | int | 20 | Results per page (1-100) |
| `offset` | int | 0 | Skip N results |
| `q` | string | - | Literal substring filter on name or one AKA value |

`q` matches a literal substring in the entity `name` or in any single AKA value. Only
ASCII letters are case-insensitive: `A-Z` match `a-z`, and every other character must
match exactly. `q` is not trimmed, and `%`, `_` and `\` are literal characters. An absent
or empty `q` means no filter. A NUL character returns HTTP 400 with
`{"error": "q must not contain NUL"}`. Filters combine with AND before counting and
pagination.

**Response:**
```json
{
  "entities": [
    {
      "id": 1,
      "name": "Entity Name",
      "entity_type": "Individual",
      "custom_type": null,
      "notes": "Some notes",
      "created_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 10,
  "limit": 20,
  "offset": 0
}
```

### GET /api/v1/entities/{id}

Get a single entity by ID.

### POST /api/v1/entities

Create a new entity.

**Request Body:**
```json
{
  "name": "Entity Name",
  "entity_type": "Individual",
  "custom_type": "Custom Type (if entity_type is Other)",
  "notes": "Optional notes"
}
```

### PUT /api/v1/entities/{id}

Update an existing entity.

### DELETE /api/v1/entities/{id}

Delete an entity. Successful responses keep `{"success": true}` and add `plugin_warnings` only when
nonempty when an Entity Plugin is registered. Before-save rejections return 400; unavailable
before-save returns 503 with `Entity Write Plugin unavailable.`

Entity create (201) and update responses stay flat entity objects with `plugin_warnings` only when
nonempty, matching memory write responses.

### POST /api/v1/entities/search

Search entities by name.

**Request Body:**
```json
{
  "query": "search term",
  "entity_type": "Individual",
  "limit": 10
}
```

### POST /api/v1/entities/{id}/memories

Link an entity to a memory.

**Request Body:**
```json
{
  "memory_id": 1
}
```

### DELETE /api/v1/entities/{id}/memories/{memory_id}

Remove link between entity and memory.

### GET /api/v1/entities/{id}/relationships

Get relationships for an entity.

**Response:**
```json
{
  "relationships": [
    {
      "id": 1,
      "source_entity_id": 1,
      "target_entity_id": 2,
      "relationship_type": "manages",
      "description": "Team lead"
    }
  ],
  "total": 3
}
```

### POST /api/v1/entities/{id}/relationships

Create a relationship between entities.

**Request Body:**
```json
{
  "target_entity_id": 2,
  "relationship_type": "manages",
  "description": "Optional description"
}
```

### PUT /api/v1/entities/relationships/{id}

Update an entity relationship.

### DELETE /api/v1/entities/relationships/{id}

Delete an entity relationship. Successful responses keep `{"success": true}`.

When an Entity Relationship Plugin is registered, relationship create (201), update and delete
responses add `plugin_warnings` only when nonempty; create and update stay flat relationship
objects. Before-save rejections return 400; unavailable before-save returns 503 with
`Entity Relationship Plugin unavailable.`

---

## Documents

### GET /api/v1/documents

List one page of documents.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `project_id` | int | Filter by project |
| `document_type` | string | Filter by type |
| `tags` | string | Comma-separated tags |
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |

**Response:**
```json
{
  "documents": [
    {
      "id": 1,
      "title": "Document Title",
      "description": "Brief description",
      "document_type": "analysis",
      "filename": null,
      "size_bytes": 128,
      "tags": ["tag1"],
      "project_id": null,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

**Document Types:** `analysis`, `guide`, `specification`, `report`, `note`, `reference`

### GET /api/v1/documents/resolve

Resolve up to 100 document IDs to their titles in one request. Intended for
rendering a set of references without fetching each record.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `ids` | string | yes | Comma-separated document IDs to resolve (max 100) |

**Response:**
```json
{
  "documents": [
    {"id": 1, "title": "Document Title"},
    {"id": 4, "title": "Another document"}
  ]
}
```

Results follow the requested order. An id sent twice is returned twice, in place.
Ids that are missing or owned by another user
are omitted, and the response never distinguishes those cases, so a caller
resolves the difference against the ids it sent. The `ids` parameter may be
repeated: all occurrences are combined in the order sent, and the 100-value limit
applies to the combined list. Each id must be between 1 and 2147483647. A missing
`ids`, an empty `ids=`, a value that is not a comma-separated list of integers in
that range, or more than 100 values returns HTTP 400. This path is matched before
`/api/v1/documents/{id}`, so
a numeric suffix is never interpreted as a title lookup. A uniform `title` key
across all five resolve endpoints is deliberate.

### GET /api/v1/documents/{id}

Get a single document by ID.

### GET /api/v1/documents/{id}/memories

List the memories linked to a document. The complete set is returned, not a page.

**Response:**
```json
{
  "memory_ids": [4, 9],
  "count": 2,
  "memories": [
    {"id": 4, "title": "Migration checklist"},
    {"id": 9, "title": "Incident review"}
  ]
}
```

A document with no linked memories returns empty lists and a `count` of 0. A missing document,
or one owned by another user, returns HTTP 404.

### POST /api/v1/documents

Create a new document.

**Request Body:**
```json
{
  "title": "Document Title",
  "description": "Brief description",
  "content": "Full document content...",
  "document_type": "analysis",
  "tags": ["tag1"]
}
```

**Response:** Flat document object, with `plugin_warnings` only when nonempty. Before-save
rejections return HTTP 400; unavailable before-save returns HTTP 503.

### PUT /api/v1/documents/{id}

Update an existing document.

**Response:** Flat document object, with `plugin_warnings` only when nonempty (see create).
No-op updates skip the plugin.

### DELETE /api/v1/documents/{id}

Delete a document.

**Response:** `{"success": true}` with `plugin_warnings` only when nonempty. Before-save
rejections return HTTP 400; unavailable before-save returns HTTP 503.

---

## Code Artifacts

### GET /api/v1/code-artifacts

List one page of code artifacts.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `project_id` | int | Filter by project |
| `language` | string | Filter by programming language |
| `tags` | string | Comma-separated tags |
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |

**Response:**
```json
{
  "code_artifacts": [
    {
      "id": 1,
      "title": "Artifact Title",
      "description": "What this code does",
      "language": "python",
      "tags": ["utility"],
      "project_id": null,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### GET /api/v1/code-artifacts/resolve

Resolve up to 100 code artifact IDs to their titles in one request. Intended for
rendering a set of references without fetching each record.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `ids` | string | yes | Comma-separated code artifact IDs to resolve (max 100) |

**Response:**
```json
{
  "code_artifacts": [
    {"id": 1, "title": "Artifact Title"},
    {"id": 4, "title": "Another artifact"}
  ]
}
```

Results follow the requested order. An id sent twice is returned twice, in place.
Ids that are missing or owned by another user
are omitted, and the response never distinguishes those cases, so a caller
resolves the difference against the ids it sent. The `ids` parameter may be
repeated: all occurrences are combined in the order sent, and the 100-value limit
applies to the combined list. Each id must be between 1 and 2147483647. A missing
`ids`, an empty `ids=`, a value that is not a comma-separated list of integers in
that range, or more than 100 values returns HTTP 400. This path is matched before
`/api/v1/code-artifacts/{id}`, so a numeric suffix is never interpreted as a title
lookup. A uniform `title` key across all five resolve endpoints is deliberate.

### GET /api/v1/code-artifacts/{id}

Get a single code artifact by ID.

### POST /api/v1/code-artifacts

Create a new code artifact.

**Request Body:**
```json
{
  "title": "Artifact Title",
  "description": "What this code does",
  "code": "def hello():\n    return 'Hello'",
  "language": "python",
  "tags": ["utility"]
}
```

Successful responses (201) stay flat artifact objects and add `plugin_warnings` only when
nonempty when a Code Artifact Plugin is registered. Before-save rejections return 400; unavailable
before-save returns 503 with `Code Artifact Write Plugin unavailable.`

### PUT /api/v1/code-artifacts/{id}

Update an existing code artifact.

An update that changes nothing skips the plugin entirely. Response semantics match create.

### DELETE /api/v1/code-artifacts/{id}

Delete a code artifact.

Successful responses keep `{"success": true}` and add `plugin_warnings` only when nonempty when a
Code Artifact Plugin is registered. Before-save rejections return 400; unavailable before-save
returns 503.

---

## Files

**Requires:** `FILES_ENABLED=true`

### GET /api/v1/files

List one page of file summaries, without base64 file data.

| Parameter | Type | Description |
|-----------|------|-------------|
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |
| `project_id` | int | Filter by project |
| `mime_type` | string | Filter by MIME type |
| `tags` | string | Comma-separated tags (OR logic) |

**Response:**
```json
{
  "files": [{
    "id": 1,
    "filename": "diagram.png",
    "description": "Architecture diagram",
    "mime_type": "image/png",
    "size_bytes": 1024,
    "tags": ["architecture"],
    "project_id": null,
    "created_at": "2024-12-05T10:00:00Z",
    "updated_at": "2024-12-05T10:00:00Z"
  }],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

Use the individual file endpoint when its data is needed. See
[resource list pagination and migration](#resource-list-pagination-and-migration)
for ordering, validation, filtering and client transition rules.

### GET /api/v1/files/resolve

Resolve up to 100 file IDs to titles in one request, where the entry's `title`
is the file's `filename`. Files have no title field, so the filename is returned
under the uniform `title` key. Intended for rendering a set of references
without fetching each record, and never returns content, payload or bytes.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `ids` | string | yes | Comma-separated file IDs to resolve (max 100) |

**Response:**
```json
{
  "files": [
    {"id": 1, "title": "diagram.png"},
    {"id": 4, "title": "notes.txt"}
  ]
}
```

Results follow the requested order. An id sent twice is returned twice, in place.
Ids that are missing or owned by another user
are omitted, and the response never distinguishes those cases, so a caller
resolves the difference against the ids it sent. The `ids` parameter may be
repeated: all occurrences are combined in the order sent, and the 100-value limit
applies to the combined list. Each id must be between 1 and 2147483647. A missing
`ids`, an empty `ids=`, a value that is not a comma-separated list of integers in
that range, or more than 100 values returns HTTP 400. This path is matched before
`/api/v1/files/{file_id}`.
A uniform `title` key across all five resolve endpoints is deliberate.

### GET /api/v1/files/{id}/memories

List the memories linked to a file. The complete set is returned, not a page.

**Response:**
```json
{
  "memory_ids": [4],
  "count": 1,
  "memories": [{"id": 4, "title": "Migration checklist"}]
}
```

A file with no linked memories returns empty lists and a `count` of 0. A missing file, or one
owned by another user, returns HTTP 404.



### POST /api/v1/files

Create a file.

Successful responses (201) stay flat file objects and add `plugin_warnings` only when nonempty
when a File Plugin is registered. Before-save rejections return 400; unavailable before-save
returns 503 with `File Write Plugin unavailable.`

### PUT /api/v1/files/{id}

Update a file. An update that changes nothing skips the plugin entirely.
Response semantics match create.

### DELETE /api/v1/files/{id}

Delete a file. Successful responses keep `{"success": true}` and add `plugin_warnings` only when
nonempty when a File Plugin is registered. Before-save rejections return 400; unavailable
before-save returns 503.

---

## Skills

**Requires:** `SKILLS_ENABLED=true`

### GET /api/v1/skills

List one page of skills.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `project_id` | int | Filter by project |
| `tags` | string | Comma-separated tags (OR logic) |
| `importance_threshold` | int | Minimum importance level |
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |

**Response:**
```json
{
  "skills": [
    {
      "id": 1,
      "name": "code-review",
      "description": "Systematic code review process",
      "license": "MIT",
      "tags": ["development", "review"],
      "importance": 8,
      "project_id": null,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### GET /api/v1/skills/search

Semantic search for skills by description similarity.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `query` | string | (required) | Search query |
| `k` | int | 5 | Number of results |
| `project_id` | int | - | Filter by project |

### GET /api/v1/skills/{id}

Get a single skill by ID (includes full content).

### POST /api/v1/skills

Create a new skill.

**Request Body:**
```json
{
  "name": "code-review",
  "description": "Systematic code review process",
  "content": "# Code Review\n\n## Steps\n1. Check for...",
  "license": "MIT",
  "compatibility": "Requires Python 3.12+",
  "allowed_tools": ["Read", "Grep"],
  "metadata": {"author": "team"},
  "tags": ["development", "review"],
  "importance": 8,
  "project_id": 1
}
```

Successful responses (201) stay flat skill objects and add `plugin_warnings` only when nonempty
when a Skill Plugin is registered. Before-save rejections return 400; unavailable before-save
returns 503 with `Skill Write Plugin unavailable.`

### PUT /api/v1/skills/{id}

Update an existing skill (PATCH semantics).

An update that changes nothing skips the plugin entirely. Response semantics match create.

### DELETE /api/v1/skills/{id}

Delete a skill.

Successful responses keep `{"success": true}` and add `plugin_warnings` only when nonempty when a
Skill Plugin is registered. Before-save rejections return 400; unavailable before-save returns 503.
Deleting a skill also removes its bundle resource rows, but not the documents, files or code
artifacts those resources referenced.

### POST /api/v1/skills/import

Import a skill from Agent Skills markdown format.

Import delegates to create, so a Skill Plugin runs for it and the response carries
`plugin_warnings` and the same before-save errors. `import_skill_bundle` runs the `create`
plugin once for the skill row and carries the same warnings and errors; member documents,
files and code artifacts inside the bundle do not run their own plugins.

**Request Body:**
```json
{
  "skill_md": "---\nname: code-review\ndescription: ...\n---\n\n# Content...",
  "project_id": 1,
  "importance": 8
}
```

### GET /api/v1/skills/{id}/export

Export a skill to Agent Skills markdown format (SKILL.md).

**Response:**
```json
{
  "skill_md": "---\nname: code-review\ndescription: ...\n---\n\n# Content..."
}
```

---

## Graph

### GET /api/v1/graph

Get full knowledge graph for visualization. Returns all nodes and edges for the user.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `node_types` | string | all enabled types | Comma-separated list of node types to include (see below) |
| `project_id` | int | - | Filter to specific project |
| `include_entities` | bool | true | Include entity nodes (deprecated, use `node_types`) |
| `limit` | int | 100 | Max memories to include; capped at `MAX_GRAPH_LIMIT` (default 2000) |
| `offset` | int | 0 | Number of memories to skip for pagination |
| `sort_by` | string | `created_at` | Sort field: `created_at`, `updated_at`, or `importance` |
| `sort_order` | string | `desc` | Sort direction: `asc` or `desc` |
| `cross_page_edges` | bool | false | Opt in to memory-link edges that may reference nodes on other pages. See [paging and merge rules](#paging-and-merge-rules) |
| `obsolete` | string | active | `active` (default, not obsolete), `all`, or `obsolete` only; any other value returns 400. Legacy `include_obsolete=true` maps to `all` when `obsolete` is absent. Applies to the compact projection too |
| `projection` | string | - | Opt in to `compact`: one bounded whole-graph response (see below). Any other value returns 400 |
| `max_nodes` | int | 10000 | Compact mode only: bound on returned nodes, clamped to 100000. Minimum 1 |

**Node Types** (9):

| Type | Source | Gated by |
|------|--------|----------|
| `memory` | Memories | - |
| `entity` | Entities | - |
| `project` | Projects | - |
| `document` | Documents | - |
| `code_artifact` | Code artifacts | - |
| `file` | Files | `FILES_ENABLED` |
| `skill` | Skills | `SKILLS_ENABLED` |
| `plan` | Plans | `PLANNING_ENABLED` |
| `task` | Plan tasks | `PLANNING_ENABLED` |

When `node_types` is omitted, every enabled type is included. Naming a type whose feature flag is
disabled returns 400 with the flag to enable. Unknown types return 400.

**Edge Types** — 19 distinct labels appear in graph payloads (`SubgraphEdge.type`):

| Type | Connects |
|------|----------|
| `memory_link` | memory -> memory |
| `entity_memory` | entity <-> memory |
| `entity_relationship` | entity -> entity |
| `entity_project` | entity <-> project |
| `entity_file` | entity <-> file |
| `memory_project` | memory <-> project |
| `memory_document` | memory <-> document |
| `memory_code_artifact` | memory <-> code artifact |
| `memory_file` | memory <-> file |
| `memory_skill` | memory <-> skill |
| `document_project` | document -> project |
| `code_artifact_project` | code artifact -> project |
| `file_project` | file -> project |
| `skill_project` | skill -> project |
| `skill_file` | skill <-> file |
| `skill_code_artifact` | skill <-> code artifact |
| `skill_document` | skill <-> document |
| `plan_project` | plan -> project |
| `plan_task` | plan -> task |

These 19 labels are the whole payload vocabulary. The recursive traversal behind
`/api/v1/graph/subgraph` runs 36 directional branches, because most relations are walked in
both directions, and those branches collapse onto the same 19 labels. A count of traversal
branches is therefore not a count of edge types; 19 is the number a client can receive.

**Response:**
```json
{
  "nodes": [
    {
      "id": "memory_1",
      "type": "memory",
      "label": "Memory Title",
      "data": {
        "id": 1,
        "title": "Memory Title",
        "importance": 7,
        "tags": ["tag1"],
        "created_at": "2024-12-05T10:00:00Z"
      }
    },
    {
      "id": "entity_1",
      "type": "entity",
      "label": "Entity Name",
      "data": {
        "id": 1,
        "name": "Entity Name",
        "entity_type": "Individual"
      }
    },
    {
      "id": "project_1",
      "type": "project",
      "label": "Project Name",
      "data": {
        "id": 1,
        "name": "Project Name",
        "project_type": "development",
        "status": "active"
      }
    }
  ],
  "edges": [
    {
      "id": "memory_1_memory_2",
      "source": "memory_1",
      "target": "memory_2",
      "type": "memory_link"
    },
    {
      "id": "memory_1_project_1",
      "source": "memory_1",
      "target": "project_1",
      "type": "memory_project"
    }
  ],
  "meta": {
    "memory_count": 50,
    "total_memory_count": 1243,
    "offset": 0,
    "limit": 100,
    "has_more": true,
    "entity_count": 10,
    "project_count": 3,
    "document_count": 5,
    "code_artifact_count": 8,
    "file_count": 2,
    "skill_count": 1,
    "edge_count": 75,
    "memory_link_count": 25,
    "entity_relationship_count": 5,
    "entity_memory_count": 15,
    "entity_project_count": 4,
    "memory_project_count": 12,
    "document_project_count": 5,
    "code_artifact_project_count": 8,
    "memory_document_count": 3,
    "memory_code_artifact_count": 2,
    "memory_file_count": 1,
    "file_project_count": 2,
    "entity_file_count": 1,
    "memory_skill_count": 1,
    "skill_project_count": 1,
    "skill_file_count": 0,
    "skill_code_artifact_count": 0,
    "skill_document_count": 0,
    "plan_count": 2,
    "task_count": 9,
    "plan_project_count": 2,
    "plan_task_count": 9
  }
}
```

**Pagination Examples:**

```bash
# Get first 50 memories sorted by importance
GET /api/v1/graph?limit=50&sort_by=importance&sort_order=desc

# Get next page of memories
GET /api/v1/graph?limit=50&offset=50&sort_by=importance&sort_order=desc

# Filter to project and sort by creation date (oldest first)
GET /api/v1/graph?project_id=4&sort_by=created_at&sort_order=asc
```

#### Paging and merge rules

**Ordering is deterministic.** Memories are ordered by the `sort_by` field and then by a fixed
tiebreak that both databases apply identically. For `created_at` and `updated_at`, ties break by
memory id in the same direction as `sort_order`. For `importance`, ties break by `created_at`
descending and then id descending whatever `sort_order` says, so an ascending importance page still
returns the newest memory first within a tie. Two requests with the same filters and parameters
therefore return the same memories in the same order, which is what makes merging pages safe, and
it is why a client may merge pages by edge or node id without re-checking order.

**Nodes are page-scoped.** `nodes` contains only the memories on the requested page, plus the other
node types the request asked for.

**Edges follow one of two rules**, chosen by `cross_page_edges`:

| `cross_page_edges` | Rule | Endpoints |
| --- | --- | --- |
| `false` (default) | `memory_link` is emitted only when both memories are on this page | every edge endpoint is a node in the same response |
| `true` | `memory_link` is emitted when either memory is on this page | an edge may reference a memory node on another page |

The default is the original behaviour, kept so that clients which assume every edge endpoint is
present in the same response continue to work unchanged. Nothing about the response shape changes:
the same fields are present with the same meanings.

**Merge rules for `cross_page_edges=true`.** A client that wants the complete picture:

1. Page with `offset` until `meta.has_more` is false. `offset + meta.memory_count` reaches
   `meta.total_memory_count` at the same time, so either signal works.
2. Union the `nodes` arrays. Node ids are unique per node, so dedupe by `node.id`. Ordering is
   deterministic, so pages do not overlap.
3. Union the `edges` arrays and **dedupe by `edge.id`**. A link whose endpoints fall on two pages is
   emitted by both of them, so without deduplication it is counted twice. Edge ids are canonical
   (`memory_{lower_id}_memory_{higher_id}`), and direction is normalised to lower id first, so the
   same link is identical on every page that reports it.
4. Loading is complete when `meta.has_more` is false on the last page.

Node coverage and edge coverage are different guarantees and should not be confused. Fetching every
page gives every memory node and every `memory_link` whose two memories both match the request
filters. It does not give edges to memories excluded by those filters: a link to an obsolete memory,
or to a memory outside `project_id`, is never emitted, because both endpoints must satisfy the same
predicates as the node query.

```bash
# Complete crawl with cross-page edges, deduplicating by edge id
offset=0
while :; do
  page=$(GET "/api/v1/graph?limit=100&offset=$offset&cross_page_edges=true")
  merge_nodes  "$page"    # dedupe by node.id
  merge_edges  "$page"    # dedupe by edge.id
  has_more=$(jq -r '.meta.has_more' <<<"$page")
  [ "$has_more" = "true" ] || break
  offset=$((offset + 100))
done
```

With `cross_page_edges=false`, the same loop is still correct, it simply omits every link whose
endpoints land on different pages.

#### Compact projection (`projection=compact`)

Opt-in alternative for canvas clients that paint the whole graph: one bounded request returns
the whole graph once, instead of a paginated walk in which every non-memory collection repeats
on every page. Node `data` keeps only the fields clients paint or scope by (`importance`,
`project_id`, `plan_id`, `is_obsolete`, `obsolete_reason`, `obsoleted_at`, `superseded_by`,
and entity `project_ids`, each only when present, with `is_obsolete` always present on
memory nodes); edges keep `id`/`source`/`target`/`type`,
plus `data.relationship_type` on `entity_relationship` edges. `limit`/`offset` paging does not
apply in this mode. `meta.projection` is `"compact"`, `meta.totals` gives whole-collection
counts per node type, and `meta.nodes_total`/`meta.edges_total` give graph-wide totals.

When the graph has more nodes than `max_nodes`, the response is sampled rather than truncated
arbitrarily: project anchors first, then a per-type floor by degree (so rare types survive),
then a global highest-degree fill (so the connected skeleton survives). Edges are the induced
subgraph on the returned nodes. `meta.sampled` (also `meta.truncated`) is true and
`meta.has_more` is true exactly in that case, so a client must not claim completeness from a
sampled response. Deterministic tie-breaking (degree desc, type, id) makes repeated requests
at the same bound return the same sample.

```bash
GET "/api/v1/graph?projection=compact&node_types=memory,entity,project&max_nodes=10000"
```

### GET /api/v1/graph/subgraph

Get subgraph centered on a specific node using efficient CTE traversal.
This is the recommended endpoint for graph visualization with depth-limited traversal.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `node_id` | string | *required* | Center node: `memory_{id}`, `entity_{id}`, `project_{id}`, `document_{id}`, `code_artifact_{id}`, `file_{id}`, `skill_{id}`, `plan_{id}`, or `task_{id}` |
| `depth` | int | 2 | Traversal depth (1-3, clamped) |
| `node_types` | string | all enabled types | Comma-separated list of types to traverse (same 9 types and flags as above) |
| `max_nodes` | int | 200 | Maximum nodes to return; clamped to `MAX_GRAPH_LIMIT` (default 2000) |
| `obsolete` | string | active | `active` (default), `all`, or `obsolete` only, for memory traversal; any other value returns 400. Legacy `include_obsolete=true` maps to `all` when absent. The centre node itself is always returned when it exists |

**Response:**
```json
{
  "nodes": [
    {
      "id": "memory_1",
      "type": "memory",
      "depth": 0,
      "label": "Center Memory",
      "data": {...}
    },
    {
      "id": "memory_2",
      "type": "memory",
      "depth": 1,
      "label": "Linked Memory",
      "data": {...}
    }
  ],
  "edges": [...],
    "meta": {
    "center_node_id": "memory_1",
    "depth": 2,
    "node_types": ["code_artifact", "document", "entity", "file", "memory", "plan", "project", "skill", "task"],
    "max_nodes": 200,
    "memory_count": 5,
    "entity_count": 2,
    "project_count": 0,
    "document_count": 0,
    "code_artifact_count": 0,
    "file_count": 0,
    "edge_count": 6,
    "memory_link_count": 3,
    "entity_relationship_count": 1,
    "entity_memory_count": 2,
    "entity_project_count": 0,
    "memory_project_count": 0,
    "document_project_count": 0,
    "code_artifact_project_count": 0,
    "memory_document_count": 0,
    "memory_code_artifact_count": 0,
    "memory_file_count": 0,
    "file_project_count": 0,
    "entity_file_count": 0,
    "skill_count": 0,
    "memory_skill_count": 0,
    "skill_project_count": 0,
    "skill_file_count": 0,
    "skill_code_artifact_count": 0,
    "skill_document_count": 0,
    "plan_count": 0,
    "task_count": 0,
    "plan_project_count": 0,
    "plan_task_count": 0,
    "truncated": false
  }
}
```

### GET /api/v1/graph/memory/{id}

**Deprecated:** Use `/api/v1/graph/subgraph?node_id=memory_{id}` instead.

Get subgraph centered on a specific memory.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `depth` | int | 1 | Link traversal depth (1-3) |
| `obsolete` | string | active | `active` (default), `all`, or `obsolete` only, for linked memories reached during traversal; any other value returns 400. Legacy `include_obsolete=true` maps to `all` when absent. The centre memory itself is always returned |

**Response:**
```json
{
  "nodes": [...],
  "edges": [...],
  "center_memory_id": 1,
  "meta": {
    "memory_count": 5,
    "entity_count": 2,
    "edge_count": 4,
    "memory_link_count": 2,
    "entity_relationship_count": 1,
    "entity_memory_count": 1,
    "depth": 1
  }
}
```

---

## Activity

> **Experimental Feature**
>
> Activity logging is an experimental feature. The async event-driven architecture may cause
> issues with SQLite backends due to connection pooling conflicts. **If you are using SQLite
> and do not intend to use activity tracking, leave it disabled by not configuring the
> activity-related settings.** PostgreSQL users can enable this feature but please be advised it is still experimental 
>
> Known limitations:
> - SQLite in-memory mode (testing): Events may conflict with concurrent database operations

The Activity API provides read access to the activity log, which tracks all entity lifecycle events (created, updated, deleted) and optionally read/query operations.

### Configuration

Activity tracking is controlled by these settings:

| Setting | Type | Default | Description |
|---------|------|---------|-------------|
| `ACTIVITY_RETENTION_DAYS` | int | None | Days to keep events (None = forever). Cleanup happens lazily on API access. |
| `ACTIVITY_TRACK_READS` | bool | false | Track read/query operations (opt-in, can be high volume) |

### GET /api/v1/activity

List activity events with filtering and pagination.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `entity_type` | string | - | Filter by type: `memory`, `project`, `document`, `code_artifact`, `entity`, `link` |
| `action` | string | - | Filter by action: `created`, `updated`, `deleted`, `read`, `queried`, `internal` |
| `entity_id` | int | - | Filter by specific entity ID |
| `actor` | string | - | Filter by actor: `user`, `system`, `llm-maintenance` |
| `since` | datetime | - | Only events after this timestamp (ISO 8601) |
| `until` | datetime | - | Only events before this timestamp (ISO 8601) |
| `limit` | int | 50 | Results per page (1-100) |
| `offset` | int | 0 | Skip N results |

**Response:**
```json
{
  "events": [
    {
      "id": 123,
      "entity_type": "memory",
      "entity_id": 1,
      "action": "updated",
      "changes": {
        "title": {"old": "Old Title", "new": "New Title"},
        "importance": {"old": 5, "new": 8}
      },
      "snapshot": {
        "id": 1,
        "title": "New Title",
        "content": "...",
        "importance": 8
      },
      "actor": "user",
      "actor_id": null,
      "metadata": null,
      "created_at": "2026-01-06T12:00:00Z"
    }
  ],
  "total": 42,
  "limit": 50,
  "offset": 0
}
```

### GET /api/v1/activity/{entity_type}/{entity_id}

Get activity history for a specific entity.

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `entity_type` | string | Entity type: `memory`, `project`, `document`, `code_artifact`, `entity` |
| `entity_id` | int | Entity ID |

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | int | 50 | Results per page (1-100) |
| `offset` | int | 0 | Skip N results |

**Response:** Same format as GET /api/v1/activity

### Event Types

**Entity Types:**
- `memory` - Knowledge memories
- `project` - Project containers
- `document` - Long-form documents
- `code_artifact` - Code snippets
- `entity` - People, organizations, devices
- `link` - Memory-to-memory connections
- `entity_memory_link` - Entity-to-memory connections
- `entity_project_link` - Entity-to-project connections
- `entity_relationship` - Entity-to-entity relationships

**Action Types:**
- `created` - Entity was created
- `updated` - Entity was modified (includes `changes` diff)
- `deleted` - Entity was soft-deleted (obsolete)
- `read` - Entity was read (if `ACTIVITY_TRACK_READS=true`)
- `queried` - Search was performed (if `ACTIVITY_TRACK_READS=true`)
- `internal` - Internal list query behind a graph load (if `ACTIVITY_TRACK_READS=true`); snapshot carries counts only, no result ids

**Actor Types:**
- `user` - Human user action
- `system` - Automated system action
- `llm-maintenance` - LLM-based maintenance task (future)

### Changes Format

For `updated` events, the `changes` field contains a diff:

```json
{
  "changes": {
    "field_name": {
      "old": "previous value",
      "new": "current value"
    }
  }
}
```

Only modified fields are included. The `snapshot` field contains the full entity state after the change.

Created and updated events also carry `metadata.graph_patch` with the compact graph
node and edge triples derivable from the snapshot, so a client can patch its graph
without refetching. Link and entity-relationship events carry the edge triple alone.
The snapshot itself is unchanged for existing consumers.

### Link Events

Link events (`entity_type: "link"`) use `entity_id: 0` and store source/target in metadata:

```json
{
  "entity_type": "link",
  "entity_id": 0,
  "action": "created",
  "snapshot": {"source_id": 1, "target_id": 2},
  "metadata": {"source_id": 1, "target_id": 2}
}
```

### GET /api/v1/activity/stream

Stream activity events in real-time via Server-Sent Events (SSE).

Events are filtered to only those belonging to the authenticated user. Each event includes a sequence number for gap detection and client recovery.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `entity_type` | string | Filter by type (optional) |
| `action` | string | Filter by action (optional) |

**Response:** SSE stream with `text/event-stream` content type.

**Event Format:**
```
event: activity
data: {"seq": 1, "entity_type": "memory", "action": "created", "entity_id": 42, ...}

event: activity
data: {"seq": 2, "entity_type": "memory", "action": "updated", "entity_id": 42, ...}
```

**Sequence Numbers:**

Each event includes a monotonically increasing `seq` field per user. Clients should track this to detect gaps (e.g., receiving seq 45 when last seen was 42 indicates missed events).

**Gap Recovery:**

On gap detection, fetch missed events via the REST API:
```
GET /api/v1/activity?since=<last_seen_timestamp>&limit=100
```

**Configuration:**

| Setting | Type | Default | Description |
|---------|------|---------|-------------|
| `SSE_MAX_QUEUE_SIZE` | int | 1000 | Max events per subscriber queue (backpressure) |

When the queue is full, new events are dropped with a warning log. Clients can detect this via sequence gaps and resync via REST.

**Example Usage (JavaScript):**
```javascript
const events = new EventSource('/api/v1/activity/stream');
let lastSeq = 0;

events.addEventListener('activity', (e) => {
  const event = JSON.parse(e.data);

  // Gap detection
  if (lastSeq > 0 && event.seq > lastSeq + 1) {
    console.warn(`Gap detected: ${lastSeq} -> ${event.seq}`);
    // Fetch missed events via REST API
  }

  lastSeq = event.seq;
  handleEvent(event);
});
```

**Error Responses:**

| Code | Description |
|------|-------------|
| 400 | Invalid filter parameter |
| 401 | Unauthorized |
| 503 | Activity streaming not enabled (`ACTIVITY_ENABLED=false`) |

---

## Plans

### GET /api/v1/plans

List plans with optional filtering.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `project_id` | int | Filter by project |
| `external_ref` | string | Exact, user-scoped reference lookup |
| `status` | string | Filter by status: `draft`, `active`, `completed`, `archived` |
| `limit` | int | Page size, 1–100; default 20 |
| `offset` | int | Results to skip; default 0 |

**Response:**
```json
{
  "plans": [
    {
      "id": 1,
      "title": "Plan Title",
      "project_id": 1,
      "status": "draft",
      "external_ref": "github:ScottRBK/factory#42",
      "task_count": 3,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### GET /api/v1/plans/{plan_id}

Get a single plan by ID.

**Response:**
```json
{
  "id": 1,
  "title": "Plan Title",
  "project_id": 1,
  "goal": "Implement feature X",
  "context": "Background context for the plan",
  "status": "draft",
  "external_ref": "github:ScottRBK/factory#42",
  "task_count": 3,
  "created_at": "2024-12-05T10:00:00Z",
  "updated_at": "2024-12-05T10:00:00Z"
}
```

### POST /api/v1/plans

Create a new plan.

**Request Body:**
```json
{
  "title": "Plan Title",
  "project_id": 1,
  "goal": "Optional goal description",
  "context": "Optional background context",
  "status": "draft"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `title` | string | yes | Plan title |
| `project_id` | int | yes | Parent project ID |
| `goal` | string | no | Goal or objective |
| `context` | string | no | Background context |
| `external_ref` | string | no | Opaque reference unique across your plans; default null |
| `status` | string | no | Initial status (default: `draft`). Values: `draft`, `active`, `completed`, `archived` |

**Response (201):** Full plan object (see GET response above)

**Reference rules:** `external_ref` is trimmed, case-sensitive, and must contain 1–255 characters
when supplied. Multiple null references are allowed. Uniqueness covers every project and status
owned by the authenticated user; other users may reuse the same value. `source_url` remains
independent provenance, and existing plans receive no automatic reference backfill.

**Errors:** 400 for invalid references; 404 when `project_id` is not one of your projects;
409 when a reference already belongs to one of your plans.
Concurrent duplicate requests cannot both succeed. After a conflict, look up the reference alone,
without project or status filters, to include completed and archived plans. URL-encode the query
value (especially `#`, which otherwise starts a URL fragment):

```text
GET /api/v1/plans?external_ref=github%3AScottRBK%2Ffactory%2342
```

The response contains zero or one summary, including `external_ref`. Blank or overlength lookup
values return 400. Additional filters are combined with the reference filter.

### PUT /api/v1/plans/{plan_id}

Update an existing plan.

**Request Body:** (all fields optional)
```json
{
  "title": "Updated Title",
  "goal": "Updated goal",
  "context": "Updated context",
  "status": "active"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `title` | string | Updated title |
| `goal` | string | Updated goal |
| `context` | string | Updated context |
| `external_ref` | string | Replacement reference; omitted or null leaves it unchanged |
| `status` | string | New status (must be a valid transition) |

References cannot be cleared: empty or whitespace-only values are invalid. Replacing a reference
or deleting its plan releases the old value. Completing or archiving a plan retains it. Duplicate
updates return 409 and leave the whole plan unchanged.

**Plan Status Transitions:**

| From | Allowed To |
|------|------------|
| `draft` | `active`, `archived` |
| `active` | `completed`, `archived` |
| `completed` | `active` (reopen) |
| `archived` | `active` (unarchive) |

**Response:** Updated plan object

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Invalid reference |
| 404 | Plan not found |
| 409 | External reference already used by one of your plans |
| 422 | Invalid status transition |

### DELETE /api/v1/plans/{plan_id}

Delete a plan. Cascades to all tasks, criteria, and dependencies under the plan.

**Response:**
```json
{
  "success": true
}
```

---

## Tasks

### GET /api/v1/tasks

Query tasks for a plan. The `plan_id` query parameter is required.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `plan_id` | int | yes | Filter by plan |
| `state` | string | no | Filter by state: `todo`, `doing`, `waiting`, `done`, `cancelled` |
| `priority` | string | no | Filter by priority: `P0`, `P1`, `P2`, `P3` |
| `assigned_agent` | string | no | Filter by assigned agent |
| `limit` | int | no | Page size, 1–100; default 20 |
| `offset` | int | no | Results to skip; default 0 |

**Response:**
```json
{
  "tasks": [
    {
      "id": 1,
      "title": "Task Title",
      "plan_id": 1,
      "state": "todo",
      "priority": "P2",
      "assigned_agent": null,
      "version": 1,
      "criteria_met": 0,
      "criteria_total": 2,
      "blocked": false,
      "dependency_ids": [],
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

`dependency_ids` lists the tasks that each task depends on, sorted by ascending task ID. It is
the same list that `GET /api/v1/tasks/{task_id}` returns.

### GET /api/v1/tasks/resolve

Resolve up to 100 task IDs to their titles in one request. This is what a client
uses to render `dependency_ids`. It resolves any task IDs the caller owns, which may
come from several plans; dependency IDs themselves stay within a single plan.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `ids` | string | yes | Comma-separated task IDs to resolve (max 100) |

**Response:**
```json
{
  "tasks": [
    {"id": 1, "title": "Task Title"},
    {"id": 7, "title": "Blocking task"}
  ]
}
```

Results follow the requested order. An id sent twice is returned twice, in place.
Ids that are missing or owned by another user
are omitted, and the response never distinguishes those cases. Validation matches
the memories lookup: `ids` may be repeated and all occurrences are combined in
order, each id must be between 1 and 2147483647, and the combined list is limited
to 100 values. This path is matched before `/api/v1/tasks/{task_id}`.

### GET /api/v1/tasks/{task_id}

Get a single task with its criteria and dependency IDs.

**Response:**
```json
{
  "id": 1,
  "plan_id": 1,
  "title": "Task Title",
  "description": "Detailed description",
  "state": "todo",
  "priority": "P2",
  "assigned_agent": null,
  "version": 1,
  "criteria": [
    {
      "id": 1,
      "task_id": 1,
      "description": "Acceptance criterion",
      "met": false,
      "met_at": null,
      "created_at": "2024-12-05T10:00:00Z",
      "updated_at": "2024-12-05T10:00:00Z"
    }
  ],
  "dependency_ids": [2, 3],
  "created_at": "2024-12-05T10:00:00Z",
  "updated_at": "2024-12-05T10:00:00Z"
}
```

### POST /api/v1/tasks

Create a new task with optional inline criteria and dependencies.

**Request Body:**
```json
{
  "title": "Task Title",
  "plan_id": 1,
  "description": "Optional description",
  "priority": "P2",
  "assigned_agent": "agent-1",
  "criteria": [
    {"description": "Criterion 1"},
    {"description": "Criterion 2"}
  ],
  "dependency_ids": [2, 3]
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `title` | string | yes | Task title |
| `plan_id` | int | yes | Parent plan ID |
| `description` | string | no | Detailed description |
| `priority` | string | no | Priority level (default: `P2`). Values: `P0` (critical), `P1` (high), `P2` (medium), `P3` (low) |
| `assigned_agent` | string | no | Agent assigned to the task |
| `criteria` | array | no | Inline acceptance criteria to create |
| `dependency_ids` | array | no | IDs of tasks this task depends on |

**Response (201):** Full task object (see GET response above)

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Cyclic dependency detected |
| 404 | Plan or dependency task not found |
| 422 | Invalid state transition |

Successful responses (201) stay flat task objects and add `plugin_warnings` only when nonempty when
a Task Plugin is registered. Before-save rejections return 400; unavailable before-save returns 503.

### PUT /api/v1/tasks/{task_id}

Update task metadata. State changes must go through the transition endpoint.

**Request Body:** (all fields optional)
```json
{
  "title": "Updated Title",
  "description": "Updated description",
  "priority": "P1"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `title` | string | Updated title |
| `description` | string | Updated description |
| `priority` | string | Updated priority: `P0`, `P1`, `P2`, `P3` |

**Response:** Updated task object, with `plugin_warnings` only when nonempty. An update that
changes nothing skips the plugin entirely.

### DELETE /api/v1/tasks/{task_id}

Delete a task.

The `delete_task` MCP tool and the CLI (`forgetful call delete_task`) use the same service
operation.

**Response:**
```json
{
  "success": true
}
```

Successful responses add `plugin_warnings` only when nonempty. That list can contain warnings from
two sources: this task's plugin, and plan policy when the deletion auto-completes the parent plan.
Before-save rejections return 400; unavailable before-save returns 503.

### POST /api/v1/tasks/{task_id}/transition

Transition a task to a new state. Uses optimistic concurrency via the `version` field -- the request is rejected if the provided version does not match the current version.

Send a JSON object with the documented field types. Versions must be JSON integers;
booleans, fractional or integral floats, and numeric strings are rejected rather than coerced.

**Request Body:**
```json
{
  "state": "doing",
  "version": 1
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `state` | string | yes | Target state: `todo`, `doing`, `waiting`, `done`, `cancelled` |
| `version` | int | yes | Current version for optimistic concurrency |

**Task State Transitions:**

| From | Allowed To |
|------|------------|
| `todo` | `doing`, `waiting`, `cancelled` |
| `doing` | `done`, `waiting`, `todo`, `cancelled` |
| `waiting` | `todo`, `doing`, `cancelled` |
| `done` | `todo` (reopen) |
| `cancelled` | `todo` (reinstate) |

**Response:** Updated task object (version is incremented on success)

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Malformed JSON, non-object body, or missing/invalid fields |
| 404 | Task not found |
| 409 | Version mismatch (optimistic concurrency conflict) |
| 422 | Invalid state transition, or unmet dependencies block the transition |

### POST /api/v1/tasks/{task_id}/claim

Claim a task by assigning an agent and transitioning it to `doing`. Uses optimistic concurrency via the `version` field.

Send a JSON object with a string `agent_id` and a JSON integer `version`.
Other values are rejected rather than converted to an identifier or version.

**Request Body:**
```json
{
  "agent_id": "agent-1",
  "version": 1
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `agent_id` | string | yes | Identifier of the claiming agent |
| `version` | int | yes | Current version for optimistic concurrency |

**Response:** Updated task object (state set to `doing`, `assigned_agent` set, version incremented),
with `plugin_warnings` only when nonempty. A claim fires the Task Plugin as a claim whose
`proposed` carries both the new state and the agent.

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Malformed JSON, non-object body, or missing/invalid fields |
| 404 | Task not found |
| 409 | Version mismatch (optimistic concurrency conflict) |
| 422 | Invalid state transition, or unmet dependencies block the claim |

---

## Criteria

### POST /api/v1/tasks/{task_id}/criteria

Add an acceptance criterion to a task.

**Request Body:**
```json
{
  "description": "Acceptance criterion description"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `description` | string | yes | Criterion description |

**Response (201):**
```json
{
  "id": 1,
  "task_id": 1,
  "description": "Acceptance criterion description",
  "met": false,
  "met_at": null,
  "created_at": "2024-12-05T10:00:00Z",
  "updated_at": "2024-12-05T10:00:00Z"
}
```

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Task Plugin rejected the criterion |
| 404 | Task not found |
| 422 | Task is in a state that does not allow adding criteria |
| 503 | Task Plugin before-save handler unavailable |

With a Task Plugin registered, the 201 body also carries `plugin_warnings`, and only when it has
content. The same applies to the criterion and dependency responses below.

### PUT /api/v1/criteria/{criterion_id}

Update a criterion (e.g., mark it as met).

**Request Body:** (all fields optional)
```json
{
  "description": "Updated description",
  "met": true
}
```

| Field | Type | Description |
|-------|------|-------------|
| `description` | string | Updated description |
| `met` | bool | Whether the criterion has been met |

**Response:** Updated criterion object, with `plugin_warnings` when a Task Plugin returned any.

| Code | Condition |
|------|-----------|
| 400 | Task Plugin rejected the update |
| 404 | Criterion not found |
| 503 | Task Plugin before-save handler unavailable |

### DELETE /api/v1/criteria/{criterion_id}

Delete an acceptance criterion.

**Response:**
```json
{
  "success": true
}
```

`plugin_warnings` appears only when a Task Plugin returned any.

| Code | Condition |
|------|-----------|
| 400 | Task Plugin rejected the deletion |
| 404 | Criterion not found |
| 503 | Task Plugin before-save handler unavailable |

---

## Dependencies

### POST /api/v1/tasks/{task_id}/dependencies

Add a dependency, declaring that `task_id` depends on another task.

Send a JSON object with a JSON integer `depends_on_task_id`. Booleans, floats,
and numeric strings are rejected rather than converted to a different task ID.

**Request Body:**
```json
{
  "depends_on_task_id": 2
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `depends_on_task_id` | int | yes | ID of the task that must complete first |

**Response (201):**
```json
{
  "id": 1,
  "task_id": 1,
  "depends_on_task_id": 2,
  "created_at": "2024-12-05T10:00:00Z"
}
```

`plugin_warnings` appears only when a Task Plugin returned any.

**Error Responses:**

| Code | Condition |
|------|-----------|
| 400 | Malformed JSON, non-object body, missing/invalid fields, cyclic dependency, task depends on itself, or Task Plugin rejection |
| 404 | Task not found |
| 503 | Task Plugin before-save handler unavailable |

### DELETE /api/v1/tasks/{task_id}/dependencies/{depends_on_task_id}

Remove a dependency between two tasks.

**Response:**
```json
{
  "success": true
}
```

`plugin_warnings` appears only when a Task Plugin returned any.

| Code | Condition |
|------|-----------|
| 400 | Task Plugin rejected the removal |
| 404 | Dependency not found |
| 503 | Task Plugin before-save handler unavailable |

---

## Error Responses

All error responses follow this format:

```json
{
  "error": "Error message describing what went wrong"
}
```

For validation errors (400), the error may contain detailed field-level errors:

```json
{
  "error": [
    {
      "loc": ["body", "title"],
      "msg": "field required",
      "type": "value_error.missing"
    }
  ]
}
```

A message for a string that is too long also states the length that was sent, for example
`"String should have at most 2000 characters (got 2409)"`. MCP tool validation errors
include the same message, and so do CLI errors.


### Plan write policy and secondary task outcomes

An administrator may configure the [Plan Plugin](configuration.md#plan-plugin).
Plan create/update/delete and task transition/delete retain their existing flat
successful payloads and add `plugin_warnings` only when nonempty. Plan create
remains 201; updates and deletions remain 200. Direct policy rejection returns
400, unavailable policy 503, and an incompatible plan-state change during a
before-handler await 409. Existing input validation 400, missing 404, conflicts
409 and invalid state transition 422 remain distinct.

A task can already be committed when automatic parent completion is rejected or
unavailable. Its successful response then includes `plan_auto_completion_rejected`
or `plan_auto_completion_unavailable`; do not retry the task as if it failed.
Warn mode can complete the parent with a warning. Other post-commit failures and
genuine cancellation retain existing propagation; inspect persisted state before
retrying. Read/list results and stored state contain no transient warnings.
Plan/task deletion is also available through the `delete_plan` and `delete_task` MCP tools;
database cascades do not dispatch per-row hooks.

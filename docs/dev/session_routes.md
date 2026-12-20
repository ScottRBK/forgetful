# Session route design

The first agent workflow is to find a previous coding session for a project, inspect its metadata, then read a portion of its history. A client that already has ACP data should also be able to create the session and append records across multiple turns. Choosing how a harness collects that data is a separate decision.

The REST, MCP, CLI, storage and seeded recall stages are implemented. The [API reference](../api_reference.md#sessions) records the shipped schemas, limits and authorization rules. The native capture walkthrough still depends on a producer.

## Feature toggle

Add `SESSIONS_ENABLED`, defaulting to `false` like files, skills and planning. Read it at startup and publish its value as `capabilities.sessions` at `GET /.well-known`. Document it alongside the [existing feature settings](../configuration.md#skills_enabled).

When enabled, bootstrap constructs the session repository and service, the server mounts all eight REST operations, and the registry exposes the four session reads to authorized MCP and CLI callers. When disabled, session routes return 404 and those tools are absent from discovery and execution. The remote CLI follows the server's setting; the local CLI follows its own instance setting. Apply schema migrations normally so switching the flag off and back on preserves stored sessions.

## How requests reach the service

| Caller | Existing Forgetful pattern to reuse |
| --- | --- |
| REST client | A FastMCP custom HTTP route resolves the user, validates the request and calls the service. See the [project routes](../../app/routes/api/projects.py). |
| MCP agent | Register the four read operations in the `session` category. Agents discover, inspect and execute them through the existing three [meta-tools](../../app/routes/mcp/meta_tools.py). Each adapter resolves the user and calls the service. |
| Local CLI | A verb calls [ToolExecutor](../../app/protocols/executor.py). The [local executor](../../app/routes/cli/local_executor.py) runs the registered tool in process using the default user and instance tool permissions. |
| Remote CLI | The same verb uses the [remote executor](../../app/routes/cli/remote_executor.py) to call the deployment over MCP. The [parser](../../app/routes/cli/parser.py) already handles `--server`, `FORGETFUL_SERVER` and `--local`. |

Use one `SessionService` for all four paths. The generic `forgetful call <tool> --args '<json>'` works when a tool is registered. A dedicated CLI verb adds argument handling and human-readable output.

## Operations

All HTTP paths below start with `/api/v1/sessions`. The path parameter `{id}` is Forgetful's integer session ID. The harness's opaque `info.sessionId` stays in ACP metadata.

| Operation | HTTP | Registry tool | CLI |
| --- | --- | --- | --- |
| Create or recover a session ID | `POST` (collection) | — | — |
| Find sessions | `GET` (collection) | `list_sessions` | `session list --project <id-or-name>` |
| Read full metadata | `GET /{id}` | `get_session` | `session get <id>` |
| Update metadata or project membership | `PUT /{id}` | — | — |
| Append a batch of ACP records | `POST /{id}/records` | — | — |
| Page through records | `GET /{id}/records` | `list_session_records` | `session records <id>` |
| Read reconstructed turns | `GET /{id}/turns` | `list_session_turns` | `session turns <id> --latest 2` |
| Delete a session and its records | `DELETE /{id}` | — | — |

Register the collection at `/api/v1/sessions` like the existing project collection. Create, update, append and delete are REST-only. Keeping them out of the registry also keeps them out of generic CLI calls and MCP execution. Hooks, native file parsing and bulk import remain separate producer work.

## Service contracts

- **Identity and metadata.** Create accepts the existing [SessionCreate](../../app/models/session_models.py) and returns the internal ID plus a `created` flag (HTTP 201 for new, 200 for existing). Enforce uniqueness on owner, source namespace and native session ID. A repeated create recovers the ID without overwriting later edits. Update may supply a complete ACP `info` object or replace `project_ids`. Omission preserves the field and an empty project list clears membership. Owner and native identity are immutable. Check access to referenced projects. Deleting a project removes its association, while deleting a session removes its records and associations.
- **Discovery.** Return lightweight session list entries with internal ID, title if known, a short user-prompt preview, working directory, agent, project IDs and timestamps. Support optional project, working directory and agent filters. Use the existing list convention of `limit` (default 20, max 100), `offset` and a filtered total. Define the default order as most recently changed in Forgetful, with ID as a tie-breaker. A successful append of new records advances that timestamp. Expose source `updatedAt` separately so an agent can distinguish a recently imported session from a recently active one.
- **Appending.** Accept `{"records": [...]}` for a stored session. Reuse the [SessionCapture](../../app/models/session_models.py) checks against the stored native ID so a prompt or update cannot be attached to the wrong session. Commit the whole batch in one transaction. Within a session, an identical retry of `(stream_id, record_id)` returns an already-present count. Different content or record metadata for that key is a conflict (HTTP 409) and rolls back the batch. Enforce uniqueness in the database for concurrent callers. Return inserted and already-present counts. Preserve raw ACP JSON, including extensions.
- **Reading history.** Keep `get_session` metadata-only. Page records using an opaque cursor in stable per-session append order and allow filtering by stream. Offer newest-first for agents catching up on the last turn. Preserve each stream's source `sequence`, optional `occurred_at`, and Forgetful's `recorded_at` in the response. Append order describes receipt and can differ from event order. Present short payload previews by default, with an explicit full-payload option. Bound both record count and encoded bytes, mark previews as such, and ensure any accepted individual record can be retrieved in full. An ACP chunk or tool patch remains an individual record.
- **Turns.** Reconstruct a bounded page of turns from prompts, message chunks, tool updates, and results. Include the latest observed tool state, stop reason when known, and references to the source records. Mark incomplete or ambiguously correlated turns as partial. A single tool update does not establish the missing prompt or the outcome of the turn.
- **Authorization.** All service operations take the resolved user ID and scope every lookup and mutation to that owner. Use the same missing-resource response for absent and foreign IDs. Map the four registry reads to `read:sessions`. Restrict HTTP mutations to trusted writers. In authenticated deployments the producer needs write authority the agent's credential lacks, including when the agent can make raw HTTP requests. Implement this check in HTTP authorization, including on an auth-cache hit; excluding tools from the registry only controls the MCP and CLI surfaces. See the [HTTP identity helper](../../app/middleware/auth.py) and [existing scope contract](../configuration.md#authentication-scopes-and-forgetful-tool-permissions).

## Implementation order

1. Build the service and repository protocol around create, append, list, get and read records and turns. Add SQLite and PostgreSQL implementations and Alembic migrations for sessions, records and project associations. Validate ACP at the write boundary and preserve stored JSON on reads so a future SDK upgrade cannot strand historical records.
2. Wire the service, HTTP routes and four read-only MCP adapters behind `SESSIONS_ENABLED`. Test both flag states across bootstrap, capability discovery, REST, MCP and CLI, including access to saved sessions after re-enabling. Cover update and delete through HTTP, with a transaction for each mutation. Publish schemas and limits in the tool and HTTP documentation.
3. Add the four CLI read verbs and the session lookup workflow to the [recall skill](../../skills/forgetful-recall/SKILL.md). Verify both local and remote CLI reads.

The acceptance tests should include a partial turn followed by a second append, overlapping retries, a conflict midway through a batch, concurrent appends, pagination across appends, and a large tool result. Run the storage cases on both databases. Check owner isolation, project access, refusal of HTTP writes with a read-only credential (including a cached identity), and absence of mutations from tool discovery and execution.

## OpenCode walkthrough

The [UAT harness](../../test_harness/README.md) runs OpenCode through AgentShell in a container. It exercises the CLI against a throwaway Forgetful server. The [runner](../../test_harness/docker/runner.py) saves normalized events for reviewing the walkthrough; tool-use events contain tool names and omit the raw ACP patch payloads needed for replay.

1. **Fixture available now.** The [synthetic previous session](../../test_harness/fixtures/session_recall.json) is host-side test input in the existing `SessionCapture` format. It has an untitled session, a prompt, a failed test tool call, a result patch and a next step split over message chunks.
2. **Recall UAT once the routes land.** Start the throwaway server with `SESSIONS_ENABLED=true` and check `capabilities.sessions` before seeding. In host setup, create a throwaway project, attach its real ID to the fixture session, POST the session, then POST its records using the returned ID. In the recall walkthrough, give a fresh OpenCode agent only the project name and ask which test failed and what to try next. Check its answer and cited record IDs against the host fixture and observed CLI calls. Keep the fixture and expected answer outside the container mounts. Test direct MCP reads and HTTP authorization in the endpoint suites; the current walkthrough exercises remote CLI and runs with auth disabled.
3. **Live capture UAT once a producer exists.** Run a real OpenCode turn with the hook, extension or other chosen producer enabled. Then have a fresh agent recover that turn from Forgetful. Compare the native session ID and observed prompt, tool outcome and next step. This exercises the producer as well as recall.

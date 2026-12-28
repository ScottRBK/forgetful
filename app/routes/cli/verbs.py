"""Curated CLI verbs: friendly flags mapped onto registry tool arguments.

Every verb goes through the ToolExecutor seam, so it works identically against the
in-process runtime and a remote deployment by construction. Payloads are normalized
with to_jsonable first because local execution returns pydantic models while remote
execution returns plain dicts.
"""
from typing import Any

from app.routes.cli.render import (
    render_memory_detail,
    render_memory_lines,
    render_project_lines,
    render_result,
    to_jsonable,
)

DEFAULT_SAVE_CONTEXT = "Saved from the Forgetful CLI"


class CliError(Exception):
    """User-facing verb failure; the command runner maps it onto exit code 1."""


async def resolve_project(executor, value: str) -> int:
    """Resolve a -p/--project value: numeric ids pass through, names via list_projects."""
    if value.isdigit():
        return int(value)

    listing = to_jsonable(await executor.execute("list_projects", {}))
    projects = listing.get("projects", [])
    for project in projects:
        if project["name"].lower() == value.lower():
            return project["id"]

    names = ", ".join(sorted(project["name"] for project in projects)) or "none"
    raise CliError(f"Unknown project '{value}'. Available projects: {names}")


async def run(executor, args) -> tuple[Any, str]:
    """Execute a curated verb; returns (json payload, human rendering)."""
    if args.command == "session":
        return await _session(executor, args)
    if args.command == "project":
        return await _project_list(executor)

    handler = {
        "search": _memory_search,
        "save": _memory_save,
        "get": _memory_get,
        "recent": _memory_recent,
    }[args.memory_command]
    return await handler(executor, args)


async def _memory_search(executor, args) -> tuple[Any, str]:
    arguments: dict[str, Any] = {
        "query": args.query,
        "query_context": args.context,
    }
    if args.limit is not None:
        arguments["k"] = args.limit
    if args.project:
        arguments["project_ids"] = [await resolve_project(executor, args.project)]

    payload = to_jsonable(await executor.execute("query_memory", arguments))
    return payload, render_memory_lines(payload.get("primary_memories", []))


async def _memory_save(executor, args) -> tuple[Any, str]:
    arguments: dict[str, Any] = {
        "title": args.title,
        "content": args.content,
        "context": DEFAULT_SAVE_CONTEXT,
        "keywords": [],
        "tags": [],
        "importance": args.importance,
    }
    if args.project:
        arguments["project_ids"] = [await resolve_project(executor, args.project)]

    payload = to_jsonable(await executor.execute("create_memory", arguments))
    lines = [f"Created memory {payload['id']}: {payload['title']}"]
    lines.extend(f"Warning: {warning['message']}" for warning in payload.get("plugin_warnings", []))
    return payload, "\n".join(lines)


async def _memory_get(executor, args) -> tuple[Any, str]:
    payload = to_jsonable(await executor.execute("get_memory", {"memory_id": args.memory_id}))
    return payload, render_memory_detail(payload)


async def _memory_recent(executor, args) -> tuple[Any, str]:
    arguments: dict[str, Any] = {"limit": args.limit}
    if args.project:
        arguments["project_ids"] = [await resolve_project(executor, args.project)]

    payload = to_jsonable(await executor.execute("get_recent_memories", arguments))
    return payload, render_memory_lines(payload.get("memories", []))


async def _project_list(executor) -> tuple[Any, str]:
    payload = to_jsonable(await executor.execute("list_projects", {}))
    return payload, render_project_lines(payload.get("projects", []))

async def _session(executor, args):
    tool = {"list": "list_sessions", "get": "get_session", "records": "list_session_records",
            "turns": "list_session_turns"}[args.session_command]
    fields = ("session_id", "cwd", "agent", "stream_id", "limit", "offset", "newest_first", "full", "cursor")
    arguments = {key: getattr(args, key) for key in fields if getattr(args, key, None) is not None}
    if getattr(args, "project", None):
        arguments["project_id"] = await resolve_project(executor, args.project)
    if getattr(args, "latest", None) is not None:
        arguments.update(limit=args.latest, newest_first=True)
    payload = to_jsonable(await executor.execute(tool, arguments))
    if args.session_command == "list":
        lines = [f"{row['id']}  {row['title'] or row['prompt_preview'] or '(untitled)'}  {row['cwd']}"
                 for row in payload["sessions"]]
        return payload, "\n".join([*lines, f"{payload['total']} matching sessions"])
    return payload, render_result(payload, as_json=False)

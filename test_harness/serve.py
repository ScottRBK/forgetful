"""Launch the real server with a host-side observer for the recall walkthrough."""

import json
from pathlib import Path

from fastmcp.server.middleware import Middleware

import main


class RecallObserver(Middleware):
    async def on_call_tool(self, context, call_next):
        result = await call_next(context)
        message = context.message
        if message.name != "execute_forgetful_tool" or result.is_error:
            return result
        args = message.arguments or {}
        tool = args.get("tool_name")
        if tool in {"list_sessions", "list_session_records", "list_session_turns"}:
            data = result.structured_content or {}
            raw_id = args.get("arguments", {}).get("session_id")
            evidence = {
                "tool": tool,
                "session_id": int(raw_id) if raw_id is not None else None,
                "found": [r["id"] for r in data.get("sessions", [])],
            }
            with Path("session-reads.jsonl").open("a") as audit:
                audit.write(json.dumps(evidence) + "\n")
        return result


if __name__ == "__main__":
    main.mcp.add_middleware(RecallObserver())
    main.cli()

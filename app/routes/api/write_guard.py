"""REST write gate.

``REST_WRITES_ENABLED`` gates the REST routes only and is not a security boundary.
``/mcp`` is served on the same HTTP listener and is not gated, so with authentication
disabled anyone who can reach the server can still write through MCP. MCP and the CLI
deliberately bypass the gate because they are the operator's own tooling. Operators who
want genuinely read-only access must configure authentication and issue read-scoped
tokens; the flag alone does not provide it. The check lives here rather than in the
write plugin, which cannot see a transport.
"""

import functools
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config.settings import settings

WRITES_DISABLED_ERROR = "Writes are disabled on this instance"


def writes_disabled_response() -> JSONResponse:
    """The refusal returned by every guarded REST write."""
    return JSONResponse({"error": WRITES_DISABLED_ERROR}, status_code=403)


def writes_enabled_only(
    handler: Callable[[Request], Awaitable[Response]],
) -> Callable[[Request], Awaitable[Response]]:
    """Refuse a REST write while ``REST_WRITES_ENABLED`` is false.

    Applied beneath ``@mcp.custom_route``. The check runs before the handler reads a
    body, authenticates, provisions a user or calls a service, so a refused request
    leaves no row, no plugin invocation and no activity event behind.
    """

    @functools.wraps(handler)
    async def guarded(request: Request) -> Response:
        if not settings.REST_WRITES_ENABLED:
            return writes_disabled_response()
        return await handler(request)

    return guarded

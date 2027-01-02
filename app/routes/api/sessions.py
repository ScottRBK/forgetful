"""HTTP reads and trusted-writer operations for ACP sessions."""

from functools import wraps

from fastmcp import FastMCP
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config.settings import settings
from app.exceptions import ConflictError, NotFoundError
from app.middleware.auth import get_user_from_request
from app.models.session_models import (
    MAX_BODY_BYTES,
    RecordQuery,
    SessionAppend,
    SessionCreate,
    SessionListQuery,
    SessionUpdate,
    TurnQuery,
)
from app.routes.api.params import parse_path_int
from app.routes.api.write_guard import writes_disabled_response
from app.utils.validation_errors import validation_errors


class _BodyTooLarge(ValueError):
    pass


async def _body(request, model):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise _BodyTooLarge("Request body exceeds 4 MiB")
        body.extend(chunk)
    return model.model_validate_json(body)


def register(mcp: FastMCP):
    def route(path, method):
        def decorate(handler):
            @wraps(handler)
            async def endpoint(request: Request):
                # REST write gate precedes authentication and scope handling: a disabled
                # instance refuses with 403 before revealing whether an id exists.
                # Reads stay reachable.
                if method != "GET" and not settings.REST_WRITES_ENABLED:
                    return writes_disabled_response()
                try:
                    action = "read" if method == "GET" else "write"
                    user = await get_user_from_request(
                        request,
                        mcp,
                        required_scope=f"{action}:sessions",
                        explicit_token_scope=(action == "write"),
                    )
                except ValueError as exc:
                    return JSONResponse({"error": str(exc)}, 401)
                except PermissionError as exc:
                    return JSONResponse({"error": str(exc)}, 403)
                try:
                    params = {}
                    if "session_id" in request.path_params:
                        session_id = parse_path_int(request, "session_id")
                        if not 0 < session_id <= 2147483647:
                            raise NotFoundError("Session not found")
                        params["session_id"] = session_id
                    return await handler(request, mcp.session_service, user.id, **params)
                except NotFoundError as exc:
                    return JSONResponse({"error": str(exc)}, 404)
                except ConflictError as exc:
                    return JSONResponse({"error": str(exc)}, 409)
                except _BodyTooLarge as exc:
                    return JSONResponse({"error": str(exc)}, 413)
                except ValidationError as exc:
                    return JSONResponse(
                        {"error": validation_errors(exc, include_input=False, include_context=False)}, 400,
                    )
                except ValueError as exc:
                    return JSONResponse({"error": str(exc)}, 400)

            return mcp.custom_route("/api/v1/sessions" + path, methods=[method])(endpoint)

        return decorate

    @route("", "POST")
    async def create_session(request, service, owner):
        result = await service.create(owner, await _body(request, SessionCreate))
        return JSONResponse(result, 201 if result["created"] else 200)

    @route("", "GET")
    async def list_sessions(request, service, owner):
        return JSONResponse(await service.list_sessions(owner, SessionListQuery(**request.query_params)))

    @route("/{session_id}", "GET")
    async def get_session(request, service, owner, session_id):
        return JSONResponse(await service.get(owner, session_id))

    @route("/{session_id}", "PUT")
    async def update_session(request, service, owner, session_id):
        return JSONResponse(await service.update(owner, session_id, await _body(request, SessionUpdate)))

    @route("/{session_id}", "DELETE")
    async def delete_session(request, service, owner, session_id):
        await service.delete(owner, session_id)
        return Response(status_code=204)

    @route("/{session_id}/records", "POST")
    async def append_session_records(request, service, owner, session_id):
        return JSONResponse(await service.append(owner, session_id, await _body(request, SessionAppend)))

    @route("/{session_id}/records", "GET")
    async def list_session_records(request, service, owner, session_id):
        return JSONResponse(
            await service.list_records(owner, session_id, RecordQuery(**request.query_params)),
        )

    @route("/{session_id}/turns", "GET")
    async def list_session_turns(request, service, owner, session_id):
        return JSONResponse(await service.list_turns(owner, session_id, TurnQuery(**request.query_params)))

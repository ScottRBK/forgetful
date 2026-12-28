"""The session registry surface is deliberately read-only."""

from pydantic import BaseModel, Field

from app.middleware.auth import get_user_from_auth
from app.models.session_models import RecordQuery, SessionListQuery, TurnQuery
from app.models.tool_registry_models import ToolCategory, ToolParameter


class _SessionId(BaseModel):
    session_id: int = Field(gt=0, le=2147483647)


def register_session_tools(registry, service):
    async def list_sessions(ctx, **arguments):
        return await service.list_sessions((await get_user_from_auth(ctx)).id, SessionListQuery(**arguments))

    async def get_session(ctx, session_id):
        return await service.get(
            (await get_user_from_auth(ctx)).id, _SessionId(session_id=session_id).session_id,
        )

    async def list_session_records(ctx, session_id, **arguments):
        sid = _SessionId(session_id=session_id).session_id
        return await service.list_records((await get_user_from_auth(ctx)).id, sid, RecordQuery(**arguments))

    async def list_session_turns(ctx, session_id, **arguments):
        sid = _SessionId(session_id=session_id).session_id
        return await service.list_turns((await get_user_from_auth(ctx)).id, sid, TurnQuery(**arguments))

    descriptions = {
        "session_id": "Internal Forgetful session ID from list_sessions.",
        "project_id": "Filter by Forgetful project ID.",
        "agent": "Exact source agent name.",
        "cwd": "Exact source working directory.",
        "limit": "Maximum items per page.",
        "offset": "Number of matching sessions to skip.",
        "stream_id": "Limit history to one source stream.",
        "cursor": "Continuation from next_cursor with the same stream and ordering.",
        "newest_first": "Start with the most recently appended history.",
        "full": "Return complete ACP payloads in place of short previews.",
    }
    for handler, models, description, returns in [
        (
            list_sessions,
            [SessionListQuery],
            "Find previous agent sessions by project, directory or agent.",
            "sessions, total, limit and offset",
        ),
        (
            get_session,
            [_SessionId],
            "Read session metadata, ACP info and project membership.",
            "Full session metadata",
        ),
        (
            list_session_records,
            [_SessionId, RecordQuery],
            "Read ordered ACP records, with previews by default.",
            "records and next_cursor",
        ),
        (
            list_session_turns,
            [_SessionId, TurnQuery],
            "Read reconstructed turns with messages, tool outcomes and source references.",
            "turns and next_cursor",
        ),
    ]:
        parameters = []
        for model in models:
            schema = model.model_json_schema()
            for name, spec in schema["properties"].items():
                options = spec.get("anyOf", [spec])
                parameters.append(
                    ToolParameter(
                        name=name,
                        type=options[0]["type"],
                        required=name in schema.get("required", []),
                        description=descriptions[name],
                        default=spec.get("default"),
                        json_schema=spec,
                    ),
                )
        registry.register(
            name=handler.__name__,
            category=ToolCategory.SESSION,
            description=description,
            returns=returns,
            parameters=parameters,
            implementation=handler,
        )

"""Session operations and bounded, source-linked views over immutable ACP records."""

import base64
import hashlib
from dataclasses import dataclass, field

from app.models.session_models import (
    MAX_BODY_BYTES,
    MAX_RECORD_BYTES,
    RecordQuery,
    SessionAppend,
    SessionCreate,
    SessionListQuery,
    SessionUpdate,
    TurnQuery,
    wire_json,
)
from app.protocols.session_protocol import SessionRepository


def _check_key(value):
    if len(wire_json(value)) > 900:
        raise ValueError("Session and record identity components are limited to 900 encoded bytes")


def _cursor_prefix(session_id, view, query):
    binding = wire_json([session_id, view, query.stream_id, query.newest_first])
    return hashlib.sha256(binding.encode()).hexdigest()[:24]


def _decode(cursor, prefix, count):
    try:
        token = base64.b64decode(cursor, altchars=b"-_", validate=True).decode("ascii")
        scope, *fields = token.split(".")
        if scope == prefix and len(fields) == count and all(f.isdecimal() for f in fields):
            values = tuple(int(f) for f in fields)
            if all(v <= 2**63 - 1 for v in values):
                return values
    except (ValueError, UnicodeError):
        pass
    raise ValueError("Invalid cursor for this session history view")


def _next(prefix, *fields):
    return base64.urlsafe_b64encode(".".join([prefix, *map(str, fields)]).encode()).decode()


@dataclass(eq=False)
class _Turn:
    records: list[dict] = field(default_factory=list)
    request_id: str | int | None = None
    ambiguous: bool = False


_SESSION_UPDATES = {
    "available_commands_update",
    "session_info_update",
    "current_mode_update",
    "config_option_update",
    "usage_update",
    "notice",
    "prompt_suggestions_update",
    "cursor_update",
}


def _stream_turns(records):
    """Correlate one stream in source order, retaining ambiguous events separately."""
    records = [
        r
        for r in records
        if r["kind"] != "update" or r["payload"]["update"]["sessionUpdate"] not in _SESSION_UPDATES
    ]
    sequences = [r["sequence"] for r in records]
    known = [n for n in sequences if n is not None]
    consistent = len(set(known)) == len(known)
    if consistent and len(known) == len(records):
        records = sorted(records, key=lambda r: r["sequence"])
    elif known != sorted(known):
        consistent = False

    # A new prompt starts a new turn. Keep an older one eligible for unkeyed
    # notifications only when later keyed evidence actually shows overlap.
    last_prompt = {}
    confirmed_through = {}
    for pos, record in enumerate(records):
        rid = record["request_id"]
        if rid is None:
            continue
        if record["kind"] == "prompt":
            last_prompt[rid] = record["id"]
        if rid in last_prompt:
            confirmed_through[last_prompt[rid]] = pos
        if record["kind"] in {"result", "error"}:
            last_prompt.pop(rid, None)

    pending = []
    groups = {}
    for pos, record in enumerate(records):
        rid = record["request_id"]
        candidates = pending if rid is None else [t for t in pending if t.request_id == rid]
        if rid is not None and not candidates and len(pending) == 1 and pending[0].request_id is None:
            candidates = pending
        if record["kind"] == "prompt":
            pending[:] = [t for t in pending if confirmed_through.get(t.records[0]["id"], -1) >= pos]
            turn = _Turn(request_id=rid)
            pending.append(turn)
        elif len(candidates) == 1:
            turn = candidates[0]
        elif len(candidates) > 1:
            turn = _Turn(request_id=rid, ambiguous=True)
            for other in candidates:
                other.ambiguous = True
        else:
            turn = _Turn(request_id=rid)
            pending.append(turn)
        turn.records.append(record)
        if rid is not None:
            turn.request_id = rid
        if record["kind"] in {"result", "error"} and turn in pending:
            pending.remove(turn)
        turn.ambiguous |= not consistent
        groups[record["id"]] = turn
    return groups


def _group_turns(records, newest_first, more):
    # Correlate forward, then present complete groups in the requested receipt order.
    streams = {}
    for record in reversed(records) if newest_first else records:
        streams.setdefault(record["stream_id"], []).append(record)
    groups = {}
    for stream in streams.values():
        groups.update(_stream_turns(stream))
    visible_records = [r for r in records if r["id"] in groups]
    ordered = [groups[r["id"]] for r in visible_records]
    window_end = records[-1]["id"] if records else 0
    if more and ordered:
        # Defer a trailing group to the next window when it can fit there intact.
        tail = ordered[-1].records
        boundary = tail[0]["kind"] == "prompt" if newest_first else tail[-1]["kind"] in {"result", "error"}
        if not boundary:
            # Last prefix across which no group straddles the cut (interleaved streams).
            last = {group: i for i, group in enumerate(ordered)}
            end = cut = 0
            for i, group in enumerate(ordered[:-1]):
                end = max(end, last[group])
                if end == i:
                    cut = i + 1
            if cut:
                ordered = ordered[:cut]
                window_end = visible_records[cut - 1]["id"]
    return list(dict.fromkeys(ordered)), window_end


def _merge_chunk(blocks, block, adjacent):
    if adjacent and block.get("type") == "text" and blocks and blocks[-1].get("type") == "text":
        blocks[-1]["text"] += block["text"]
    else:
        blocks.append(dict(block))


def _turn_view(turn):
    records = turn.records
    messages = []
    prompts = []
    user_chunks = []
    tools = {}
    stop = error = None
    refs = []
    missing_tool_start = False
    previous = None
    for record in records:
        payload = record["payload"]
        refs.append({"id": record["id"], "record_id": record["record_id"]})
        chunk_identity = None
        if record["kind"] == "prompt":
            prompts.extend(payload["prompt"])
        elif record["kind"] == "error":
            error = payload
        elif record["kind"] == "result":
            stop = payload.get("stopReason")
        else:
            patch = payload["update"]
            variant = patch["sessionUpdate"]
            chunk_identity = (variant, patch.get("messageId"))
            if variant == "agent_message_chunk":
                _merge_chunk(messages, patch["content"], previous == chunk_identity)
            elif variant == "user_message_chunk":
                _merge_chunk(user_chunks, patch["content"], previous == chunk_identity)
            if variant in {"tool_call", "tool_call_update"}:
                key = patch["toolCallId"]
                if variant == "tool_call_update" and key not in tools:
                    missing_tool_start = True
                tools.setdefault(key, {}).update(
                    {k: v for k, v in patch.items() if k != "sessionUpdate" and v is not None},
                )
        previous = chunk_identity
    return {
        "stream_id": records[0]["stream_id"],
        "request_id": turn.request_id,
        "partial": (
            turn.ambiguous
            or missing_tool_start
            or records[0]["kind"] != "prompt"
            or records[-1]["kind"] not in {"result", "error"}
        ),
        "prompt": prompts or user_chunks,
        "messages": messages,
        "tools": list(tools.values()),
        "stop_reason": stop,
        "error": error,
        "records": refs,
    }


class SessionService:
    def __init__(self, repository: SessionRepository):
        self.repository = repository

    async def create(self, owner, data: SessionCreate):
        if len(data.source.agent_name) > 256 or len(data.info["cwd"]) > 4096:
            raise ValueError("Agent name exceeds 256 characters or cwd exceeds 4096 characters")
        _check_key(data.source.namespace)
        _check_key(data.info["sessionId"])
        if len(wire_json(data.model_dump(mode="json"))) > MAX_BODY_BYTES:
            raise ValueError("Session metadata exceeds 4 MiB")
        return await self.repository.create(owner, data)

    async def update(self, owner, session_id, data: SessionUpdate):
        if data.info and len(data.info["cwd"]) > 4096:
            raise ValueError("cwd exceeds 4096 characters")
        if len(wire_json(data.model_dump(mode="json"))) > MAX_BODY_BYTES:
            raise ValueError("Session metadata exceeds 4 MiB")
        return await self.repository.update(owner, session_id, data)

    async def append(self, owner, session_id, data: SessionAppend):
        total = 0
        for record in data.records:
            _check_key(record.stream_id)
            _check_key(record.record_id)
            size = len(wire_json(record.model_dump(mode="json")))
            if size > MAX_RECORD_BYTES:
                raise ValueError("Record exceeds 256 KiB")
            total += size
        if total > MAX_BODY_BYTES:
            raise ValueError("Record batch exceeds 4 MiB")
        return await self.repository.append(owner, session_id, data)

    async def delete(self, owner, session_id):
        await self.repository.delete(owner, session_id)

    async def get(self, owner, session_id):
        return await self.repository.get(owner, session_id)

    async def list_sessions(self, owner, query: SessionListQuery):
        return await self.repository.list_sessions(owner, query)

    async def list_records(self, owner, session_id, query: RecordQuery):
        prefix = _cursor_prefix(session_id, "records", query)
        after = _decode(query.cursor, prefix, 1)[0] if query.cursor else None
        rows, more = await self.repository.record_page(owner, session_id, query, after)
        return {"records": rows, "next_cursor": _next(prefix, rows[-1]["id"]) if more else None}

    async def list_turns(self, owner, session_id, query: TurnQuery):
        prefix = _cursor_prefix(session_id, "turns", query)
        after, through, skip, more_windows = (
            _decode(query.cursor, prefix, 4) if query.cursor else (0, 0, 0, 0)
        )
        window = RecordQuery(stream_id=query.stream_id, newest_first=query.newest_first, full=True)
        rows, more = await self.repository.record_page(
            owner,
            session_id,
            window,
            after or None,
            through=through or None,
            row_limit=2048,
        )
        has_next_window = more or bool(more_windows)
        groups, last = _group_turns(rows, query.newest_first, has_next_window)
        page = groups[skip : skip + query.limit]
        offset = skip + len(page)
        cursor = None
        if offset < len(groups):
            # Pin this window while paging its turns: later appends cannot reshuffle it.
            cursor = _next(prefix, rows[0]["id"], rows[-1]["id"], offset, int(has_next_window))
        elif last and has_next_window:
            cursor = _next(prefix, last, 0, 0, 0)
        return {"turns": [_turn_view(group) for group in page], "next_cursor": cursor}

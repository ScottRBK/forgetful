"""ACP v1 session storage contracts, independent of how a session is captured.

ACP payloads use their original wire names and remain JSON objects. The pinned
agent-client-protocol 1.1.0 SDK (schema-v1.35.0) checks their known structure;
its parsed models are deliberately NOT used as the stored representation.
The SDK ignores unknown fields and tolerates some malformed optional fields.
Keeping the submitted JSON preserves extensions, explicit nulls, and omission
semantics without claiming stricter validation than the upstream parser.

An ACP chunk represents part of a message, a tool_call_update is a patch,
and end_turn finishes a turn within a session.
"""

import json
from typing import Annotated, Literal

from acp.schema import (
    Error,
    PromptRequest,
    PromptResponse,
    SessionInfo,
    SessionNotification,
)
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

type SourceIdentifier = Annotated[str, Field(min_length=1, strict=True)]
type PositiveId = Annotated[int, Field(gt=0, le=2147483647, strict=True)]
type SessionRecordKind = Literal["prompt", "update", "result", "error"]

_PAYLOAD_MODELS = {
    "prompt": PromptRequest,
    "update": SessionNotification,
    "result": PromptResponse,
    "error": Error,
}


class _SessionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SessionSource(_SessionModel):
    """Identify the agent's session store independently of a capture mechanism.

    Persistence scopes native session IDs by authenticated owner
    and namespace. Hooks and file readers for the same store use the same
    namespace; different machines/stores must not accidentally share it.
    Identifiers are opaque and case-sensitive; no path or case normalization.
    """

    namespace: SourceIdentifier
    agent_name: SourceIdentifier
    agent_version: str | None = None


class SessionCreate(_SessionModel):
    """Session metadata plus Forgetful associations, without client ownership.

    ``info`` is an ACP SessionInfo object: sessionId and cwd are required;
    title, updatedAt, _meta, and other upstream fields retain their wire form.
    Source updatedAt is distinct from Forgetful's storage timestamps.
    Persistence checks ownership and project access.
    """

    protocol_version: Literal[1] = 1
    source: SessionSource
    info: dict[str, JsonValue]
    project_ids: list[PositiveId] = Field(default_factory=list, max_length=1000)

    @field_validator("info")
    @classmethod
    def validate_acp_info(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        SessionInfo.model_validate(value, strict=True, by_alias=True, by_name=False)
        return value


class Session(SessionCreate):
    """Stored metadata. Session contents are separate records for pagination."""

    id: PositiveId
    created_at: AwareDatetime
    updated_at: AwareDatetime


class SessionRecordCreate(_SessionModel):
    """One captured ACP record, without a JSON-RPC transport envelope.

    ``payload`` contains session/prompt params, session/update params, the
    prompt result, or its JSON-RPC error object, according to ``kind``.
    ``request_id`` optionally correlates prompts and responses within a stream;
    integer and string IDs remain distinct. Missing IDs are not invented.

    A collector must reuse (stream_id, record_id) when retrying a record. This
    pair is scoped to a session. Independently captured streams cannot be
    deduplicated by text: identical chunks can be legitimate repetitions.
    Persistence enforces retry identity and rejects changed data for the same key.

    ``sequence`` is source order within one stream, not cross-stream ordering.
    ``occurred_at`` is unknown unless provided by the source. Import time must
    never be substituted for source time. Records may represent partial history.
    """

    stream_id: SourceIdentifier
    record_id: SourceIdentifier
    kind: SessionRecordKind
    payload: dict[str, JsonValue]
    sequence: Annotated[int, Field(ge=0, strict=True)] | None = None
    occurred_at: AwareDatetime | None = None
    request_id: StrictStr | StrictInt | None = None

    @model_validator(mode="after")
    def validate_acp_payload(self) -> "SessionRecordCreate":
        _PAYLOAD_MODELS[self.kind].model_validate(
            self.payload, strict=True, by_alias=True, by_name=False,
        )
        return self


class SessionRecord(SessionRecordCreate):
    """Stored record with Forgetful identity and receipt time."""

    id: Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]
    session_id: PositiveId
    recorded_at: AwareDatetime


class SessionCapture(_SessionModel):
    """A session and a batch of captured records, which may be partial.

    Record list order is preserved as submitted; source sequence and time remain
    separate. A later ingestion service can accept overlapping batches using
    each record's retry key. This container rejects duplicates within a batch
    and prevents attaching another session's prompts/updates to this session.
    """

    session: SessionCreate
    records: list[SessionRecordCreate] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_records(self) -> "SessionCapture":
        validate_record_batch(self.session.info["sessionId"], self.records)
        return self


def validate_record_batch(native_id: str, records: list[SessionRecordCreate]) -> None:
    keys = set()
    for record in records:
        if record.kind in {"prompt", "update"} and record.payload["sessionId"] != native_id:
            raise ValueError("Record sessionId does not match the captured session")
        key = (record.stream_id, record.record_id)
        if key in keys:
            raise ValueError("Duplicate record identity within a capture batch")
        keys.add(key)


MAX_RECORD_BYTES = 256 * 1024
PAGE_BYTES = 512 * 1024
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_RECORDS = 100


def wire_json(value) -> str:
    """ASCII JSON gives both databases the same lossless representation and byte count."""
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True)


class SessionUpdate(_SessionModel):
    info: dict[str, JsonValue] | None = None
    project_ids: list[PositiveId] | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def check_update(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Supply info or project_ids; use [] to clear projects")
        if self.info is not None:
            SessionCreate.validate_acp_info(self.info)
        return self


class SessionAppend(_SessionModel):
    records: list[SessionRecordCreate] = Field(min_length=1, max_length=MAX_RECORDS)


class SessionListQuery(_SessionModel):
    project_id: int | None = Field(default=None, gt=0, le=2147483647)
    cwd: str | None = None
    agent: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2147483647)


class RecordQuery(_SessionModel):
    stream_id: str | None = None
    cursor: str | None = Field(default=None, max_length=256)
    newest_first: bool = False
    limit: int = Field(default=20, ge=1, le=MAX_RECORDS)
    full: bool = False


class TurnQuery(_SessionModel):
    stream_id: str | None = None
    cursor: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=10, ge=1, le=50)
    newest_first: bool = False

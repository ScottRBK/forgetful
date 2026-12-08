"""ACP v1 session storage contracts, independent of how a session is captured.

ACP payloads use their original wire names and remain JSON objects. The pinned
agent-client-protocol 1.1.0 SDK (schema-v1.35.0) checks their known structure;
its parsed models are deliberately NOT used as the stored representation.
The SDK ignores unknown fields and tolerates some malformed optional fields.
Keeping the submitted JSON preserves extensions, explicit nulls, and omission
semantics without claiming stricter validation than the upstream parser.

These are model-only contracts: there is no ingestion, persistence, replay, or
transcript assembly yet. In particular, an ACP chunk is not a complete message,
a tool_call_update is a patch, and end_turn does not close the session.
"""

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
type PositiveId = Annotated[int, Field(gt=0, strict=True)]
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

    A future repository should scope native session IDs by authenticated owner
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
    Ownership and project access must be checked by a future service.
    """

    protocol_version: Literal[1] = 1
    source: SessionSource
    info: dict[str, JsonValue]
    project_ids: list[PositiveId] = Field(default_factory=list)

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
    A future repository must enforce retry identity and reject changed payloads
    for the same key. The models alone provide no delivery/deduplication guarantee.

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

    id: PositiveId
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
        native_session_id = self.session.info["sessionId"]
        keys: set[tuple[str, str]] = set()
        for record in self.records:
            if record.kind in {"prompt", "update"}:
                if record.payload["sessionId"] != native_session_id:
                    raise ValueError("Record sessionId does not match the captured session")
            key = (record.stream_id, record.record_id)
            if key in keys:
                raise ValueError("Duplicate record identity within a capture batch")
            keys.add(key)
        return self

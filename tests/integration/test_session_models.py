"""Session capture contracts preserve original ACP payloads and source identity."""

import copy
import json

import pytest
from pydantic import ValidationError

from app.models.session_models import Session, SessionCapture, SessionRecord


def capture():
    """A synthetic ACP turn with streaming text and a tool lifecycle."""
    return {
        "session": {
            "source": {"namespace": "workstation/claude", "agent_name": "claude"},
            "info": {
                "sessionId": "native-session-1", "cwd": "/workspace/project",
                "title": "Investigate failing tests",
                "_meta": {"example.org/branch": "fix-tests"},
            },
            "project_ids": [7],
        },
        "records": [
            {
                "stream_id": "capture-1", "record_id": str(index),
                "sequence": index, "request_id": "request-1", "kind": kind,
                "payload": payload,
            }
            for index, (kind, payload) in enumerate([
                ("prompt", {
                    "sessionId": "native-session-1",
                    "prompt": [{"type": "text", "text": "Run the tests"}],
                }),
                ("update", {
                    "sessionId": "native-session-1",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Running "},
                    },
                }),
                ("update", {
                    "sessionId": "native-session-1",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "tests."},
                    },
                }),
                ("update", {
                    "sessionId": "native-session-1",
                    "update": {
                        "sessionUpdate": "tool_call", "toolCallId": "call-1",
                        "title": "Run pytest", "kind": "execute", "status": "pending",
                        "rawInput": {"command": "uv run pytest"},
                    },
                }),
                ("update", {
                    "sessionId": "native-session-1",
                    "update": {
                        "sessionUpdate": "tool_call_update", "toolCallId": "call-1",
                        "status": "completed", "rawOutput": {"exit_code": 0},
                        "_meta": {"example.org/result": None},
                        "futureField": {"nested": [1, True, None]},
                    },
                }),
                ("result", {"stopReason": "end_turn"}),
            ])
        ],
    }


def test_acp_turn_survives_json_storage_without_losing_chunks_or_extensions():
    value = capture()
    value["session"]["info"]["futureField"] = {"version": 2}
    value["session"]["info"]["updatedAt"] = None

    parsed = SessionCapture.model_validate(value)
    restored = SessionCapture.model_validate_json(parsed.model_dump_json())

    assert restored.session.info == value["session"]["info"]
    assert [r.payload for r in restored.records] == [r["payload"] for r in value["records"]]
    assert [r.sequence for r in restored.records] == list(range(6))
    assert restored.records[-1].payload == {"stopReason": "end_turn"}
    # Neither model construction nor serialization should alter caller-owned data.
    parsed.records[0].payload["prompt"][0]["text"] = "changed"
    assert value["records"][0]["payload"]["prompt"][0]["text"] == "Run the tests"


def test_partial_capture_preserves_unknown_source_time_and_request_identity():
    value = capture()
    value["records"] = value["records"][3:5]
    for record, request_id in zip(value["records"], [1, "1"], strict=True):
        record["request_id"] = request_id

    parsed = SessionCapture.model_validate(value)
    stored = SessionRecord(
        **parsed.records[0].model_dump(), id=2, session_id=1,
        recorded_at="2026-12-07T12:00:00Z",
    )

    assert stored.occurred_at is None
    assert stored.sequence == 3
    assert type(parsed.records[0].request_id) is int
    assert type(parsed.records[1].request_id) is str
    assert SessionRecord.model_validate_json(stored.model_dump_json()) == stored


def test_error_and_cancelled_turns_are_preserved_as_distinct_results():
    value = capture()
    value["records"][-1]["payload"] = {"stopReason": "cancelled"}
    error = copy.deepcopy(value["records"][-1])
    error.update(record_id="6", sequence=6, kind="error", request_id="request-2")
    error["payload"] = {"code": -32603, "message": "Execution failed", "data": None}
    value["records"].append(error)

    parsed = SessionCapture.model_validate_json(json.dumps(value))

    assert parsed.records[-2].payload == {"stopReason": "cancelled"}
    assert parsed.records[-1].payload == error["payload"]


@pytest.mark.parametrize("index", [0, 1])
def test_capture_rejects_prompt_or_update_from_another_session(index):
    value = capture()
    value["records"][index]["payload"]["sessionId"] = "another-session"
    with pytest.raises(ValidationError, match="does not match"):
        SessionCapture.model_validate(value)


def test_retry_keys_are_scoped_to_the_capture_stream():
    value = capture()
    repeated = copy.deepcopy(value["records"][0])
    value["records"].append(repeated)
    with pytest.raises(ValidationError, match="Duplicate record identity"):
        SessionCapture.model_validate(value)

    repeated["stream_id"] = "independent-file-import"
    assert len(SessionCapture.model_validate(value).records) == 7


@pytest.mark.parametrize("kind,payload", [
    ("prompt", {"sessionId": "native-session-1"}),
    ("update", {"sessionId": "native-session-1", "update": {
        "sessionUpdate": "tool_call_update", "status": "completed",
    }}),
    ("update", {"sessionId": "native-session-1", "update": {
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text"},
    }}),
    ("result", {"stopReason": "made_up_reason"}),
    ("error", {"message": "Missing error code"}),
])
def test_upstream_schema_rejects_malformed_required_payload_fields(kind, payload):
    value = capture()
    value["records"] = [{"stream_id": "s", "record_id": "1", "kind": kind, "payload": payload}]
    with pytest.raises(ValidationError):
        SessionCapture.model_validate(value)


def test_stored_metadata_keeps_source_and_storage_times_separate():
    value = capture()["session"]
    value["info"]["updatedAt"] = "2026-11-14T10:00:00Z"
    stored = Session(**value, id=1, created_at="2026-12-07T12:00:00Z", updated_at="2026-12-07T12:00:00Z")

    assert stored.info["updatedAt"] == "2026-11-14T10:00:00Z"
    assert stored.created_at.isoformat() == "2026-12-07T12:00:00+00:00"
    with pytest.raises(ValidationError, match="timezone"):
        Session(**value, id=1, created_at="2026-12-07T12:00:00", updated_at=stored.updated_at)

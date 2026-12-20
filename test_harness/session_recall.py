"""Host-side fixture and acceptance checks for the project session recall scenario."""

import json
from pathlib import Path

PROJECT = "Invoice rounding UAT"
FIXTURE = Path(__file__).parent / "fixtures/session_recall.json"


def check_recall(skill_dir: Path, run_dir: Path, audit_offset: int) -> list[str]:
    fixture = json.loads(FIXTURE.read_text())
    records = fixture["records"]
    failed = next(r for r in records if r["payload"].get("update", {}).get("status") == "failed")
    chunks = [
        r for r in records if r["payload"].get("update", {}).get("sessionUpdate") == "agent_message_chunk"
    ]
    expected_test = failed["payload"]["update"]["rawOutput"]["stdout"].split()[1].rstrip(":")
    next_step = "".join(r["payload"]["update"]["content"]["text"] for r in chunks)
    try:
        answer = json.loads((skill_dir / "workspace/session-answer.json").read_text())
        sid = int((run_dir / "recall-session-id").read_text())
        with (run_dir / "session-reads.jsonl").open("rb") as audit:
            audit.seek(audit_offset)
            calls = [json.loads(line) for line in audit]
        refs = {failed["record_id"], *(r["record_id"] for r in chunks)}
        checks = {
            "failed test": answer["failed_test"] == expected_test,
            "next step": answer["next_step"].strip().strip('“”"') == next_step,
            "source record IDs": isinstance(answer["record_ids"], list)
            and refs.issubset(answer["record_ids"]),
            "session discovery": any(c["tool"] == "list_sessions" and sid in c["found"] for c in calls),
            "history lookup": any(
                c["tool"] in {"list_session_turns", "list_session_records"} and c["session_id"] == sid
                for c in calls
            ),
        }
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
        return [f"Incomplete session recall evidence ({type(exc).__name__})"]
    return [label for label, ok in checks.items() if not ok]

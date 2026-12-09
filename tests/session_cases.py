"""Run the identical session contract through each database's native HTTP and MCP stack."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastmcp.exceptions import ToolError

from app.middleware.auth import TokenCache

ROOT = "/api/v1/sessions"
FIXTURE = Path(__file__).resolve().parents[1] / "test_harness/fixtures/session_recall.json"


class SessionCases:
    async def test_recall_and_atomic_retry(self, http_client):
        client = http_client
        fixture = json.loads(FIXTURE.read_text())
        project = (
            await client.post(
                "/api/v1/projects",
                json={
                    "name": "Rounding",
                    "project_type": "work",
                    "description": "Invoices",
                },
            )
        ).json()
        data = fixture["session"] | {"project_ids": [project["id"]]}
        first, replay = await asyncio.gather(*(client.post(ROOT, json=data) for _ in range(2)))
        assert sorted([first.status_code, replay.status_code]) == [200, 201]
        sid = first.json()["id"]
        assert replay.json()["id"] == sid
        path = f"{ROOT}/{sid}"
        records = fixture["records"]
        records[0]["payload"]["extension"] = {"kept": None}
        batch = {"records": records[:2]}
        response = await client.post(path + "/records", json=batch)
        assert response.json() == {"inserted": 2, "already_present": 0}
        assert (await client.get(path + "/turns")).json()["turns"][0]["partial"]
        page = (await client.get(path + "/records", params={"limit": 1})).json()
        assert "payload" not in page["records"][0] and page["records"][0]["preview"]
        changed = records[0] | {"sequence": 123}
        conflict = await client.post(path + "/records", json={"records": [records[2], changed]})
        assert conflict.status_code == 409
        assert len((await client.get(path + "/records")).json()["records"]) == 2
        results = await asyncio.gather(
            *(client.post(path + "/records", json={"records": records[1:]}) for _ in range(2)),
        )
        assert sorted((r.json()["inserted"], r.json()["already_present"]) for r in results) == [
            (0, 5),
            (4, 1),
        ]
        turn = (await client.get(path + "/turns", params={"newest_first": "true", "limit": 1})).json()[
            "turns"
        ][0]
        assert turn["partial"] is False and turn["stop_reason"] == "end_turn"
        assert (
            turn["messages"][0]["text"] == "Trace the discount calculation before rounding the invoice total."
        )
        assert (
            turn["tools"][0]["status"] == "failed" and turn["tools"][0]["title"] == "Run the rounding tests"
        )
        assert [r["record_id"] for r in turn["records"]] == [r["record_id"] for r in records]
        rest = (
            await client.get(path + "/records", params={"cursor": page["next_cursor"], "full": "true"})
        ).json()
        assert [r["payload"] for r in rest["records"]] == [r["payload"] for r in records[1:]]
        assert (await client.get(path + "/records?full=true")).json()["records"][0]["payload"] == records[0][
            "payload"
        ]
        new_info = data["info"] | {"title": "Invoice work", "_meta": {"custom": None}}
        assert (await client.put(path, json={"info": new_info})).json()["info"] == new_info
        assert (await client.post(ROOT, json=data)).json() == {"id": sid, "created": False}
        cards = (
            await client.get(
                ROOT, params={"project_id": project["id"], "cwd": new_info["cwd"], "agent": "fixture"},
            )
        ).json()
        assert cards["total"] == 1 and cards["sessions"][0]["title"] == "Invoice work"
        assert cards["sessions"][0]["prompt_preview"].startswith("Check the invoice")
        assert (await client.put(path, json={"info": new_info | {"sessionId": "other"}})).status_code == 400
        assert (await client.delete(f"/api/v1/projects/{project['id']}")).is_success
        assert (await client.get(path)).json()["project_ids"] == []
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path + "/records")).status_code == 404

    async def test_large_records_page_and_streams(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        path = f"{ROOT}/{(await http_client.post(ROOT, json=fixture['session'])).json()['id']}/records"
        records = [
            fixture["records"][2] | {"record_id": str(i), "stream_id": "a" if i < 3 else "b"}
            for i in range(4)
        ]
        for record in records:
            record["payload"]["update"]["rawOutput"] = "x" * 200000
        assert (await http_client.post(path, json={"records": records})).json()["inserted"] == 4
        params = {"stream_id": "a", "newest_first": "true", "full": "true"}
        first = await http_client.get(path, params=params)
        assert len(first.content) <= 512 * 1024
        assert [r["record_id"] for r in first.json()["records"]] == ["2", "1"]
        cursor = first.json()["next_cursor"]
        assert (await http_client.get(path, params={"cursor": cursor})).status_code == 400
        last = (await http_client.get(path, params=params | {"cursor": cursor})).json()
        assert [r["record_id"] for r in last["records"]] == ["0"] and last["next_cursor"] is None

    async def test_agent_registry_reads_and_no_mutations(self, mcp_client):
        discovered = (await mcp_client.call_tool("discover_forgetful_tools", {"category": "session"})).data
        assert discovered["total_count"] == 4
        args = {"tool_name": "list_sessions", "arguments": {}}
        assert (await mcp_client.call_tool("execute_forgetful_tool", args)).data["sessions"] == []
        for name in ("create_session", "update_session", "delete_session", "append_session_records"):
            with pytest.raises(ToolError, match="not found"):
                await mcp_client.call_tool("execute_forgetful_tool", args | {"tool_name": name})

    async def test_authenticated_scope_cache_and_owner(self, http_client, session_app, monkeypatch):
        fixture = json.loads(FIXTURE.read_text())

        def verify(value):
            owner, scope = value.split("/")
            return SimpleNamespace(claims={"sub": owner, "scope": scope}, scopes=[], expires_at=None)

        verifier = AsyncMock(side_effect=verify)
        monkeypatch.setattr(session_app, "auth", SimpleNamespace(verify_token=verifier))
        monkeypatch.setattr(session_app, "token_cache", TokenCache(), raising=False)

        def headers(owner, scope):
            return {"Authorization": f"Bearer {owner}/{scope}"}

        reader = headers("one", "read:sessions")
        writer = headers("one", "write:sessions")
        foreign = headers("two", "write:sessions read:sessions")
        assert (await http_client.get(ROOT, headers=reader)).is_success
        assert (await http_client.post(ROOT, headers=reader, json=fixture["session"])).status_code == 403
        assert verifier.await_count == 1
        from app.config.settings import settings

        with monkeypatch.context() as patch:
            patch.setattr(settings, "FORGETFUL_SCOPES", "read:sessions")
            assert (await http_client.post(ROOT, headers=writer, json=fixture["session"])).status_code == 403
        for scope in ("write", "*", "openid"):
            assert (
                await http_client.post(ROOT, headers=headers("one", scope), json=fixture["session"])
            ).status_code == 403
        sid = (await http_client.post(ROOT, headers=writer, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"
        project = (
            await http_client.post(
                "/api/v1/projects",
                headers=foreign,
                json={
                    "name": "Other",
                    "description": "private",
                    "project_type": "work",
                },
            )
        ).json()
        assert (
            await http_client.put(path, headers=writer, json={"project_ids": [project["id"]]})
        ).status_code == 404
        assert (await http_client.get(path, headers=reader)).is_success
        assert (await http_client.get(path, headers=foreign)).status_code == 404
        assert (await http_client.delete(path, headers=foreign)).status_code == 404
        assert (
            await http_client.post(path + "/records", headers=foreign, json={"records": fixture["records"]})
        ).status_code == 404
        assert (await http_client.post(ROOT, headers=foreign, json=fixture["session"])).json()["id"] != sid

    async def test_interleaved_turn_pages_are_stable_and_apply_source_order(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        sid = (await http_client.post(ROOT, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"
        data = fixture["records"]
        data[2]["payload"]["update"].update(title=None, kind=None)
        config = data[2] | {
            "stream_id": "alpha",
            "record_id": "config",
            "sequence": None,
            "payload": {
                "sessionId": fixture["session"]["info"]["sessionId"],
                "update": {"sessionUpdate": "available_commands_update", "availableCommands": []},
            },
        }
        # Receive two interleaved streams, including agent chunks out of source order.
        batch = [
            config,
            *(data[i] | {"stream_id": stream} for i in (0, 1, 2, 4, 3, 5) for stream in ("alpha", "beta")),
        ]
        assert (await http_client.post(path + "/records", json={"records": batch})).is_success
        for reverse in (False, True):
            params = {"limit": 1, "newest_first": str(reverse).lower()}
            page = (await http_client.get(path + "/turns", params=params)).json()
            groups = page["turns"][:]
            while page["next_cursor"]:
                page = (
                    await http_client.get(path + "/turns", params=params | {"cursor": page["next_cursor"]})
                ).json()
                groups.extend(page["turns"])
            assert [t["stream_id"] for t in groups] == (["beta", "alpha"] if reverse else ["alpha", "beta"])
            for turn in groups:
                assert not turn["partial"]
                assert turn["tools"][0]["title"] == "Run the rounding tests"
                assert turn["messages"][0]["text"].startswith("Trace the discount calculation before")
                assert [r["record_id"] for r in turn["records"]] == [r["record_id"] for r in data]

    async def test_fold_long_turn_and_bound_full_record(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        sid = (await http_client.post(ROOT, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"
        prompt, *_, chunk, result = fixture["records"]
        parts = [chunk | {"sequence": i + 1, "record_id": str(i)} for i in range(120)]
        batches = [[prompt, *parts[:60]], [*parts[60:], result | {"sequence": 121}]]
        for batch in batches:
            assert (await http_client.post(path + "/records", json={"records": batch})).is_success
        page = (await http_client.get(path + "/turns?newest_first=true")).json()
        assert page["next_cursor"] is None and not page["turns"][0]["partial"]
        assert len(page["turns"][0]["records"]) == 122
        chunk["payload"]["update"]["content"]["text"] = "x" * 262144
        assert (await http_client.post(path + "/records", json={"records": [chunk]})).status_code == 400
        assert (
            await http_client.post(path + "/records", content=b" " * (4 * 1024 * 1024 + 1))
        ).status_code == 413

    async def test_cli_reads_over_mcp(self, http_client, session_app):
        from fastmcp import Client

        from app.routes.cli.parser import build_parser
        from app.routes.cli.remote_executor import RemoteExecutor
        from app.routes.cli.verbs import run

        fixture = json.loads(FIXTURE.read_text())
        project = (
            await http_client.post(
                "/api/v1/projects",
                json={
                    "name": "Tax",
                    "description": "Rounding",
                    "project_type": "work",
                },
            )
        ).json()
        sid = (
            await http_client.post(ROOT, json=fixture["session"] | {"project_ids": [project["id"]]})
        ).json()["id"]
        await http_client.post(f"{ROOT}/{sid}/records", json={"records": fixture["records"]})
        parser = build_parser()
        remote = RemoteExecutor("http://example.test", client_factory=lambda *_: Client(session_app))
        try:
            for argv, key in [
                (["list", "--project", "Tax"], "sessions"),
                (["get", str(sid)], "source"),
                (["turns", str(sid), "--latest", "1"], "turns"),
                (["records", str(sid), "--full"], "records"),
            ]:
                result, rendered = await run(remote, parser.parse_args(["session", *argv]))
                assert result[key] and rendered
        finally:
            await remote.close()

    async def test_ambiguous_overlap_and_message_boundaries(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        sid = (await http_client.post(ROOT, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"
        prompt, tool, _, chunk, _, result = fixture["records"]
        native = fixture["session"]["info"]["sessionId"]

        def message(key, tag, text):
            return chunk | {
                "record_id": key,
                "sequence": None,
                "payload": {
                    "sessionId": native,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "messageId": tag,
                        "content": {"type": "text", "text": text},
                    },
                },
            }

        batch = [
            prompt,
            message("a", "A", "first"),
            message("b", "B", "second"),
            tool,
            message("c", "B", "after tool"),
            prompt | {"record_id": "p2", "request_id": 2},
            message("uncertain", "C", "unknown owner"),
            result,
        ]
        assert (await http_client.post(path + "/records", json={"records": batch})).is_success
        for newest_first in ("true", "false"):
            groups = (await http_client.get(path + "/turns", params={"newest_first": newest_first})).json()[
                "turns"
            ]
            assert all(group["partial"] for group in groups)
            first = next(t for t in groups if t["request_id"] == 1)
            assert [m["text"] for m in first["messages"]] == ["first", "second", "after tool"]
            orphan = next(t for t in groups if t["request_id"] is None)
            assert orphan["messages"][0]["text"] == "unknown owner"

    async def test_newest_turn_cursor_pins_both_ends_during_append(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        sid = (await http_client.post(ROOT, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"

        async def append_turn(key):
            batch = [fixture["records"][i] | {"stream_id": key} for i in (0, -1)]
            assert (await http_client.post(path + "/records", json={"records": batch})).is_success

        await append_turn("oldest")
        await append_turn("middle")
        params = {"newest_first": "true", "limit": 1}
        page = (await http_client.get(path + "/turns", params=params)).json()
        assert page["turns"][0]["stream_id"] == "middle"
        await append_turn("new")
        next_page = (
            await http_client.get(path + "/turns", params=params | {"cursor": page["next_cursor"]})
        ).json()
        assert [t["stream_id"] for t in next_page["turns"]] == ["oldest"]
        assert next_page["next_cursor"] is None

    async def test_interrupted_prompt_does_not_split_the_next_turn(self, http_client):
        fixture = json.loads(FIXTURE.read_text())
        sid = (await http_client.post(ROOT, json=fixture["session"])).json()["id"]
        path = f"{ROOT}/{sid}"
        prompt, _, _, chunk, other_chunk, result = fixture["records"]
        records = [
            prompt,
            chunk | {"record_id": "first-chunk"},
            prompt | {"record_id": "p2", "request_id": 2},
            chunk,
            other_chunk,
            result | {"request_id": 2},
        ]
        batch = [r | {"sequence": i} for i, r in enumerate(records)]
        assert (await http_client.post(path + "/records", json={"records": batch})).is_success
        turns = (await http_client.get(path + "/turns")).json()["turns"]
        assert len(turns) == 2 and turns[0]["partial"] and not turns[1]["partial"]
        assert (
            turns[1]["messages"][0]["text"]
            == "Trace the discount calculation before rounding the invoice total."
        )

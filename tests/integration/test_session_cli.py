import json

import pytest
from fastmcp.exceptions import ToolError

from app.config.settings import settings
from app.models.session_models import SessionCapture
from app.models.user_models import UserCreate
from app.routes.cli.local_executor import LocalExecutor
from app.routes.cli.parser import build_parser
from app.routes.cli.verbs import run
from tests.session_cases import FIXTURE


async def test_local_recall_across_feature_restarts(sqlite_runtime_settings, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "SQLITE_MEMORY", False)
    monkeypatch.setattr(settings, "SQLITE_PATH", str(tmp_path / "sessions.db"))
    parser = build_parser()
    fixture = SessionCapture.model_validate(json.loads(FIXTURE.read_text()))
    sid = None
    for enabled in (True, False, True):
        monkeypatch.setattr(settings, "SESSIONS_ENABLED", enabled)
        executor = await LocalExecutor.create()
        try:
            runtime = executor._runtime
            if not enabled:
                assert runtime.services.session is None and "session" not in runtime.repos
                with pytest.raises(ToolError, match="not found"):
                    await run(executor, parser.parse_args(["session", "list"]))
                continue
            if sid is None:
                owner = await runtime.services.user.get_or_create_user(
                    UserCreate(
                        external_id=settings.DEFAULT_USER_ID,
                        name=settings.DEFAULT_USER_NAME,
                        email=settings.DEFAULT_USER_EMAIL,
                    ),
                )
                sid = (await runtime.services.session.create(owner.id, fixture.session))["id"]
            for argv, key in (
                (["list"], "sessions"),
                (["get", str(sid)], "info"),
                (["turns", str(sid), "--latest", "2"], "turns"),
                (["records", str(sid), "--full"], "records"),
            ):
                result, human = await run(executor, parser.parse_args(["session", *argv]))
                assert key in result and human
            assert (await executor.execute("get_session", {"session_id": sid}))[
                "info"
            ] == fixture.session.info
        finally:
            await executor.close()

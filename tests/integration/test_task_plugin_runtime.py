"""Task Plugin loading and bootstrap wiring."""

import pytest

from app.config.settings import settings
from app.protocols.write_plugin_protocol import TaskPlugin


def test_loader_returns_none_when_unset(monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", "")
    assert load_task_plugin(settings) is None


def test_loader_rejects_unimportable_module(monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="TASK_WRITE_PLUGIN import failed"):
        load_task_plugin(settings)


def test_loader_rejects_missing_attribute(task_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(
        settings, "TASK_WRITE_PLUGIN", f"{task_plugin_runtime}:no_such_object",
    )
    with pytest.raises(ValueError, match="attribute lookup failed"):
        load_task_plugin(settings)


def test_loader_rejects_non_plugin_object(task_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", f"{task_plugin_runtime}:decide")
    with pytest.raises(ValueError, match="must reference a TaskPlugin registration"):
        load_task_plugin(settings)


def test_loader_rejects_malformed_reference(monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", "not-a-reference")
    with pytest.raises(ValueError, match="must be an importable module:object reference"):
        load_task_plugin(settings)


def test_loader_accepts_a_valid_registration(task_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_task_plugin

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", f"{task_plugin_runtime}:plugin")
    loaded = load_task_plugin(settings)
    assert isinstance(loaded, TaskPlugin)
    assert set(loaded.before_save) == {
        "create", "update", "transition", "claim", "delete",
        "criterion_add", "criterion_update", "criterion_delete",
        "dependency_add", "dependency_remove",
    }


async def test_bootstrap_wires_the_task_plugin(task_plugin_runtime, monkeypatch):
    """The registration must reach TaskService through build_runtime."""
    from app.bootstrap import build_runtime, dispose_runtime

    runtime = await build_runtime()
    try:
        service = runtime.services.task
        assert service is not None
        assert service._write_plugin is not None
        assert service._write_plugin.has_before("create") is True
    finally:
        await dispose_runtime(runtime)


async def test_bootstrap_rejects_a_bad_registration(monkeypatch):
    from app.bootstrap import build_runtime

    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="TASK_WRITE_PLUGIN"):
        await build_runtime()


def test_settings_trio_defaults():
    from app.config.settings import Settings

    fresh = Settings()
    assert fresh.TASK_WRITE_PLUGIN == ""
    assert fresh.TASK_WRITE_PLUGIN_MODE == "enforce"
    assert fresh.TASK_WRITE_PLUGIN_TIMEOUT_SECONDS == 5.0


def test_settings_mode_is_constrained():
    from pydantic import ValidationError

    from app.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings(TASK_WRITE_PLUGIN_MODE="ignore")


def test_settings_timeout_must_be_positive():
    from pydantic import ValidationError

    from app.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings(TASK_WRITE_PLUGIN_TIMEOUT_SECONDS=0)


async def test_bootstrap_restores_the_task_plugin_module_logger(
    sqlite_runtime_settings, tmp_path, monkeypatch, capsys,
):
    """The logger loop must include the task registration, or handler diagnostics stay silent."""
    import sys

    from app.bootstrap import build_runtime, dispose_runtime

    monkeypatch.setattr("app.bootstrap.check_first_run_models", lambda: None)
    monkeypatch.syspath_prepend(str(tmp_path))
    module_name = "runtime_task_log_checks"
    (tmp_path / f"{module_name}.py").write_text("""
import logging
from app.models.write_plugin_models import WriteDecision
from app.protocols.write_plugin_protocol import TaskPlugin
logger = logging.getLogger(__name__)
async def check_write(request):
    logger.warning("Safe task handler diagnostic")
    return WriteDecision(outcome="allow")
plugin = TaskPlugin(before_save={"create": check_write})
""")
    monkeypatch.setattr(settings, "TASK_WRITE_PLUGIN", f"{module_name}:plugin")
    monkeypatch.setattr(settings, "PLANNING_ENABLED", True)
    runtime = await build_runtime()
    try:
        from app.models.plan_models import (
            PlanCreate,
            PlanStatus,
            PlanUpdate,
            TaskCreate,
        )
        from app.models.project_models import ProjectCreate
        from app.models.user_models import UserCreate

        user = await runtime.services.user.get_or_create_user(UserCreate(
            external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME,
            email=settings.DEFAULT_USER_EMAIL,
        ))
        project = await runtime.services.project.create_project(user.id, ProjectCreate(
            name="Log project", description="Logger check", project_type="development",
        ))
        plan = await runtime.services.plan.create_plan(user.id, PlanCreate(
            title="Log plan", goal="Check", project_id=project.id,
        ))
        await runtime.services.plan.update_plan(
            user.id, plan.plan.id, PlanUpdate(status=PlanStatus.ACTIVE),
        )
        await runtime.services.task.create_task(
            user.id, TaskCreate(title="Log task", plan_id=plan.plan.id),
        )
        assert "Safe task handler diagnostic" in capsys.readouterr().err
    finally:
        await dispose_runtime(runtime)
        sys.modules.pop(module_name, None)

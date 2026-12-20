"""Skill Plugin loading and bootstrap wiring."""

import pytest

from app.config.settings import settings
from app.protocols.write_plugin_protocol import SkillPlugin


def test_loader_returns_none_when_unset(monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", "")
    assert load_skill_plugin(settings) is None


def test_loader_rejects_unimportable_module(monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="SKILL_WRITE_PLUGIN import failed"):
        load_skill_plugin(settings)


def test_loader_rejects_missing_attribute(skill_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(
        settings, "SKILL_WRITE_PLUGIN", f"{skill_plugin_runtime}:no_such_object",
    )
    with pytest.raises(ValueError, match="attribute lookup failed"):
        load_skill_plugin(settings)


def test_loader_rejects_non_plugin_object(skill_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", f"{skill_plugin_runtime}:decide")
    with pytest.raises(ValueError, match="must reference a SkillPlugin registration"):
        load_skill_plugin(settings)


def test_loader_rejects_malformed_reference(monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", "not-a-reference")
    with pytest.raises(ValueError, match="must be an importable module:object reference"):
        load_skill_plugin(settings)


def test_loader_accepts_a_valid_registration(skill_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_skill_plugin

    monkeypatch.setattr(
        settings, "SKILL_WRITE_PLUGIN", f"{skill_plugin_runtime}:plugin",
    )
    loaded = load_skill_plugin(settings)
    assert isinstance(loaded, SkillPlugin)
    assert set(loaded.before_save) == {"create", "update", "delete"}


async def test_bootstrap_wires_the_skill_plugin(skill_plugin_runtime, monkeypatch):
    """The registration must reach SkillService through build_runtime."""
    from app.bootstrap import build_runtime, dispose_runtime

    runtime = await build_runtime()
    try:
        service = runtime.services.skill
        assert service is not None
        assert service._write_plugin is not None
        assert service._write_plugin.has_before("create") is True
    finally:
        await dispose_runtime(runtime)


async def test_bootstrap_rejects_a_bad_registration(monkeypatch):
    from app.bootstrap import build_runtime

    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="SKILL_WRITE_PLUGIN"):
        await build_runtime()


def test_settings_trio_defaults():
    from app.config.settings import Settings

    fresh = Settings()
    assert fresh.SKILL_WRITE_PLUGIN == ""
    assert fresh.SKILL_WRITE_PLUGIN_MODE == "enforce"
    assert fresh.SKILL_WRITE_PLUGIN_TIMEOUT_SECONDS == 5.0


def test_settings_mode_is_constrained():
    from pydantic import ValidationError

    from app.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings(SKILL_WRITE_PLUGIN_MODE="ignore")


def test_settings_timeout_must_be_positive():
    from pydantic import ValidationError

    from app.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings(SKILL_WRITE_PLUGIN_TIMEOUT_SECONDS=0)


async def test_bootstrap_restores_the_skill_plugin_module_logger(
    sqlite_runtime_settings, tmp_path, monkeypatch, capsys,
):
    """The logger loop must include the skill registration, or handler diagnostics stay silent."""
    import sys

    from app.bootstrap import build_runtime, dispose_runtime

    monkeypatch.setattr("app.bootstrap.check_first_run_models", lambda: None)
    monkeypatch.syspath_prepend(str(tmp_path))
    module_name = "runtime_skill_log_checks"
    (tmp_path / f"{module_name}.py").write_text("""
import logging
from app.models.write_plugin_models import WriteDecision
from app.protocols.write_plugin_protocol import SkillPlugin
logger = logging.getLogger(__name__)
async def check_write(request):
    logger.warning("Safe skill handler diagnostic")
    return WriteDecision(outcome="allow")
plugin = SkillPlugin(before_save={"create": check_write})
""")
    monkeypatch.setattr(settings, "SKILL_WRITE_PLUGIN", f"{module_name}:plugin")
    monkeypatch.setattr(settings, "SKILLS_ENABLED", True)
    runtime = await build_runtime()
    try:
        from app.models.skill_models import SkillCreate
        from app.models.user_models import UserCreate

        user = await runtime.services.user.get_or_create_user(UserCreate(
            external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME,
            email=settings.DEFAULT_USER_EMAIL,
        ))
        await runtime.services.skill.create_skill(user.id, SkillCreate(
            name="log-check", description="Logger check", content="Body",
            tags=[],
        ))
        assert "Safe skill handler diagnostic" in capsys.readouterr().err
    finally:
        await dispose_runtime(runtime)
        sys.modules.pop(module_name, None)

"""File Plugin loading, bootstrap wiring and transport shapes."""

import pytest
from pydantic import ValidationError

from app.config.settings import Settings, settings
from app.protocols.write_plugin_protocol import FilePlugin


def test_loader_returns_none_when_unset(monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", "")
    assert load_file_plugin(settings) is None


def test_loader_rejects_unimportable_module(monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="FILE_WRITE_PLUGIN import failed"):
        load_file_plugin(settings)


def test_loader_rejects_missing_attribute(file_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(
        settings, "FILE_WRITE_PLUGIN", f"{file_plugin_runtime}:no_such_object",
    )
    with pytest.raises(ValueError, match="attribute lookup failed"):
        load_file_plugin(settings)


def test_loader_rejects_non_plugin_object(file_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", f"{file_plugin_runtime}:decide")
    with pytest.raises(ValueError, match="must reference a FilePlugin registration"):
        load_file_plugin(settings)


def test_loader_rejects_malformed_reference(monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", "not-a-reference")
    with pytest.raises(ValueError, match="must be an importable module:object reference"):
        load_file_plugin(settings)


def test_loader_accepts_a_valid_registration(file_plugin_runtime, monkeypatch):
    from app.config.write_plugin import load_file_plugin

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", f"{file_plugin_runtime}:plugin")
    loaded = load_file_plugin(settings)
    assert isinstance(loaded, FilePlugin)
    assert set(loaded.before_save) == {"create", "update", "delete"}


async def test_bootstrap_wires_the_file_plugin(file_plugin_runtime, monkeypatch):
    """The registration must reach FileService through build_runtime, not just load."""
    from app.bootstrap import build_runtime, dispose_runtime

    monkeypatch.setattr(settings, "FILES_ENABLED", True)
    runtime = await build_runtime()
    try:
        service = runtime.services.file
        assert service is not None
        assert service._write_plugin is not None
        assert service._write_plugin.has_before("create") is True
    finally:
        await dispose_runtime(runtime)


async def test_bootstrap_rejects_a_bad_registration(monkeypatch):
    from app.bootstrap import build_runtime

    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", "no_such_module_xyz:plugin")
    with pytest.raises(ValueError, match="FILE_WRITE_PLUGIN"):
        await build_runtime()


async def test_bootstrap_restores_the_file_plugin_module_logger(
    sqlite_runtime_settings, tmp_path, monkeypatch, capsys,
):
    """The logger loop must include the file registration, or handler diagnostics stay silent."""
    import sys

    from app.bootstrap import build_runtime, dispose_runtime

    monkeypatch.setattr("app.bootstrap.check_first_run_models", lambda: None)
    monkeypatch.syspath_prepend(str(tmp_path))
    module_name = "runtime_file_log_checks"
    (tmp_path / f"{module_name}.py").write_text("""
import logging
from app.models.write_plugin_models import WriteDecision
from app.protocols.write_plugin_protocol import FilePlugin
logger = logging.getLogger(__name__)
async def check_write(request):
    logger.warning("Safe file handler diagnostic")
    return WriteDecision(outcome="allow")
plugin = FilePlugin(before_save={"create": check_write})
""")
    monkeypatch.setattr(settings, "FILE_WRITE_PLUGIN", f"{module_name}:plugin")
    monkeypatch.setattr(settings, "FILES_ENABLED", True)
    runtime = await build_runtime()
    try:
        from app.models.file_models import FileCreate
        from app.models.user_models import UserCreate

        user = await runtime.services.user.get_or_create_user(UserCreate(
            external_id=settings.DEFAULT_USER_ID, name=settings.DEFAULT_USER_NAME,
            email=settings.DEFAULT_USER_EMAIL,
        ))
        await runtime.services.file.create_file(user.id, FileCreate(
            filename="logo.png", description="Logo",
            data="aGVsbG8=", mime_type="text/plain", tags=[],
        ))
        assert "Safe file handler diagnostic" in capsys.readouterr().err
    finally:
        await dispose_runtime(runtime)
        sys.modules.pop(module_name, None)


def test_settings_trio_defaults():
    fresh = Settings()
    assert fresh.FILE_WRITE_PLUGIN == ""
    assert fresh.FILE_WRITE_PLUGIN_MODE == "enforce"
    assert fresh.FILE_WRITE_PLUGIN_TIMEOUT_SECONDS == 5.0


def test_settings_mode_rejects_unknown_value():
    with pytest.raises(ValidationError):
        Settings(FILE_WRITE_PLUGIN_MODE="silent")


def test_settings_timeout_must_be_positive():
    with pytest.raises(ValidationError):
        Settings(FILE_WRITE_PLUGIN_TIMEOUT_SECONDS=0)

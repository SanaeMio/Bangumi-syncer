"""配置热重载运行时测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.config import ConfigManager
from app.core.config_schema import restart_required_fields, serialize_schema
from app.services.config_runtime import (
    ConfigRuntime,
    normalize_changed_section,
    normalize_changed_sections,
)


def _make_config_manager(tmp_path, ini_text: str) -> ConfigManager:
    path = tmp_path / "config.ini"
    path.write_text(ini_text, encoding="utf-8")
    cm = ConfigManager.__new__(ConfigManager)
    cm.platform = "Test"
    cm.cwd = tmp_path
    cm.config_paths = {
        "env": None,
        "mounted": tmp_path / "__no_mounted__.ini",
        "dev": tmp_path / "__no_dev__.ini",
        "default": path,
    }
    cm.active_config_path = path
    cm._config_cache = None
    cm._last_modified = 0
    cm._config_version = 0
    cm._change_listeners = []
    cm._change_dirty = False
    cm._batch_depth = 0
    cm._batch_dirty = False
    cm._batch_snapshot = None
    cm._config_load_degraded = False
    cm._load_config()
    return cm


def test_normalize_changed_section_multi_instance():
    assert normalize_changed_section("notify-email-2") == "notify-email"
    assert normalize_changed_section("notify-rule-1") == "notify-rule"
    assert normalize_changed_section("summary-daily") == "summary"
    assert normalize_changed_section("llm") == "llm"
    assert normalize_changed_sections({"notify-webhook-1", "llm"}) == {
        "notify-webhook",
        "llm",
    }


def test_restart_required_fields_schema_contract():
    fields = restart_required_fields()
    assert "web.base_path" in fields
    assert "scheduler.startup_delay" in fields
    assert "scheduler.max_concurrent_syncs" in fields
    assert "scheduler.timezone" not in fields
    schema = serialize_schema()
    assert schema["restart_required_fields"] == fields


@pytest.mark.asyncio
async def test_apply_config_changes_effects(tmp_path, monkeypatch):
    cm = _make_config_manager(
        tmp_path,
        """[auth]
username = admin
password = oldhash
[llm]
api_key = key1
[dev]
script_proxy = http://127.0.0.1:7890
[notify-email-1]
smtp_server = smtp.a
[summary-1]
cron = 0 20 * * *
[feiniu]
enabled = false
[scheduler]
timezone = Asia/Shanghai
job_timeout = 300
""",
    )
    runtime = ConfigRuntime()
    runtime._snapshot = cm.get_raw_snapshot()
    runtime._applied_version = cm.get_config_version()

    from app.services import config_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "config_manager", cm)

    fake_registry = MagicMock()
    fake_registry.apply_config_by_section = AsyncMock()
    fake_registry.apply_global_scheduler_config = AsyncMock()

    fake_notification = MagicMock()
    fake_notification.load_channels_from_config = MagicMock()

    fake_summary = MagicMock()
    fake_summary.apply_config_after_save = AsyncMock()

    fake_archive = MagicMock()
    fake_archive.reload_config = MagicMock()

    fake_security = MagicMock()
    fake_security._init_auth_config = MagicMock()
    fake_security.active_sessions = {"token": {"username": "admin"}}

    fake_feiniu = MagicMock()
    fake_feiniu.set_min_update_watermark_now = MagicMock()
    fake_feiniu.clear_min_update_watermark = MagicMock()

    with (
        patch("app.core.scheduler_registry.scheduler_registry", fake_registry),
        patch(
            "app.services.notification_service.notification_service",
            fake_notification,
        ),
        patch("app.plugins.builtin.summary.scheduler.summary_scheduler", fake_summary),
        patch(
            "app.plugins.builtin.bangumi_archive.archive.bangumi_archive", fake_archive
        ),
        patch("app.core.security.security_manager", fake_security),
        patch(
            "app.plugins.builtin.feiniu.sync_service.feiniu_sync_service", fake_feiniu
        ),
        patch("app.services.llm.reset_llm_client") as mock_reset_llm,
    ):
        with cm.batch():
            cm.set_config("llm", "api_key", "key2")
            cm.set_config("notify-email-1", "smtp_server", "smtp.b")
            cm.set_config("summary-1", "cron", "0 21 * * *")
            cm.set_config("dev", "script_proxy", "http://127.0.0.1:9999")
            cm.set_config("auth", "password", "newhash")
            cm.set_config("feiniu", "enabled", "true")
            cm.set_config("scheduler", "timezone", "UTC")
        cm.save_config()

        report = await runtime.apply_config_changes()

        assert "notify-email-1" in report.changed_sections
        mock_reset_llm.assert_called()
        fake_notification.load_channels_from_config.assert_called_once_with(cm)
        fake_summary.apply_config_after_save.assert_awaited_once()
        fake_archive.reload_config.assert_called_once()
        fake_security._init_auth_config.assert_called_once()
        assert fake_security.active_sessions == {}
        fake_feiniu.set_min_update_watermark_now.assert_called_once()
        fake_registry.apply_global_scheduler_config.assert_awaited_once_with(
            timezone_changed=True
        )
        assert any(
            call.args[0] == "notify-email-1"
            for call in fake_registry.apply_config_by_section.await_args_list
        )

        # 无变更再次调用不重复触发副作用
        call_count = mock_reset_llm.call_count
        again = await runtime.apply_config_changes()
        assert again.changed_sections == []
        assert mock_reset_llm.call_count == call_count


@pytest.mark.asyncio
async def test_apply_config_changes_sync_rebuilds_rate_limiter(tmp_path, monkeypatch):
    """[sync] 速率/突发变更后重置进程级限速器，新配置对后续请求生效"""
    from app.utils.bangumi_api import rate_limit as rl

    cm = _make_config_manager(
        tmp_path, "[sync]\napi_rate_limit = 2\napi_rate_burst = 4\n"
    )
    runtime = ConfigRuntime()
    runtime._snapshot = cm.get_raw_snapshot()
    runtime._applied_version = cm.get_config_version()

    from app.services import config_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "config_manager", cm)
    monkeypatch.setattr(rl, "config_manager", cm)

    sentinel = rl.RateLimiter(rate=5, burst=5)
    rl.reset_bgm_rate_limiter(sentinel)
    try:
        with cm.batch():
            cm.set_config("sync", "api_rate_limit", "3")
        report = await runtime.apply_config_changes()

        assert "sync" in report.changed_sections
        rebuilt = rl.get_bgm_rate_limiter()
        assert rebuilt is not sentinel
        assert rebuilt.rate == 3.0
        assert rebuilt.burst == 4
    finally:
        rl.reset_bgm_rate_limiter(None)


@pytest.mark.asyncio
async def test_apply_config_changes_explicit_sections_trigger(tmp_path, monkeypatch):
    cm = _make_config_manager(tmp_path, "[llm]\napi_key = key1\n")
    runtime = ConfigRuntime()
    runtime._snapshot = cm.get_raw_snapshot()
    runtime._applied_version = cm.get_config_version()
    from app.services import config_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "config_manager", cm)

    with patch("app.services.llm.reset_llm_client") as mock_reset:
        report = await runtime.apply_config_changes(
            changed_sections={"llm"}, force=True
        )
    assert report.changed_sections == ["llm"]
    mock_reset.assert_called_once()


@pytest.mark.asyncio
async def test_suspend_external_reload(tmp_path, monkeypatch):
    runtime = ConfigRuntime()
    assert runtime._is_suspended() is False
    with runtime.suspend_external_reload():
        assert runtime._is_suspended() is True
        # 暂停期间即使调用监听器也不排队
        runtime._on_config_changed()
    assert runtime._is_suspended() is False


@pytest.mark.asyncio
async def test_full_reload_resets_snapshot(tmp_path, monkeypatch):
    cm = _make_config_manager(tmp_path, "[llm]\napi_key = key1\n")
    runtime = ConfigRuntime()
    from app.services import config_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "config_manager", cm)

    fake_mapping = MagicMock()
    fake_mapping.reload_custom_mappings = MagicMock(return_value={})
    fake_notification = MagicMock()
    fake_notification.load_channels_from_config = MagicMock()
    fake_archive = MagicMock()
    fake_archive.reload_config = MagicMock()
    fake_security = MagicMock()
    fake_security._init_auth_config = MagicMock()
    fake_security.active_sessions = {"x": {}}
    fake_registry = MagicMock()
    fake_registry.refresh_scheduler_configs = MagicMock()

    with (
        patch("app.services.mapping_service.mapping_service", fake_mapping),
        patch(
            "app.services.notification_service.notification_service",
            fake_notification,
        ),
        patch(
            "app.plugins.builtin.bangumi_archive.archive.bangumi_archive", fake_archive
        ),
        patch("app.core.security.security_manager", fake_security),
        patch("app.core.scheduler_registry.scheduler_registry", fake_registry),
        patch("app.services.llm.reset_llm_client") as mock_reset,
    ):
        report = await runtime.apply_full_reload(clear_sessions=True)

    assert report.errors == []
    mock_reset.assert_called_once()
    fake_mapping.reload_custom_mappings.assert_called_once()
    fake_notification.load_channels_from_config.assert_called_once_with(cm)
    fake_archive.reload_config.assert_called_once()
    fake_security._init_auth_config.assert_called_once()
    assert fake_security.active_sessions == {}
    fake_registry.refresh_scheduler_configs.assert_called_once()
    assert runtime._applied_version == cm.get_config_version()

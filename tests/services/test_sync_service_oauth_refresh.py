"""SyncService 主同步链路 Bangumi OAuth 自动续期测试。"""

from __future__ import annotations

import time
from unittest.mock import MagicMock

from app.services.sync_service import SyncService


def _dev_snapshot() -> dict:
    return {
        "script_proxy": "",
        "ssl_verify": True,
        "bgm_api_proxy": "",
        "bgm_next_proxy": "",
        "ech_mode": "off",
    }


def _make_service(monkeypatch) -> SyncService:
    monkeypatch.setattr(
        "app.services.sync_service.config_manager.get_scheduler_config",
        lambda: {"max_concurrent_syncs": 1},
    )
    monkeypatch.setattr(
        "app.services.sync_service.config_manager.get_dev_http_snapshot",
        _dev_snapshot,
    )
    svc = SyncService()
    svc._bangumi_api_cache.clear()
    return svc


def _oauth_cfg(access_token: str = "OLD", expires_at: int | None = None) -> dict:
    return {
        "username": "alice",
        "access_token": access_token,
        "refresh_token": "RT",
        "auth_method": "oauth",
        "expires_at": expires_at,
        "private": False,
    }


def _fake_api_capture(monkeypatch) -> dict:
    captured: dict = {}
    api_mock = MagicMock()

    def _fake_api(**kwargs):
        captured.update(kwargs)
        return api_mock

    monkeypatch.setattr("app.services.sync_service.BangumiApi", _fake_api)
    captured["instance"] = api_mock
    return captured


def test_sync_path_skips_refresh_when_token_not_expiring(monkeypatch):
    svc = _make_service(monkeypatch)
    cfg = _oauth_cfg(expires_at=int(time.time()) + 7 * 86400)
    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(
        "app.services.bangumi.auth.bangumi_auth_service.refresh_primary_token_if_needed",
        refresh,
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_config_by_section", lambda section: cfg
    )
    captured = _fake_api_capture(monkeypatch)

    api = svc._get_bangumi_api_by_section("bangumi-alice")

    assert api is captured["instance"]
    refresh.assert_not_called()
    assert captured["access_token"] == "OLD"


def test_sync_path_refreshes_expiring_token_and_uses_new_config(monkeypatch):
    svc = _make_service(monkeypatch)
    old_cfg = _oauth_cfg(access_token="OLD", expires_at=int(time.time()) + 60)
    new_cfg = _oauth_cfg(access_token="NEW", expires_at=int(time.time()) + 604800)
    calls: list[str] = []

    def _get_cfg(section: str):
        calls.append(section)
        return old_cfg if len(calls) == 1 else new_cfg

    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(
        "app.services.bangumi.auth.bangumi_auth_service.refresh_primary_token_if_needed",
        refresh,
    )
    monkeypatch.setattr("app.core.accounts.get_bangumi_config_by_section", _get_cfg)
    captured = _fake_api_capture(monkeypatch)

    api = svc._get_bangumi_api_by_section("bangumi-alice")

    assert api is captured["instance"]
    refresh.assert_called_once_with("bangumi-alice")
    assert captured["access_token"] == "NEW"


def test_sync_user_path_refreshes_primary_account_section(monkeypatch):
    svc = _make_service(monkeypatch)
    old_cfg = _oauth_cfg(access_token="OLD", expires_at=int(time.time()) + 60)
    new_cfg = _oauth_cfg(access_token="NEW", expires_at=int(time.time()) + 604800)
    user_cfg_calls: list[str] = []

    def _get_user_cfg(name: str):
        user_cfg_calls.append(name)
        return old_cfg if len(user_cfg_calls) == 1 else new_cfg

    refresh = MagicMock(return_value=True)
    monkeypatch.setattr(
        "app.services.bangumi.auth.bangumi_auth_service.refresh_primary_token_if_needed",
        refresh,
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_sections_for_user",
        lambda name: ["bangumi-alice"],
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_config_by_section", lambda section: old_cfg
    )
    monkeypatch.setattr("app.core.accounts.get_bangumi_config_for_user", _get_user_cfg)
    captured = _fake_api_capture(monkeypatch)

    api = svc._get_bangumi_api_for_user("PlexAlice")

    assert api is captured["instance"]
    refresh.assert_called_once_with("bangumi-alice")
    assert captured["access_token"] == "NEW"


def test_sync_user_path_uses_latest_config_when_refresh_double_checked(monkeypatch):
    """持锁 double-check 返回 False 时也应重读并使用其他线程刷新后的新配置"""
    svc = _make_service(monkeypatch)
    old_cfg = _oauth_cfg(access_token="OLD", expires_at=int(time.time()) + 60)
    new_cfg = _oauth_cfg(access_token="NEW", expires_at=int(time.time()) + 604800)
    user_cfg_calls: list[str] = []

    def _get_user_cfg(name: str):
        user_cfg_calls.append(name)
        return old_cfg if len(user_cfg_calls) == 1 else new_cfg

    refresh = MagicMock(return_value=False)
    monkeypatch.setattr(
        "app.services.bangumi.auth.bangumi_auth_service.refresh_primary_token_if_needed",
        refresh,
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_sections_for_user",
        lambda name: ["bangumi-alice"],
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_config_by_section", lambda section: old_cfg
    )
    monkeypatch.setattr("app.core.accounts.get_bangumi_config_for_user", _get_user_cfg)
    captured = _fake_api_capture(monkeypatch)

    api = svc._get_bangumi_api_for_user("PlexAlice")

    assert api is captured["instance"]
    refresh.assert_called_once_with("bangumi-alice")
    assert captured["access_token"] == "NEW"


def test_sync_path_keeps_old_token_when_refresh_fails(monkeypatch):
    svc = _make_service(monkeypatch)
    cfg = _oauth_cfg(access_token="OLD", expires_at=int(time.time()) + 60)
    refresh = MagicMock(return_value=False)
    monkeypatch.setattr(
        "app.services.bangumi.auth.bangumi_auth_service.refresh_primary_token_if_needed",
        refresh,
    )
    monkeypatch.setattr(
        "app.core.accounts.get_bangumi_config_by_section", lambda section: cfg
    )
    captured = _fake_api_capture(monkeypatch)

    api = svc._get_bangumi_api_by_section("bangumi-alice")

    assert api is captured["instance"]
    refresh.assert_called_once_with("bangumi-alice")
    assert captured["access_token"] == "OLD"

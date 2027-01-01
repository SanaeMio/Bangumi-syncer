"""插件中心宿主设置 API。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, plugins as plugins_api
from app.core.config import config_manager
from app.core.scheduler_registry import JobSpec, SchedulerRegistry
from app.plugins.manager import PluginManager


@pytest.fixture
def plugins_client():
    app = FastAPI()
    app.include_router(plugins_api.router)

    async def mock_user(request=None, credentials=None):
        return {"username": "u"}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_enable_after_listing_plugins(plugins_client):
    listed = plugins_client.get("/api/plugins")
    assert listed.status_code == 200
    assert any(item["id"] == "builtin-feiniu" for item in listed.json()["items"])
    resp = plugins_client.post(
        "/api/plugins/builtin-feiniu/enable",
        json={"enabled": True, "with_deps": False},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["enabled"] is True
    plugins_client.post(
        "/api/plugins/builtin-feiniu/enable",
        json={"enabled": False, "with_deps": False},
    )


def test_list_exposes_config_urls(plugins_client):
    resp = plugins_client.get("/api/plugins")
    assert resp.status_code == 200
    by_id = {item["id"]: item for item in resp.json()["items"]}
    assert by_id["builtin-trakt"]["config_url"] == "/trakt/config"
    assert by_id["builtin-summary"]["config_url"] == "/plugins/builtin-summary/"
    assert by_id["builtin-plex"]["config_url"] == "/plugins/builtin-plex/config"
    assert by_id["builtin-plex"]["has_config"] is True
    assert by_id["builtin-notify-in-app"]["config_url"] == ""
    assert by_id["builtin-notify-in-app"]["has_config"] is False
    assert by_id["builtin-notify-webhook"]["config_url"] == (
        "/plugins/builtin-notify-webhook/config"
    )
    assert by_id["builtin-notify-webhook"]["has_config"] is True


def test_host_settings_skip_empty_github_token(plugins_client):
    config_manager.set("plugins", "github_token", "secret-token")
    config_manager.save_config()

    resp = plugins_client.put(
        "/api/plugins/settings",
        json={
            "github_topic": "bangumi-syncer-plugin",
            "github_token": "",
            "marketplace_cache_ttl": 3600,
        },
    )
    assert resp.status_code == 200
    assert config_manager.get("plugins", "github_token", fallback="") == "secret-token"


def test_disable_awaits_scheduler_stop():
    reg = SchedulerRegistry()
    runner = MagicMock()
    runner.stop = AsyncMock(return_value=True)
    reg.register_spec(JobSpec(scheduler_id="plugin:builtin-custom:main", runner=runner))

    mgr = PluginManager()
    rt = MagicMock()
    rt.instance = None
    rt.ctx = None
    rt.enabled = True
    mgr._runtimes["builtin-custom"] = rt

    with patch("app.core.scheduler_registry.scheduler_registry", reg):
        asyncio.run(mgr.disable("builtin-custom", persist=False))

    runner.stop.assert_awaited()
    assert "plugin:builtin-custom:main" not in reg.all_scheduler_ids()

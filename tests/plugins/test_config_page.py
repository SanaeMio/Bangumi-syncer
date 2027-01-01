"""插件通用配置页：有工作台则跳转，无配置项则 404。"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import pages
from app.plugins.manager import plugin_manager


def _client() -> TestClient:
    asyncio.run(plugin_manager.discover())
    app = FastAPI()
    app.include_router(pages.router)
    return TestClient(app)


def test_plex_generic_config_page():
    client = _client()
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        resp = client.get("/plugins/builtin-plex/config")
    assert resp.status_code == 200
    assert 'id="pluginConfigPage"' in resp.text
    assert 'data-plugin-id="builtin-plex"' in resp.text
    assert "返回插件中心" in resp.text
    assert "接收 Plex Webhook" in resp.text or "Plex" in resp.text
    assert "放弃更改" in resp.text


def test_trakt_config_redirects_to_workspace():
    client = _client()
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        resp = client.get("/plugins/builtin-trakt/config", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].rstrip("/").endswith("/trakt/config")


def test_in_app_notify_has_no_config_page():
    client = _client()
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        resp = client.get("/plugins/builtin-notify-in-app/config")
    assert resp.status_code == 404


def test_notify_plugin_config_embeds_channel_pane():
    client = _client()
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        resp = client.get("/plugins/builtin-notify-dingtalk/config")
    assert resp.status_code == 200
    assert 'data-channel-kind="dingtalk"' in resp.text
    assert 'id="channel-dingtalk-list"' in resp.text
    assert "添加配置" in resp.text
    assert "通知规则" in resp.text
    assert "打开配置管理" not in resp.text
    assert "pluginConfigFooter" not in resp.text
    assert "已有渠道会原样保留" in resp.text


def test_missing_plugin_config_is_404():
    client = _client()
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        resp = client.get("/plugins/no-such-plugin/config")
    assert resp.status_code == 404

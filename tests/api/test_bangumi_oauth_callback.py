"""Bangumi OAuth API 回调 / 关闭页 / 未认证分支测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import bangumi_oauth


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(bangumi_oauth.router)
    return app


async def _get(app, path: str, params: dict | None = None):
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        follow_redirects=False,
    ) as client:
        return await client.get(path, params=params)


@pytest.mark.asyncio
async def test_unauthenticated_none_returns_401_for_start(app):
    with patch(
        "app.api.bangumi_oauth.get_current_user_flexible",
        new=AsyncMock(return_value=None),
    ):
        resp = await _get(app, "/api/oauth/bangumi/start")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_disconnect_unauthenticated_none_returns_401(app):
    with patch(
        "app.api.bangumi_oauth.get_current_user_flexible",
        new=AsyncMock(return_value=None),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post("/api/oauth/bangumi/disconnect")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_start_get_auth_url_value_error_returns_400(app):
    with (
        patch(
            "app.api.bangumi_oauth.get_current_user_flexible",
            new=AsyncMock(return_value={"username": "admin"}),
        ),
        patch(
            "app.api.bangumi_oauth.bangumi_auth_service.get_auth_url",
            side_effect=ValueError("redirect_uri 非法"),
        ),
    ):
        resp = await _get(app, "/api/oauth/bangumi/start")
    assert resp.status_code == 400
    assert "redirect_uri" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_callback_missing_code_or_state_redirects_error(app):
    resp = await _get(app, "/api/oauth/bangumi/callback", {"code": "abc"})
    assert resp.status_code == 302
    assert "result=error" in resp.headers["location"]


@pytest.mark.asyncio
async def test_callback_success_redirects_success(app):
    with patch(
        "app.api.bangumi_oauth.bangumi_auth_service.exchange_code_for_token"
    ) as exchange:
        resp = await _get(
            app, "/api/oauth/bangumi/callback", {"code": "abc", "state": "s1"}
        )
    assert resp.status_code == 302
    assert "result=success" in resp.headers["location"]
    exchange.assert_called_once_with("abc", "s1")


@pytest.mark.asyncio
async def test_callback_exchange_error_redirects_error(app):
    with patch(
        "app.api.bangumi_oauth.bangumi_auth_service.exchange_code_for_token",
        side_effect=RuntimeError("token exchange failed"),
    ):
        resp = await _get(
            app, "/api/oauth/bangumi/callback", {"code": "abc", "state": "s1"}
        )
    assert resp.status_code == 302
    assert "result=error" in resp.headers["location"]


@pytest.mark.asyncio
async def test_close_page_success_and_failure(app):
    ok_resp = await _get(app, "/api/oauth/bangumi/close")
    fail_resp = await _get(app, "/api/oauth/bangumi/close", {"result": "error"})
    assert ok_resp.status_code == 200
    assert "授权成功" in ok_resp.text
    assert "BANGUMI-OAUTH-COMPLETE" in ok_resp.text
    assert fail_resp.status_code == 200
    assert "授权失败" in fail_resp.text

"""Trakt /oauth/token 刷新请求与心跳异常分支测试。"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.trakt import token_refresher as tr


def _mock_http_client(response=None, request_exc=None) -> MagicMock:
    client = MagicMock()
    client.prefix.return_value = client
    client.success_tpl.return_value = client
    client.failure_tpl.return_value = client
    client.request = AsyncMock(return_value=response, side_effect=request_exc)
    client.aclose = AsyncMock()
    return client


def _response(status_code: int, *, json_data=None, text: str = ""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data or {}
    return resp


@pytest.mark.asyncio
async def test_call_oauth_token_success_returns_ok_and_closes_http():
    payload = {"access_token": "a", "refresh_token": "r"}
    resp = _response(200, json_data=payload)
    client = _mock_http_client(response=resp)
    with patch.object(tr, "AsyncHttpClient", return_value=client):
        result = await tr._call_oauth_token("ref-token")

    assert result == ("ok", payload, None)
    client.request.assert_awaited_once()
    args, kwargs = client.request.call_args
    assert args[:2] == ("POST", tr.TRAKT_OAUTH_TOKEN_URL)
    assert kwargs["json"] == {
        "grant_type": "refresh_token",
        "refresh_token": "ref-token",
        "client_id": tr.TRAKT_API_KEY,
    }
    assert kwargs["headers"]["content-type"] == "application/json"
    assert "Firefox" in kwargs["headers"]["user-agent"]
    client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_oauth_token_invalid_grant_returns_expired():
    body = '{"error":"invalid_grant","error_description":"expired"}'
    resp = _response(400, text=body)
    client = _mock_http_client(response=resp)
    with patch.object(tr, "AsyncHttpClient", return_value=client):
        result = await tr._call_oauth_token("bad-refresh")

    assert result == ("invalid_grant", None, body[:200])
    client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_oauth_token_http_error_truncates_body():
    body = "x" * 300
    resp = _response(500, text=body)
    client = _mock_http_client(response=resp)
    with patch.object(tr, "AsyncHttpClient", return_value=client):
        result = await tr._call_oauth_token("ref-token")

    status, data, error = result
    assert status == "error"
    assert data is None
    assert error == f"HTTP 500: {'x' * 200}"
    client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_oauth_token_exception_returns_error_and_closes_http():
    client = _mock_http_client(request_exc=RuntimeError("connection reset"))
    with patch.object(tr, "AsyncHttpClient", return_value=client):
        result = await tr._call_oauth_token("ref-token")

    assert result == ("error", None, "connection reset")
    client.aclose.assert_awaited_once()


def test_resolve_expires_at_prefers_expires_at_and_falls_back_to_expires_in():
    assert tr._resolve_expires_at({"expires_at": 9999, "expires_in": 1}) == 9999
    with patch.object(tr.time, "time", return_value=1000.0):
        assert tr._resolve_expires_at({"expires_in": 3600}) == 4600
        assert tr._resolve_expires_at({}) == 1000 + tr.DEFAULT_EXPIRES_IN


@pytest.mark.asyncio
async def test_heartbeat_returns_empty_when_config_query_fails():
    with (
        patch.object(
            tr.database_manager,
            "get_trakt_configs_with_sync_enabled",
            side_effect=RuntimeError("db down"),
        ),
        patch.object(tr, "logger") as mock_logger,
    ):
        result = await tr.heartbeat_all_users()

    assert result == {"checked": 0, "ok": 0, "expired": 0, "failed": 0, "skipped": 0}
    mock_logger.error.assert_called_once()


@pytest.mark.asyncio
async def test_heartbeat_counts_user_refresh_exception_as_failed():
    cfg = {
        "user_id": "u1",
        "access_token": "tok",
        "refresh_token": "ref",
        "expires_at": int(time.time()) + 100000,
        "enabled": 1,
        "sync_interval": "0 */6 * * *",
        "sync_filter_enabled": 1,
        "last_sync_time": None,
        "auth_type": "bearer",
        "created_at": 1,
        "updated_at": 1,
    }
    with (
        patch.object(
            tr.database_manager,
            "get_trakt_configs_with_sync_enabled",
            return_value=[cfg],
        ),
        patch.object(
            tr, "refresh_user_bearer", new=AsyncMock(side_effect=RuntimeError("boom"))
        ),
        patch.object(tr, "logger") as mock_logger,
    ):
        result = await tr.heartbeat_all_users()

    assert result["checked"] == 1
    assert result["failed"] == 1
    mock_logger.error.assert_called_once()
    mock_logger.info.assert_called_once()

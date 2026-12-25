"""还原点 API 测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.api.restore_point import router as restore_point_router
from app.services import restore_point_service as rp
from app.services.restore_point_service import RestorePointError


@pytest.fixture
def auth_app():
    app = FastAPI()
    app.include_router(restore_point_router)

    async def mock_user(request=None, credentials=None):
        return {"username": "tester", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def unauth_app():
    app = FastAPI()
    app.include_router(restore_point_router)
    yield app


@pytest.mark.asyncio
async def test_restore_point_endpoints_require_login(unauth_app):
    with (
        patch.object(
            deps.security_manager,
            "get_auth_config",
            return_value={"enabled": True},
        ),
        patch.object(deps.security_manager, "cleanup_expired_sessions"),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=unauth_app), base_url="http://test"
        ) as client:
            for method, url in (
                ("GET", "/api/config/restore-point/summary"),
                ("POST", "/api/config/restore-point/export"),
                ("POST", "/api/config/restore-point/import/missing"),
            ):
                response = await client.request(
                    method, url, json={} if method == "POST" else None
                )
                assert response.status_code == 401, (method, url)


@pytest.mark.asyncio
async def test_summary_ok(auth_app):
    with patch(
        "app.api.restore_point.rp.collect_export_summary",
        return_value={"config_sections": 3, "accounts": 1},
    ):
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.get("/api/config/restore-point/summary")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["summary"]["config_sections"] == 3
    assert "app-theme" in payload["data"]["browser_preference_keys"]


@pytest.mark.asyncio
async def test_export_returns_zip_with_no_store_headers(auth_app, tmp_path):
    zip_path = tmp_path / "restore-point.zip"
    zip_path.write_bytes(b"PK-test")
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    result = rp.RestorePointBuildResult(
        zip_path=zip_path,
        work_dir=work_dir,
        filename="bangumi-syncer-restore-point-20260101_000000.zip",
        size=7,
        summary={},
    )
    with patch(
        "app.api.restore_point.rp.build_export", return_value=result
    ) as mock_build:
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config/restore-point/export",
                json={"browser_preferences": {"app-theme": "dark"}},
            )
    assert response.status_code == 200
    assert response.content == b"PK-test"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert (
        response.headers["x-restore-point-filename"]
        == "bangumi-syncer-restore-point-20260101_000000.zip"
    )
    mock_build.assert_called_once_with({"app-theme": "dark"})
    # 下载后台任务清理工作目录
    assert not work_dir.exists()


@pytest.mark.asyncio
async def test_inspect_rejects_oversized_upload(auth_app, tmp_path, monkeypatch):
    temp_path = tmp_path / "upload.zip"
    monkeypatch.setattr(rp, "MAX_RESTORE_POINT_UPLOAD_BYTES", 8)
    monkeypatch.setattr(rp, "create_upload_temp_path", lambda: temp_path)
    async with AsyncClient(
        transport=ASGITransport(app=auth_app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/config/restore-point/inspect",
            files={"file": ("restore.zip", b"x" * 32, "application/zip")},
        )
    assert response.status_code == 413
    assert not temp_path.exists()


@pytest.mark.asyncio
async def test_inspect_success_passes_temp_path(auth_app, tmp_path, monkeypatch):
    temp_path = tmp_path / "upload.zip"
    preview = {
        "import_id": "abc123",
        "source": {"app_version": "1.0.0"},
        "summary": {"accounts": 2},
        "browser_preferences": {},
        "warnings": [],
    }
    monkeypatch.setattr(rp, "create_upload_temp_path", lambda: temp_path)
    with patch(
        "app.api.restore_point.rp.inspect_upload", return_value=preview
    ) as mock_inspect:
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config/restore-point/inspect",
                files={"file": ("restore.zip", b"zipdata", "application/zip")},
            )
    assert response.status_code == 200
    assert response.json()["data"]["import_id"] == "abc123"
    mock_inspect.assert_called_once_with(temp_path)


@pytest.mark.asyncio
async def test_inspect_maps_validation_error_and_cleans_temp(
    auth_app, tmp_path, monkeypatch
):
    temp_path = tmp_path / "upload.zip"
    monkeypatch.setattr(rp, "create_upload_temp_path", lambda: temp_path)
    with patch(
        "app.api.restore_point.rp.inspect_upload",
        side_effect=RestorePointError("不是合法 zip"),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config/restore-point/inspect",
                files={"file": ("restore.zip", b"zipdata", "application/zip")},
            )
    assert response.status_code == 400
    assert "不是合法 zip" in response.json()["detail"]
    assert not temp_path.exists()


@pytest.mark.asyncio
async def test_import_returns_result_and_clears_cookie(auth_app):
    result_data = {
        "summary": {"accounts": 1},
        "browser_preferences": {"app-theme": "dark"},
        "need_relogin": True,
        "restart_required_fields": ["web.base_path"],
        "warnings": [],
    }
    with patch(
        "app.api.restore_point.rp.apply_import",
        new=AsyncMock(return_value=result_data),
    ) as mock_apply:
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config/restore-point/import/import-1", json={}
            )
    assert response.status_code == 200
    assert response.json()["data"] == result_data
    mock_apply.assert_awaited_once_with("import-1")
    set_cookies = response.headers.get_list("set-cookie")
    assert any("session_token=" in cookie for cookie in set_cookies)


@pytest.mark.asyncio
async def test_import_maps_service_error(auth_app):
    with patch(
        "app.api.restore_point.rp.apply_import",
        new=AsyncMock(
            side_effect=RestorePointError("还原点不存在或已过期", status_code=404)
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config/restore-point/import/missing", json={}
            )
    assert response.status_code == 404
    assert "已过期" in response.json()["detail"]


@pytest.mark.asyncio
async def test_discard_pending_import(auth_app):
    with patch(
        "app.api.restore_point.rp.discard_pending_import", return_value=True
    ) as mock_discard:
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.delete("/api/config/restore-point/inspect/import-1")
    assert response.status_code == 200
    assert response.json()["data"]["deleted"] is True
    mock_discard.assert_called_once_with("import-1")

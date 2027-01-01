"""
Trakt API测试
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.plugins.builtin.trakt import api as trakt
from app.plugins.builtin.trakt.dto import TraktConfig


@pytest.fixture
def app_with_auth():
    """创建带有认证的测试应用"""
    app = FastAPI()
    app.include_router(trakt.router)

    async def mock_get_current_user(request=None, credentials=None):
        return {"username": "testuser", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_get_current_user

    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def mock_trakt_auth_service():
    """模拟 Trakt 认证服务"""
    with patch("app.plugins.builtin.trakt.api.trakt_auth_service") as mock_auth:
        mock_auth.init_oauth = AsyncMock(
            return_value={
                "auth_url": "https://auth.trakt.tv/oauth/authorize",
                "state": "test_state",
            }
        )
        mock_auth.consume_oauth_state.return_value = {
            "account_key": "test_user",
            "redirect_uri": "http://localhost:8000/api/trakt/auth/callback",
            "code_verifier": "test_verifier",
        }
        mock_auth.extract_user_id_from_state.return_value = "test_user"
        mock_auth.handle_callback = AsyncMock(
            return_value=MagicMock(success=True, message="Authorized successfully")
        )
        mock_auth.get_user_trakt_config.return_value = MagicMock(
            user_id="test_user",
            enabled=True,
            sync_interval="0 */6 * * *",
            sync_filter_enabled=True,
            last_sync_time=None,
            access_token="test_token",
            is_token_expired=lambda: False,
            expires_at=None,
            auth_type="oauth",
            to_dict=lambda: {},
        )
        mock_auth.disconnect_trakt.return_value = True

        yield mock_auth


@pytest.fixture
def mock_trakt_scheduler():
    """模拟 Trakt 调度器"""
    with patch("app.plugins.builtin.trakt.api.trakt_scheduler") as mock_scheduler:
        mock_scheduler.get_user_job_status.return_value = {"next_run_time": 9999999999}
        mock_scheduler.remove_user_job.return_value = None
        mock_scheduler.add_user_job.return_value = None

        yield mock_scheduler


@pytest.fixture
def mock_trakt_sync_service():
    """模拟 Trakt 同步服务"""
    with patch("app.plugins.builtin.trakt.api.trakt_sync_service") as mock_sync:
        mock_sync.start_user_sync_task = AsyncMock(return_value="test_job_123")

        yield mock_sync


@pytest.fixture
def mock_config_manager():
    """模拟配置管理器"""
    with patch("app.plugins.builtin.trakt.api.config_manager") as mock_cm:
        mock_cm.get_trakt_config.return_value = {
            "client_id": "test_client_id",
            "client_secret": "test_client_secret",
            "redirect_uri": "http://localhost:8000/api/trakt/auth/callback",
        }

        yield mock_cm


@pytest.fixture
def mock_database_manager():
    """模拟数据库管理器

    save_trakt_config 经由 trakt_auth_service.save_config 调用，
    get_sync_records 经由 sync_service.get_sync_records 调用，
    因此需要同时 patch 两个服务模块的 database_manager 引用。
    """
    with patch("app.plugins.builtin.trakt.auth.database_manager") as mock_db:
        mock_db.save_trakt_config.return_value = True
        mock_db.get_sync_records.return_value = {
            "records": [
                {"status": "success"},
                {"status": "success"},
                {"status": "error"},
            ]
        }
        with patch("app.services.sync_service.database_manager", mock_db):
            yield mock_db


@pytest.mark.asyncio
async def test_init_trakt_auth(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_trakt_sync_service,
    mock_config_manager,
):
    """测试初始化 Trakt 授权"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/trakt/auth/init",
            json={"user_id": "test_user"},
        )
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_init_trakt_auth_failure(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_trakt_sync_service,
    mock_config_manager,
):
    """测试初始化 Trakt 授权失败"""
    mock_trakt_auth_service.init_oauth.return_value = None

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/trakt/auth/init",
            json={"user_id": "test_user"},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_init_trakt_auth_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_trakt_sync_service,
    mock_config_manager,
):
    """测试初始化 Trakt 授权抛出异常"""
    mock_trakt_auth_service.init_oauth = AsyncMock(side_effect=RuntimeError("boom"))

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/trakt/auth/init",
            json={"user_id": "test_user"},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_get_trakt_config(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试获取 Trakt 配置"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")
        assert response.status_code == 200
        data = response.json()
        assert "client_id" in data


@pytest.mark.asyncio
async def test_get_trakt_config_no_config(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试获取不存在的 Trakt 配置"""
    mock_trakt_auth_service.get_user_trakt_config.return_value = None

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")
        assert response.status_code == 200
        data = response.json()
        assert data["is_connected"] is False


@pytest.mark.asyncio
async def test_get_trakt_config_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试获取 Trakt 配置时抛出异常"""
    mock_trakt_auth_service.get_user_trakt_config.side_effect = RuntimeError("db error")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_update_trakt_config(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试更新 Trakt 配置"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config",
            json={"enabled": True, "sync_interval": "0 */6 * * *"},
        )
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_update_trakt_config_bearer_fields(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """更新凭证模式与 Bearer 凭证（保存时验证并刷新）"""
    # 首次读取为 oauth 配置；validate_and_save_bearer 落库后重读为 bearer 配置
    config = mock_trakt_auth_service.get_user_trakt_config.return_value
    config.auth_type = "oauth"
    reloaded = MagicMock()
    reloaded.auth_type = "bearer"
    reloaded.user_id = "testuser"
    reloaded.access_token = "new-token"
    reloaded.is_token_expired.return_value = False
    reloaded.expires_at = 1_700_000_000
    reloaded.enabled = True
    reloaded.sync_interval = "0 */6 * * *"
    reloaded.sync_filter_enabled = True
    reloaded.last_sync_time = None
    mock_trakt_auth_service.get_user_trakt_config.side_effect = [config, reloaded]
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        mock_validate.return_value = {
            "success": True,
            "message": "凭证有效，已保存",
            "expires_at": 1_700_000_000,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={
                    "auth_type": "bearer",
                    "refresh_token": "refresh-tok",
                },
            )
        assert response.status_code == 200
        mock_validate.assert_awaited_once_with("testuser", "refresh-tok")
        mock_trakt_auth_service.update_config_fields.assert_called_once()


@pytest.mark.asyncio
async def test_update_trakt_config_bearer_invalid_400(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """凭证验证失败 → 400 且不保存"""
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        mock_validate.return_value = {
            "success": False,
            "message": "凭证无效或已过期（invalid_grant），请重新从浏览器复制",
            "expires_at": None,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={
                    "refresh_token": "bad-refresh",
                },
            )
        assert response.status_code == 400
        mock_trakt_auth_service.update_config_fields.assert_not_called()


@pytest.mark.asyncio
async def test_update_trakt_config_bearer_blank_keeps_existing(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """token 留空表示不修改（不触发验证，保留现有凭证）"""
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={"auth_type": "oauth", "refresh_token": ""},
            )
        assert response.status_code == 200
        mock_validate.assert_not_called()
        config = mock_trakt_auth_service.get_user_trakt_config.return_value
        assert config.auth_type == "oauth"
        mock_trakt_auth_service.update_config_fields.assert_called_once()


@pytest.mark.asyncio
async def test_switch_to_bearer_without_tokens_400(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """只切模式不提供新凭证：拒绝（避免拿 oauth 凭证打 apiz 域）"""
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={"auth_type": "bearer"},
            )
        assert response.status_code == 400
        assert "Bearer 模式" in response.json()["detail"]
        mock_validate.assert_not_called()
        mock_trakt_auth_service.update_config_fields.assert_not_called()


@pytest.mark.asyncio
async def test_switch_to_oauth_from_bearer_requires_reauth(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """bearer → oauth 只改标记：拒绝，要求重新授权"""
    config = mock_trakt_auth_service.get_user_trakt_config.return_value
    config.auth_type = "bearer"
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={"auth_type": "oauth"},
            )
        assert response.status_code == 400
        assert "重新授权" in response.json()["detail"]
        mock_validate.assert_not_called()
        mock_trakt_auth_service.update_config_fields.assert_not_called()


@pytest.mark.asyncio
async def test_switch_to_bearer_with_tokens_ok(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """切到 bearer 且本次提供凭证：校验通过后保存"""
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        mock_validate.return_value = {
            "success": True,
            "message": "凭证有效，已保存",
            "expires_at": 1_700_000_000,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={
                    "auth_type": "bearer",
                    "refresh_token": "refresh-tok",
                },
            )
        assert response.status_code == 200
        mock_validate.assert_awaited_once_with("testuser", "refresh-tok")
        mock_trakt_auth_service.update_config_fields.assert_called_once()


@pytest.mark.asyncio
async def test_bearer_tokens_with_oauth_mode_rejected_no_side_effect(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """提交 Bearer 凭证却要求 oauth 模式：在落库前拒绝（无副作用）"""
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={
                    "auth_type": "oauth",
                    "refresh_token": "refresh-tok",
                },
            )
        assert response.status_code == 400
        # 关键：validate 不应被调用（否则 Bearer 凭证已落库却返回 400）
        mock_validate.assert_not_called()
        mock_trakt_auth_service.update_config_fields.assert_not_called()


@pytest.mark.asyncio
async def test_update_bearer_refresh_only(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """仅提供 refresh_token（access 可选）：正常验证并保存"""
    config = mock_trakt_auth_service.get_user_trakt_config.return_value
    config.auth_type = "oauth"
    reloaded = MagicMock()
    reloaded.auth_type = "bearer"
    reloaded.user_id = "testuser"
    reloaded.access_token = "new-token"
    reloaded.is_token_expired.return_value = False
    reloaded.expires_at = 1_700_000_000
    reloaded.enabled = True
    reloaded.sync_interval = "0 */6 * * *"
    reloaded.sync_filter_enabled = True
    reloaded.last_sync_time = None
    mock_trakt_auth_service.get_user_trakt_config.side_effect = [config, reloaded]
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        mock_validate.return_value = {
            "success": True,
            "message": "凭证有效，已保存",
            "expires_at": 1_700_000_000,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={"refresh_token": "refresh-tok"},
            )
        assert response.status_code == 200
        mock_validate.assert_awaited_once_with("testuser", "refresh-tok")


@pytest.mark.asyncio
async def test_update_non_credential_fields_not_touching_tokens(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """只更新非凭证字段：update_config_fields 收到白名单字段，不含 token 列"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config",
            json={"enabled": True, "sync_interval": "0 */6 * * *"},
        )
    assert response.status_code == 200
    mock_trakt_auth_service.update_config_fields.assert_called_once()
    user_id, updates = mock_trakt_auth_service.update_config_fields.call_args[0]
    assert user_id == "testuser"
    assert set(updates.keys()) == {"enabled", "sync_interval"}
    assert "access_token" not in updates
    assert "refresh_token" not in updates
    assert "expires_at" not in updates


@pytest.mark.asyncio
async def test_get_trakt_config_bearer_status(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """GET 返回 Bearer 凭证状态，但不回显 token 本身"""
    config = mock_trakt_auth_service.get_user_trakt_config.return_value
    config.auth_type = "bearer"
    config.access_token = "secret-token"
    config.expires_at = 1_700_000_000
    config.is_token_expired = lambda: False

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")
        assert response.status_code == 200
        data = response.json()
        assert data["auth_type"] == "bearer"
        assert data["token_configured"] is True
        assert data["token_status"] == "active"
        assert data["token_expires_at"] == 1_700_000_000
        # token 值绝不回显
        assert "access_token" not in data
        assert "secret-token" not in json.dumps(data)


@pytest.mark.asyncio
async def test_get_trakt_config_bearer_expired_status(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """凭证过期时 token_status 为 expired"""
    config = mock_trakt_auth_service.get_user_trakt_config.return_value
    config.auth_type = "bearer"
    config.access_token = "tok"
    config.expires_at = 1_000_000_000
    config.is_token_expired = lambda: True

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")
        assert response.status_code == 200
        data = response.json()
        assert data["token_status"] == "expired"
        assert data["is_connected"] is False


@pytest.mark.asyncio
async def test_update_trakt_config_creates_bearer_when_no_config(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """无既有配置时可通过 Bearer 凭证直接创建（不依赖 OAuth 授权）"""
    existing = mock_trakt_auth_service.get_user_trakt_config.return_value
    mock_trakt_auth_service.get_user_trakt_config.side_effect = [None, existing]
    with patch(
        "app.plugins.builtin.trakt.api.validate_and_save_bearer", new_callable=AsyncMock
    ) as mock_validate:
        mock_validate.return_value = {
            "success": True,
            "message": "凭证有效，已保存",
            "expires_at": 1_700_000_000,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/trakt/config",
                json={
                    "refresh_token": "refresh-tok",
                },
            )
        assert response.status_code == 200
        mock_validate.assert_awaited_once_with("testuser", "refresh-tok")
        # 无其他字段更新：凭证已由 validate_and_save_bearer 落库，无需再写
        mock_trakt_auth_service.update_config_fields.assert_not_called()


@pytest.mark.asyncio
async def test_update_trakt_config_not_found(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试更新不存在的 Trakt 配置"""
    mock_trakt_auth_service.get_user_trakt_config.return_value = None

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config",
            json={"enabled": True, "sync_interval": "0 */6 * * *"},
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_update_trakt_config_save_failure(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试更新 Trakt 配置保存失败"""
    mock_trakt_auth_service.update_config_fields.return_value = False

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config",
            json={"enabled": True, "sync_interval": "0 */6 * * *"},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_update_trakt_config_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试更新 Trakt 配置时抛出异常"""
    mock_trakt_auth_service.get_user_trakt_config.side_effect = RuntimeError("fail")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config",
            json={"enabled": True},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_update_trakt_api_config(app_with_auth, mock_config_manager):
    """测试更新 Trakt API 配置"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config/api",
            json={
                "client_id": "new_client_id",
                "client_secret": "new_client_secret",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True


@pytest.mark.asyncio
async def test_update_trakt_api_config_skips_empty_client_secret(
    app_with_auth, mock_config_manager
):
    """client_secret 为空字符串时不应调用 set 覆盖已有密文。"""
    mock_config_manager.reset_mock()
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config/api",
            json={"client_id": "new_only", "client_secret": ""},
        )

    assert response.status_code == 200
    secret_calls = [
        c
        for c in mock_config_manager.set.call_args_list
        if len(c[0]) >= 2 and c[0][0] == "trakt" and c[0][1] == "client_secret"
    ]
    assert secret_calls == []
    id_calls = [
        c
        for c in mock_config_manager.set.call_args_list
        if len(c[0]) >= 2 and c[0][0] == "trakt" and c[0][1] == "client_id"
    ]
    assert len(id_calls) == 1
    assert id_calls[0][0][2] == "new_only"


@pytest.mark.asyncio
async def test_update_trakt_api_config_clears_client_secret(
    app_with_auth, mock_config_manager
):
    """clear_client_secret=True 时应清空已保存的 client_secret（迁移至 PKCE 模式）。"""
    mock_config_manager.reset_mock()
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config/api",
            json={"client_id": "pkce_cid", "clear_client_secret": True},
        )

    assert response.status_code == 200
    mock_config_manager.set.assert_any_call("trakt", "client_id", "pkce_cid")
    mock_config_manager.set.assert_any_call("trakt", "client_secret", "")


@pytest.mark.asyncio
async def test_update_trakt_api_config_with_redirect_uri(
    app_with_auth, mock_config_manager
):
    """测试更新 redirect_uri"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config/api",
            json={"redirect_uri": "https://example.com/callback"},
        )
    assert response.status_code == 200
    mock_config_manager.set.assert_any_call(
        "trakt", "redirect_uri", "https://example.com/callback"
    )


@pytest.mark.asyncio
async def test_update_trakt_api_config_exception(app_with_auth, mock_config_manager):
    """测试更新 Trakt API 配置时抛出异常"""
    mock_config_manager.get_trakt_config.side_effect = RuntimeError("fail")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/trakt/config/api",
            json={"client_id": "new"},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_email_login_start_success(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """邮箱登录：发送验证码成功 → 200 + retry_after 字段"""
    with patch(
        "app.plugins.builtin.trakt.api.start_email_login", new_callable=AsyncMock
    ) as mock_start:
        mock_start.return_value = {
            "success": True,
            "message": "验证码已发送至 u@example.com，请查收邮件（5 分钟内有效）",
            "retry_after": None,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/trakt/email-login/start",
                json={"email": "u@example.com"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["message"]
        mock_start.assert_awaited_once()
        call = mock_start.await_args
        assert call is not None
        assert call[0][0] == "testuser"
        assert call[0][1] == "u@example.com"


@pytest.mark.asyncio
async def test_email_login_start_rate_limited_429(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """邮箱登录：冷却限流 → 429 + detail 携带 retry_after"""
    with patch(
        "app.plugins.builtin.trakt.api.start_email_login", new_callable=AsyncMock
    ) as mock_start:
        mock_start.return_value = {
            "success": False,
            "message": "发送过于频繁，请 58 秒后再试",
            "retry_after": 58,
            "rate_limited": True,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/trakt/email-login/start",
                json={"email": "u@example.com"},
            )
        assert response.status_code == 429
        detail = response.json()["detail"]
        assert detail["retry_after"] == 58
        assert "过于频繁" in detail["message"]


@pytest.mark.asyncio
async def test_email_login_start_invalid_email_400(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """邮箱登录：邮箱无效 → 400"""
    with patch(
        "app.plugins.builtin.trakt.api.start_email_login", new_callable=AsyncMock
    ) as mock_start:
        mock_start.return_value = {
            "success": False,
            "message": "邮箱格式无效",
            "retry_after": None,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/trakt/email-login/start",
                json={"email": "not-an-email"},
            )
        assert response.status_code == 400
        assert "邮箱格式无效" in response.json()["detail"]


@pytest.mark.asyncio
async def test_email_login_complete_success(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """邮箱登录：提交验证码成功 → 200 + expires_at"""
    with patch(
        "app.plugins.builtin.trakt.api.complete_email_login", new_callable=AsyncMock
    ) as mock_complete:
        mock_complete.return_value = {
            "success": True,
            "message": "登录成功，Bearer 凭证已保存并切换为 Bearer 模式",
            "expires_at": 1_700_000_000,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/trakt/email-login/complete",
                json={"otp": "123456"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["expires_at"] == 1_700_000_000
        mock_complete.assert_awaited_once()
        call = mock_complete.await_args
        assert call is not None
        assert call[0][0] == "testuser"
        assert call[0][1] == "123456"


@pytest.mark.asyncio
async def test_email_login_complete_failure_400(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """邮箱登录：验证码无效 → 400"""
    with patch(
        "app.plugins.builtin.trakt.api.complete_email_login", new_callable=AsyncMock
    ) as mock_complete:
        mock_complete.return_value = {
            "success": False,
            "message": "验证码无效或已过期，请重新输入或重新发送",
            "expires_at": None,
        }
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/trakt/email-login/complete",
                json={"otp": "000000"},
            )
        assert response.status_code == 400
        assert "验证码无效" in response.json()["detail"]


@pytest.mark.asyncio
async def test_get_trakt_sync_status(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试获取 Trakt 同步状态"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/sync/status")
        assert response.status_code == 200
        data = response.json()
        assert "success_count" in data


@pytest.mark.asyncio
async def test_get_trakt_sync_status_no_config(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试获取无配置的 Trakt 同步状态"""
    mock_trakt_auth_service.get_user_trakt_config.return_value = None

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/sync/status")
        assert response.status_code == 200
        data = response.json()
        assert data["is_running"] is False


@pytest.mark.asyncio
async def test_get_trakt_sync_status_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试获取 Trakt 同步状态时抛出异常"""
    mock_trakt_auth_service.get_user_trakt_config.side_effect = RuntimeError("fail")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/sync/status")
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_get_trakt_sync_status_no_job(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
    mock_database_manager,
):
    """测试无调度作业时的同步状态"""
    mock_trakt_scheduler.get_user_job_status.return_value = None
    mock_database_manager.get_sync_records.return_value = None

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/sync/status")
        assert response.status_code == 200
        data = response.json()
        assert data["next_sync_time"] is None


@pytest.mark.asyncio
async def test_manual_trakt_sync(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_trakt_sync_service,
    mock_config_manager,
):
    """测试手动触发 Trakt 同步"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/trakt/sync/manual",
            json={"user_id": "test_user", "full_sync": False},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True


@pytest.mark.asyncio
async def test_manual_trakt_sync_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_trakt_sync_service,
    mock_config_manager,
):
    """测试手动触发 Trakt 同步时抛出异常"""
    mock_trakt_sync_service.start_user_sync_task = AsyncMock(
        side_effect=RuntimeError("sync fail")
    )

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/trakt/sync/manual",
            json={"user_id": "test_user", "full_sync": True},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_disconnect_trakt(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试断开 Trakt 连接"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.delete("/api/trakt/disconnect")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True


@pytest.mark.asyncio
async def test_get_trakt_config_does_not_leak_client_secret(
    app_with_auth,
    mock_trakt_auth_service,
    mock_config_manager,
):
    """GET /api/trakt/config 响应不应回传 client_secret 明文。

    安全属性：client_secret 通过 client_secret_configured 布尔标记表达，
    避免敏感凭证经 API 响应泄露。
    """
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")

    assert response.status_code == 200
    data = response.json()
    # 响应不应包含 client_secret 明文字段
    assert "client_secret" not in data
    # 应以 client_secret_configured 布尔标记替代
    assert data["client_secret_configured"] is True
    # client_id 仍正常返回（非敏感）
    assert data["client_id"] == "test_client_id"


@pytest.mark.asyncio
async def test_get_trakt_config_secret_not_configured(
    app_with_auth,
    mock_trakt_auth_service,
    mock_config_manager,
):
    """client_secret 未配置时 client_secret_configured 为 False"""
    mock_config_manager.get_trakt_config.return_value = {
        "client_id": "test_client_id",
        "client_secret": "",
        "redirect_uri": "http://localhost:8000/api/trakt/auth/callback",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/config")

    assert response.status_code == 200
    data = response.json()
    assert "client_secret" not in data
    assert data["client_secret_configured"] is False


@pytest.mark.asyncio
async def test_disconnect_trakt_failure(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试断开 Trakt 连接失败"""
    mock_trakt_auth_service.disconnect_trakt.return_value = False

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.delete("/api/trakt/disconnect")
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_disconnect_trakt_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试断开 Trakt 连接时抛出异常"""
    mock_trakt_auth_service.disconnect_trakt.side_effect = RuntimeError("fail")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.delete("/api/trakt/disconnect")
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_trakt_auth_callback_no_state(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试 callback 缺少 state 参数"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/auth/callback?code=test_code")
        assert response.status_code == 302  # redirect


@pytest.mark.asyncio
async def test_trakt_auth_callback_failure(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试 callback 处理失败"""
    mock_trakt_auth_service.handle_callback = AsyncMock(
        return_value=MagicMock(success=False, message="Auth failed")
    )

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/trakt/auth/callback?code=test_code&state=test_state"
        )
        assert response.status_code == 302


@pytest.mark.asyncio
async def test_trakt_auth_callback_oauth_error_param(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """Trakt 返回 error/error_description（无 code）时应重定向至错误页而非 422。"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/trakt/auth/callback?error=invalid_request&error_description=Redirect+URI+must+use+HTTPS"
        )
        assert response.status_code == 302
        assert "status=error" in response.headers["location"]


@pytest.mark.asyncio
async def test_trakt_auth_callback_missing_code(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """缺少 code 参数时应重定向至错误页。"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/trakt/auth/callback?state=test_state")
        assert response.status_code == 302
        assert "status=error" in response.headers["location"]


@pytest.mark.asyncio
async def test_trakt_auth_callback_passes_pkce_verifier(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """回调应从 state 中取出 code_verifier 与 redirect_uri 透传给 handle_callback。"""
    with patch("app.core.accounts.get_primary_bangumi_account", return_value=None):
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.get(
                "/api/trakt/auth/callback?code=test_code&state=test_state"
            )
    assert response.status_code == 302
    assert "/trakt/auth/success" in response.headers["location"]
    mock_trakt_auth_service.handle_callback.assert_awaited_once()
    _, kwargs = mock_trakt_auth_service.handle_callback.call_args
    assert kwargs["code_verifier"] == "test_verifier"
    assert kwargs["redirect_uri"] == "http://localhost:8000/api/trakt/auth/callback"


@pytest.mark.asyncio
async def test_trakt_auth_callback_exception(
    app_with_auth,
    mock_trakt_auth_service,
    mock_trakt_scheduler,
    mock_config_manager,
):
    """测试 callback 处理时抛出异常"""
    mock_trakt_auth_service.consume_oauth_state.side_effect = RuntimeError("bad state")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/trakt/auth/callback?code=test_code&state=test_state"
        )
        assert response.status_code == 302


# ===== 以下自 test_smoke_notification_trakt_logs_proxy.py 并入 =====


@pytest.fixture
def app_trakt():
    app = FastAPI()
    app.include_router(trakt.router)

    async def mock_user():
        return {"username": "admin"}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_trakt_sync_status_with_records(app_trakt):
    tcfg = TraktConfig(
        user_id="admin",
        access_token="tok",
        enabled=True,
        last_sync_time=100,
    )
    with patch(
        "app.plugins.builtin.trakt.api.trakt_auth_service.get_user_trakt_config",
        return_value=tcfg,
    ):
        with patch(
            "app.plugins.builtin.trakt.api.trakt_scheduler.get_user_job_status",
            return_value=None,
        ):
            with patch(
                "app.services.sync_service.database_manager.get_sync_records",
                return_value={
                    "records": [
                        {"status": "success"},
                        {"status": "error"},
                    ],
                    "total": 2,
                },
            ):
                transport = ASGITransport(app=app_trakt)
                async with AsyncClient(
                    transport=transport, base_url="http://test"
                ) as ac:
                    r = await ac.get("/api/trakt/sync/status")
    assert r.status_code == 200
    body = r.json()
    assert body["success_count"] == 1
    assert body["error_count"] == 1
    assert body["total_count"] == 2


# ===== 以下自 smoke 并入 =====


async def test_trakt_get_config_when_not_linked(app_trakt):
    with patch(
        "app.plugins.builtin.trakt.api.trakt_auth_service.get_user_trakt_config",
        return_value=None,
    ):
        with patch(
            "app.plugins.builtin.trakt.api.config_manager.get_trakt_config",
            return_value={"client_id": "cid", "client_secret": "", "redirect_uri": ""},
        ):
            transport = ASGITransport(app=app_trakt)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                r = await ac.get("/api/trakt/config")
    assert r.status_code == 200
    body = r.json()
    assert body["is_connected"] is False
    assert body["client_id"] == "cid"

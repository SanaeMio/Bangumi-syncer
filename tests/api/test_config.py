"""
配置API测试
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import config, deps


@pytest.fixture
def app_with_auth():
    """创建带有认证禁用的测试应用"""
    app = FastAPI()
    app.include_router(config.router)

    async def mock_get_current_user(request=None, credentials=None):
        return {"username": "testuser", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_get_current_user

    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def mock_config_manager():
    """模拟配置管理器"""
    with patch("app.api.config.config_manager") as mock_cm:
        mock_cm.get_all_config.return_value = {
            "auth": {"username": "testuser", "password": ""},
            "bangumi": {"username": "bgmuser"},
            "sync": {"enabled": True},
        }
        mock_cm.get_config_parser.return_value = MagicMock()
        mock_cm.get_raw_snapshot.return_value = {"sync": {"enabled": "true"}}
        mock_cm.active_config_path = "/tmp/test_config.ini"
        mock_cm.save_config.return_value = None
        mock_cm.reload_config.return_value = None

        yield mock_cm


@pytest.fixture(autouse=True)
def mock_config_runtime():
    """隔离热重载副作用（具体联动由 test_config_runtime.py 覆盖）。"""
    with patch("app.api.config.config_runtime") as mock_runtime:
        mock_runtime.apply_config_changes = AsyncMock()
        yield mock_runtime


@pytest.fixture
def mock_security_manager():
    """模拟安全管理器"""
    with patch("app.api.config.security_manager") as mock_sm:
        mock_sm.get_auth_config.return_value = {"secret_key": "test_secret_key"}
        mock_sm.hash_password.return_value = (
            "hashed_password_123456789012345678901234567890123456789012345678901234"
        )
        mock_sm._init_auth_config.return_value = None

        yield mock_sm


# ========== 基础功能测试 ==========


@pytest.mark.asyncio
async def test_get_config(app_with_auth, mock_config_manager):
    """测试获取配置"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/config")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"


@pytest.mark.asyncio
async def test_get_config_with_encrypted_password(app_with_auth, mock_config_manager):
    """测试获取配置时隐藏加密密码"""
    mock_config_manager.get_all_config.return_value = {
        "auth": {
            "username": "testuser",
            "password": "a" * 64,
        }
    }

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/config")
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["auth"]["password"] == ""


@pytest.mark.asyncio
async def test_get_config_schema(app_with_auth):
    """/api/config/schema 返回 SectionMeta 序列化结构"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/config/schema")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    schema = data["data"]
    # 顶层结构
    assert "sections" in schema
    assert "config_defaults" in schema
    assert "default_true_fields" in schema
    assert "loose_true_fields" in schema
    assert "restart_required_fields" in schema
    assert "web.base_path" in schema["restart_required_fields"]
    # 段按 order 排序
    orders = [s["order"] for s in schema["sections"]]
    assert orders == sorted(orders)
    # 段同时提供连字符 name 与下划线 name_key
    for s in schema["sections"]:
        assert "name" in s
        assert "name_key" in s
        assert "-" not in s["name_key"]
    # 默认值示例
    assert schema["config_defaults"]["llm"]["max_tokens"] == 2000
    # default_true / loose_true 字段使用下划线路径
    assert "plugins.enabled" in schema["default_true_fields"]
    assert "matching.arbiter_enabled" in schema["loose_true_fields"]


@pytest.mark.asyncio
async def test_get_scheduler_status(app_with_auth):
    """/api/scheduler/status 返回调度器状态列表"""
    mock_status_list = [
        {
            "scheduler_id": "feiniu",
            "display_name": "飞牛影视",
            "jobs": [
                {
                    "job_id": "feiniu_sync",
                    "name": "飞牛同步",
                    "next_run_time": 1700000000.0,
                    "trigger": "*/15 * * * *",
                }
            ],
        },
        {
            "scheduler_id": "trakt",
            "display_name": "Trakt 同步",
            "jobs": [],
        },
    ]
    with patch(
        "app.core.scheduler_registry.scheduler_registry.get_status_list",
        return_value=mock_status_list,
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.get("/api/scheduler/status")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert isinstance(data["data"], list)
    assert len(data["data"]) == 2
    assert data["data"][0]["scheduler_id"] == "feiniu"
    assert data["data"][0]["display_name"] == "飞牛影视"
    assert len(data["data"][0]["jobs"]) == 1
    assert data["data"][0]["jobs"][0]["trigger"] == "*/15 * * * *"
    assert data["data"][1]["scheduler_id"] == "trakt"
    assert data["data"][1]["jobs"] == []


@pytest.mark.asyncio
async def test_get_scheduler_status_empty(app_with_auth):
    """/api/scheduler/status 无调度器注册时返回空列表"""
    with patch(
        "app.core.scheduler_registry.scheduler_registry.get_status_list",
        return_value=[],
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.get("/api/scheduler/status")
    assert response.status_code == 200
    assert response.json()["data"] == []


@pytest.mark.asyncio
async def test_update_config(app_with_auth, mock_config_manager, mock_security_manager):
    """测试更新配置"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/config",
            json={"auth": {"username": "newuser", "password": "newpass123"}},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"


@pytest.mark.asyncio
async def test_update_config_with_empty_password(app_with_auth, mock_config_manager):
    """测试更新配置时空密码不更新"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/config",
            json={"auth": {"username": "newuser", "password": ""}},
        )
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_update_config_ignores_bangumi_section(
    app_with_auth, mock_config_manager, mock_security_manager
):
    """POST /api/config 忽略遗留 [bangumi] 段回写（账号已迁移到 DB）。"""
    mock_config_manager.get_feiniu_config.return_value = {"enabled": False}

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        with patch(
            "app.plugins.builtin.feiniu.scheduler.feiniu_scheduler.apply_config_after_save",
            new_callable=AsyncMock,
        ):
            response = await client.post(
                "/api/config",
                json={
                    "bangumi": {
                        "username": "bgm_u",
                        "access_token": "tok",
                        "private": False,
                        "media_server_username": "plex_a,jelly_b",
                    }
                },
            )

    assert response.status_code == 200
    # bangumi 段已由 /api/bangumi/accounts 管理，set_config 不应以 "bangumi" 为 section
    for call in mock_config_manager.set_config.call_args_list:
        args, _ = call
        assert args[0] != "bangumi"


# ========== 异常路径测试 ==========


@pytest.mark.asyncio
async def test_get_config_exception(app_with_auth, mock_config_manager):
    """测试获取配置时抛出异常"""
    mock_config_manager.get_all_config.side_effect = RuntimeError("read error")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.get("/api/config")
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_update_config_exception(app_with_auth, mock_config_manager):
    """测试更新配置时抛出异常"""
    mock_config_manager.save_config.side_effect = RuntimeError("save error")

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/config",
            json={"auth": {"username": "user"}},
        )
        assert response.status_code == 500


@pytest.mark.asyncio
async def test_update_config_already_encrypted_password(
    app_with_auth, mock_config_manager, mock_security_manager
):
    """测试更新已加密的密码（长度>=64）直接保存"""
    mock_config_manager.get_feiniu_config.return_value = {"enabled": False}

    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        with patch(
            "app.plugins.builtin.feiniu.scheduler.feiniu_scheduler.apply_config_after_save",
            new_callable=AsyncMock,
        ):
            response = await client.post(
                "/api/config",
                json={"auth": {"password": "a" * 64}},
            )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_update_config_sensitive_field_skipped(
    app_with_auth, mock_config_manager
):
    """测试空敏感字段跳过更新"""
    with patch("app.api.config.is_sensitive_ini_field", return_value=True):
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config",
                json={"trakt": {"client_secret": ""}},
            )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_update_config_feiniu_scheduler_exception(
    app_with_auth, mock_config_manager
):
    """测试飞牛调度器异常被捕获"""
    mock_config_manager.get_feiniu_config.return_value = {"enabled": False}

    with patch(
        "app.plugins.builtin.feiniu.scheduler.feiniu_scheduler.apply_config_after_save",
        new_callable=AsyncMock,
        side_effect=RuntimeError("scheduler error"),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app_with_auth), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/config",
                json={"sync": {"enabled": True}},
            )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_update_config_delegates_hot_reload(
    app_with_auth, mock_config_manager, mock_config_runtime
):
    """保存配置后统一委托 config_runtime 做热重载。"""
    async with AsyncClient(
        transport=ASGITransport(app=app_with_auth), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/config",
            json={"sync": {"enabled": True}},
        )
    assert response.status_code == 200
    mock_config_runtime.apply_config_changes.assert_awaited_once_with(
        previous_snapshot={"sync": {"enabled": "true"}}
    )

"""
更多 API 端点测试
"""

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, health, logs


@pytest.fixture
def app_with_auth():
    """创建带有认证的测试应用"""
    app = FastAPI()

    # 覆盖认证依赖
    async def mock_get_current_user(request=None, credentials=None):
        return {"username": "testuser", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_get_current_user

    yield app

    # 清理覆盖
    app.dependency_overrides.clear()


class TestHealth:
    """测试健康检查端点"""

    def test_health_endpoint(self):
        """测试健康检查端点"""
        app = FastAPI()
        app.include_router(health.router)

        client = TestClient(app)

        response = client.get("/health")
        assert response.status_code == 200


class TestLogs:
    """测试日志端点"""

    def test_logs_endpoint(self, app_with_auth):
        """测试日志端点（认证已覆盖，应返回 200）"""
        app_with_auth.include_router(logs.router)

        client = TestClient(app_with_auth)

        response = client.get("/api/logs")
        assert response.status_code == 200


class TestProxy:
    """测试代理端点"""

    def test_get_system_dns(self):
        """测试获取系统 DNS（固定平台与解析结果，断言真实地址而非占位串）"""
        from app.api import proxy

        with (
            patch.object(proxy.platform, "system", return_value="Windows"),
            patch.object(
                proxy, "_get_windows_dns_servers", return_value=["8.8.8.8", "1.1.1.1"]
            ),
        ):
            dns_servers = proxy.get_system_dns_servers()

        assert dns_servers == ["8.8.8.8", "1.1.1.1"]
        assert "无法获取DNS服务器信息" not in dns_servers

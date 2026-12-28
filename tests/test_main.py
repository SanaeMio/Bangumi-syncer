"""
FastAPI 主应用测试
"""

from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


class TestMainApp:
    """主应用测试"""

    def test_app_creation(self):
        """测试应用创建"""
        # 避免在导入时触发启动事件
        with patch("app.main.startup_info"):
            with patch("app.main.config_manager"):
                with patch("app.main.mapping_service"):
                    with patch("app.main.register_schedulers"):
                        from app.main import app

                        assert app is not None

    def test_app_title(self):
        """测试应用标题"""
        with patch("app.main.startup_info"):
            with patch("app.main.config_manager"):
                with patch("app.main.mapping_service"):
                    with patch("app.main.register_schedulers"):
                        from app.main import app

                        assert app.title is not None

    def test_app_version(self):
        """测试应用版本"""
        with patch("app.main.startup_info"):
            with patch("app.main.config_manager"):
                with patch("app.main.mapping_service"):
                    with patch("app.main.register_schedulers"):
                        from app.main import app

                        assert app.version is not None

    def test_app_has_routes(self):
        """测试应用有路由"""
        with patch("app.main.startup_info"):
            with patch("app.main.config_manager"):
                with patch("app.main.mapping_service"):
                    with patch("app.main.register_schedulers"):
                        from app.main import app

                        # 检查应用有路由
                        assert len(app.routes) > 0, "No routes registered"

    def test_app_description(self):
        """测试应用描述"""
        with patch("app.main.startup_info"):
            with patch("app.main.config_manager"):
                with patch("app.main.mapping_service"):
                    with patch("app.main.register_schedulers"):
                        from app.main import app

                        assert app.description is not None


@contextmanager
def _main_lifespan_mocks(**replace: Any):
    """为 TestClient 进入/退出触发的 startup/shutdown 打桩；replace 为 patch 目标 -> patch 的 kwargs 字典。"""
    from contextlib import ExitStack

    defaults: dict[str, dict[str, Any]] = {
        "app.main.startup_info.print_info": {},
        "app.main.startup_info.print_separator": {},
        "app.main.startup_info.print_success": {},
        "app.main.startup_info.print_error": {},
        "app.main.startup_info.print_startup_complete": {},
        "app.main.config_manager.get_bangumi_configs": {"return_value": {}},
        "app.main.mapping_service.get_all_mappings": {"return_value": {}},
        "app.main.ensure_feiniu_startup_watermark": {},
        "app.main.database_manager.cleanup_pending_sync_queue": {},
        "app.main.database_manager.agent_runs.mark_residual_running_spans": {
            "new": MagicMock(return_value=0)
        },
        "app.main.config_manager.get_scheduler_config": {
            "return_value": {"startup_delay": 0}
        },
        "app.main.register_schedulers": {},
        "app.main.scheduler_registry.start_all": {"new": AsyncMock()},
        "app.main.scheduler_registry.stop_all": {"new": AsyncMock()},
        "asyncio.sleep": {"new": AsyncMock()},
    }
    merged = {**defaults, **replace}
    with ExitStack() as stack:
        for path, kw in merged.items():
            stack.enter_context(patch(path, **kw))
        yield


def test_main_lifespan_startup_and_shutdown():
    from app.main import app

    with _main_lifespan_mocks():
        with TestClient(app) as client:
            r = client.get("/health")
    assert r.status_code == 200
    assert r.json().get("status") == "healthy"


def test_main_startup_config_load_failure_logged():
    from app.main import app

    with _main_lifespan_mocks(
        **{
            "app.main.config_manager.get_bangumi_configs": {
                "side_effect": RuntimeError("cfg fail")
            }
        }
    ):
        with TestClient(app):
            pass


def test_main_startup_feiniu_watermark_failure_only_logs():
    from app.main import app

    with _main_lifespan_mocks(
        **{
            "app.main.ensure_feiniu_startup_watermark": {
                "side_effect": RuntimeError("watermark")
            }
        }
    ):
        with TestClient(app):
            pass


def test_main_startup_delayed_scheduler_start_fails():
    """start_all 抛异常时仅记录日志，不影响应用启动"""
    from app.main import app

    with _main_lifespan_mocks(
        **{
            "app.main.scheduler_registry.start_all": {
                "new": AsyncMock(side_effect=RuntimeError("start fail"))
            },
        }
    ):
        with TestClient(app):
            pass


@pytest.mark.filterwarnings("ignore:coroutine .*:RuntimeWarning")
def test_main_startup_create_task_failure_logged():
    from app.main import app

    with _main_lifespan_mocks(
        **{"asyncio.create_task": {"side_effect": RuntimeError("no task")}}
    ):
        with TestClient(app):
            pass


def test_main_shutdown_orders_scheduler_before_pool_and_db():
    """关闭顺序：先等待调度器停止，再关闭同步线程池，最后关闭数据库。"""
    from app.main import app

    order: list[str] = []

    async def stop_all():
        order.append("schedulers")

    def sync_shutdown(timeout=10.0):
        order.append("sync_pool")
        return True

    def db_close():
        order.append("database")

    with _main_lifespan_mocks(
        **{
            "app.main.scheduler_registry.stop_all": {"new": stop_all},
            "app.main.sync_service.shutdown": {"new": sync_shutdown},
            "app.main.database_manager.close": {"new": db_close},
        }
    ):
        with TestClient(app):
            pass

    assert order == ["schedulers", "sync_pool", "database"]


def test_main_shutdown_stop_all_failure_logged():
    """stop_all 抛异常时仅记录日志，不影响应用关闭"""
    from app.main import app

    with _main_lifespan_mocks(
        **{
            "app.main.scheduler_registry.stop_all": {
                "new": AsyncMock(side_effect=RuntimeError("stop fail"))
            },
        }
    ):
        with TestClient(app):
            pass


def test_main_startup_retention_defaults_to_no_cleanup():
    """缺省 sync_records_retention_days 为 0，启动时不清理历史记录。"""
    from app.core.config import config_manager
    from app.main import app

    real_get_config = config_manager.get_config

    def fake_get_config(section: str, key: str, fallback: Any = None) -> Any:
        if section == "dev" and key == "sync_records_retention_days":
            return 0
        return real_get_config(section, key, fallback)

    mock_get_config = MagicMock(side_effect=fake_get_config)
    mock_cleanup = MagicMock(return_value=0)

    with _main_lifespan_mocks(
        **{
            "app.main.config_manager.get_config": {"new": mock_get_config},
            "app.main.database_manager.cleanup_old_records": {"new": mock_cleanup},
        }
    ):
        with TestClient(app):
            pass

    mock_get_config.assert_any_call("dev", "sync_records_retention_days", 0)
    mock_cleanup.assert_called_once_with(0)


def test_main_startup_marks_residual_running_spans():
    """启动时清理未闭合 span（进程中断遗留的 running → error）。"""
    from app.main import app

    mock_mark = MagicMock(return_value=2)

    with _main_lifespan_mocks(
        **{
            "app.main.database_manager.agent_runs.mark_residual_running_spans": {
                "new": mock_mark
            }
        }
    ):
        with TestClient(app):
            pass

    mock_mark.assert_called_once()


def test_main_startup_residual_span_failure_only_logs():
    """清理异常不影响应用启动（仅日志）。"""
    from app.main import app

    with _main_lifespan_mocks(
        **{
            "app.main.database_manager.agent_runs.mark_residual_running_spans": {
                "new": MagicMock(side_effect=RuntimeError("db boom"))
            }
        }
    ):
        with TestClient(app):
            pass


class TestCspHeader:
    """CSP 头构建：默认放行 + 图片反代白名单 / 注入防护"""

    @pytest.fixture(autouse=True)
    def _no_proxy(self):
        with patch(
            "app.main.config_manager.get",
            return_value="",
        ):
            yield

    def test_img_src_allows_github_attachments(self):
        """正文图片主机（GitHub 附件）与清洗器准入同一份名单，需在 img-src 放行。"""
        from app.main import _build_csp_header

        img_src = _build_csp_header().split("img-src ", 1)[1].split(";", 1)[0]
        hosts = img_src.split()
        assert "https://github.com" in hosts
        assert "https://*.githubusercontent.com" in hosts

    def test_img_src_does_not_allow_any_https(self):
        """img-src 只放行站点自身与已配置的图片源，不整体放行 https。"""
        from app.main import _build_csp_header

        img_src = _build_csp_header().split("img-src ", 1)[1].split(";", 1)[0]
        assert "https:" not in img_src.split()

    def test_default_img_src(self):
        from app.main import _build_csp_header

        header = _build_csp_header()
        img_src = header.split("img-src ", 1)[1].split(";", 1)[0].split()
        for source in (
            "'self'",
            "data:",
            "https://lain.bgm.tv",
            "https://*.lain.bgm.tv",
            "https://github.com",
            "https://*.githubusercontent.com",
            "https://github-production-user-asset-6210df.s3.amazonaws.com",
        ):
            assert source in img_src, source
        assert "https:" not in img_src
        assert "default-src 'self'; " in header
        assert header.endswith("base-uri 'self'")

    def test_default_img_src_allows_apex_lain(self):
        """API 返回的封面使用 apex 域名，须与子域通配符一并放行。

        CSP 的 ``https://*.lain.bgm.tv`` 只匹配子域名，不匹配 ``lain.bgm.tv``
        本身；仅放行通配符时，未配置图片反代的部署会拦截仪表板封面。
        """
        from app.main import _build_csp_header

        img_src = _build_csp_header().split("img-src ", 1)[1].split(";", 1)[0]
        hosts = img_src.split()
        assert "https://lain.bgm.tv" in hosts
        assert "https://*.lain.bgm.tv" in hosts

    def test_proxy_domain_allowed(self):
        from app.main import _build_csp_header

        with patch(
            "app.main.config_manager.get",
            return_value="https://img.example.com",
        ):
            header = _build_csp_header()
        assert "https://img.example.com" in header

    def test_proxy_with_port_allowed(self):
        from app.main import _build_csp_header

        with patch(
            "app.main.config_manager.get",
            return_value="http://192.168.1.10:8123",
        ):
            header = _build_csp_header()
        assert "http://192.168.1.10:8123" in header

    @pytest.mark.parametrize(
        "bad",
        [
            "https://a.com; default-src *",
            "https://a.com'",
            "https://user:pass@a.com",
            "https://a.com/evil",
            "javascript:alert(1)",
            "https://a.com b.com",
            "not a url",
        ],
    )
    def test_invalid_proxy_rejected(self, bad):
        from app.main import _build_csp_header

        with patch("app.main.config_manager.get", return_value=bad):
            header = _build_csp_header()
        with patch("app.main.config_manager.get", return_value=""):
            assert header == _build_csp_header()

    def test_schema_mismatch_value_silently_skipped(self):
        from app.main import _build_csp_header

        with patch("app.main.config_manager.get", side_effect=ValueError):
            header = _build_csp_header()
        with patch("app.main.config_manager.get", return_value=""):
            assert header == _build_csp_header()


class TestStaticServing:
    """静态资源挂载：缓存头分档 + GZip 压缩。"""

    @staticmethod
    def _client() -> TestClient:
        from app.main import app

        return TestClient(app)

    def test_static_mount_is_cached_static_files(self):
        """挂载点用 CachedStaticFiles，而不是裸 StaticFiles。"""
        from starlette.routing import Mount

        from app.core.cached_static import CachedStaticFiles
        from app.main import app

        mounts = [r for r in app.routes if isinstance(r, Mount) and r.path == "/static"]
        assert len(mounts) == 1
        assert isinstance(mounts[0].app, CachedStaticFiles)

    def test_gzip_middleware_installed(self):
        """GZipMiddleware 已注册，CSS/JS/HTML 走压缩。"""
        from starlette.middleware.gzip import GZipMiddleware

        from app.main import app

        middlewares = [m.cls for m in app.user_middleware]
        assert GZipMiddleware in middlewares

    def test_versioned_static_has_immutable_cache_and_gzip(self):
        client = self._client()
        resp = client.get(
            "/static/css/theme-base.css?v=1.2.3",
            headers={"Accept-Encoding": "gzip"},
        )
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert resp.headers.get("content-encoding") == "gzip"

    def test_bare_static_has_one_hour_cache(self):
        client = self._client()
        resp = client.get("/static/css/theme-base.css")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "public, max-age=3600"

    def test_gzip_skipped_for_tiny_files(self):
        """低于 minimum_size(1000) 的响应不压缩，避免为小文件白花 CPU。"""
        from starlette.middleware.gzip import GZipMiddleware

        from app.main import app

        gz = next(m for m in app.user_middleware if m.cls is GZipMiddleware)
        assert gz.kwargs.get("minimum_size") == 1000

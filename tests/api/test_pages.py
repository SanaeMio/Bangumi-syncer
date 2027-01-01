"""
页面路由测试
"""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import pages

_REPO_ROOT = Path(__file__).resolve().parents[2]

# 带字标的整张 logo.png 曾被当作 rel="icon"，浏览器压成 16px 后只剩一条模糊横线。
# 这里只断言"图标链接"不再指向它（logo.png 现已删除，页面用方形图标 + 字标组合）。
_LOGO_LINK_AS_ICON = """/static/logo.png' | static_v }}"
              rel="icon\""""


class TestPages:
    """测试页面路由"""

    @staticmethod
    def _non_dashboard_html() -> dict:
        app = FastAPI()
        app.include_router(pages.router)
        client = TestClient(app)
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            return {
                path: client.get(path, follow_redirects=False).text
                for path in ("/records", "/config", "/bangumi-replay", "/logs")
            }

    def test_release_notes_modal_not_rendered_off_dashboard(self):
        """发行说明弹窗与版本/升级脚本只在仪表板输出。"""
        for path, html in self._non_dashboard_html().items():
            assert 'id="releaseNotesModal"' not in html, path
            assert "version-release.js" not in html, path
            assert "upgrade.js" not in html, path

    def test_index_page(self):
        """测试首页"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/")

        # 首页应该返回 HTML
        assert response.status_code == 200

    def test_dashboard_page(self):
        """测试仪表板页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/dashboard")

        assert response.status_code == 200

    def test_login_page(self):
        """测试登录页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/login")

        assert response.status_code == 200

    def test_config_page(self):
        """测试配置页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/config")

        assert response.status_code == 200

    def test_records_page(self):
        """测试记录页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/records")

        assert response.status_code == 200

    def test_mappings_page(self):
        """测试映射页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/mappings")

        assert response.status_code == 200

    def test_debug_page(self):
        """测试调试页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/debug")

        assert response.status_code == 200

    def test_logs_page(self):
        """测试日志页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/logs")

        assert response.status_code == 200

    def test_trakt_config_page(self):
        """测试 Trakt 配置页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/trakt/config")

        assert response.status_code == 200

    def test_trakt_auth_page(self):
        """测试 Trakt 授权页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/trakt/auth")

        assert response.status_code == 200

    def test_trakt_auth_success_page(self):
        """测试 Trakt 授权成功页面"""
        app = FastAPI()
        app.include_router(pages.router)

        client = TestClient(app)
        response = client.get("/trakt/auth/success")

        assert response.status_code == 200


class TestPagesAuthenticated:
    """测试已认证用户的页面渲染"""

    @staticmethod
    def _make_app():
        app = FastAPI()
        app.include_router(pages.router)
        return app

    def test_dashboard_authenticated(self):
        """已认证用户访问仪表板"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 200
        # 收件箱标签上的未读计数锚点（JS 通过这两个 id 写入分类未读数）
        assert 'id="inboxTabAnnCount"' in r.text
        assert 'id="inboxTabNotifCount"' in r.text

    def test_dashboard_airing_and_scheduler_cards_registered_hidden(self):
        """调度器状态卡始终登记；放送日历仅在 Archive 插件启用时出现。

        卡片在 DOM 里默认带 d-none；对应前端逻辑在卡片隐藏时不发
        /api/airing-calendar 与 /api/scheduler/status 请求。
        """
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 200
        body = r.text
        marker = 'data-dashboard-card="scheduler-status"'
        assert marker in body
        tag_start = body.rindex("<div", 0, body.index(marker))
        assert "d-none" in body[tag_start : body.index(marker)]
        assert "调度器状态" in body
        assert "cron-desc.js" in body
        if 'data-dashboard-card="airing-calendar"' in body:
            airing = 'data-dashboard-card="airing-calendar"'
            airing_start = body.rindex("<div", 0, body.index(airing))
            assert "d-none" in body[airing_start : body.index(airing)]
            assert "我在追的放送" in body
            assert "airing_calendar.js" in body

    def test_config_authenticated(self):
        """已认证用户访问配置页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/config", follow_redirects=False)
        assert r.status_code == 200

    def test_records_authenticated(self):
        """已认证用户访问记录页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/records", follow_redirects=False)
        assert r.status_code == 200

    def test_match_records_redirects_to_records(self):
        """匹配记录页重定向至同步记录"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/match-records", follow_redirects=False)
        assert r.status_code == 302
        assert "/records" in (r.headers.get("location") or "")

    def test_match_records_redirects_with_id_param(self):
        """旧链接 ?id= 重定向至同步记录并打开匹配 Tab"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/match-records?id=42", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers.get("location") or ""
        assert "open=42" in location
        assert "tab=match" in location

    def test_mappings_authenticated(self):
        """已认证用户访问映射页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/mappings", follow_redirects=False)
        assert r.status_code == 200

    def test_debug_authenticated(self):
        """已认证用户访问调试页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/debug", follow_redirects=False)
        assert r.status_code == 200

    def test_logs_authenticated(self):
        """已认证用户访问日志页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/logs", follow_redirects=False)
        assert r.status_code == 200

    def test_trakt_config_authenticated(self):
        """已认证用户访问Trakt配置页"""
        app = self._make_app()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            client = TestClient(app)
            r = client.get("/trakt/config", follow_redirects=False)
        assert r.status_code == 200
        html = r.text
        marker = 'data-nav-id="config"'
        if marker in html:
            start = html.rfind("<a ", 0, html.index(marker))
            cls = re.search(r'class="([^"]*)"', html[start : html.index(marker)])
            assert cls is not None
            assert "active" not in cls.group(1).split()


class TestPagesGuestAndRedirects:
    """未登录重定向与登录页渲染（patch cookie 用户）"""

    @pytest.mark.parametrize(
        "path",
        [
            "/dashboard",
            "/config",
            "/records",
            "/match-records",
            "/mappings",
            "/debug",
            "/logs",
            "/trakt/config",
        ],
    )
    def test_page_redirects_to_login_when_no_user(self, path):
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(pages, "get_current_user_from_cookie", return_value=None):
            client = TestClient(app)
            r = client.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert "login" in (r.headers.get("location") or "").lower()

    def test_login_page_renders_when_no_user(self):
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(pages, "get_current_user_from_cookie", return_value=None):
            client = TestClient(app)
            r = client.get("/login")
        assert r.status_code == 200

    def test_login_page_redirects_when_already_logged_in(self):
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(
            pages,
            "get_current_user_from_cookie",
            return_value={"username": "u"},
        ):
            client = TestClient(app)
            r = client.get("/login", follow_redirects=False)
        assert r.status_code == 302
        assert "dashboard" in (r.headers.get("location") or "").lower()

    def test_login_page_renders_when_auth_disabled(self):
        """认证关闭时 /login 渲染登录页，不再 302 回仪表板（否则登出后闪回）。"""
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(
            pages,
            "get_current_user_from_cookie",
            return_value={"username": "admin", "auth_disabled": True},
        ):
            client = TestClient(app)
            r = client.get("/login", follow_redirects=False)
        assert r.status_code == 200
        assert 'id="loginForm"' in r.text
        assert 'id="username"' in r.text
        assert 'id="password"' in r.text

    def test_trakt_auth_error_page_passes_query_params(self):
        app = FastAPI()
        app.include_router(pages.router)
        client = TestClient(app)
        r = client.get("/trakt/auth?status=err&message=bad+callback")
        assert r.status_code == 200
        assert len(r.content) > 0


def test_agent_runs_page():
    """运行观测页：列表 / 详情弹窗容器与共用脚本就位（已登录）"""
    app = FastAPI()
    app.include_router(pages.router)

    client = TestClient(app)
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        response = client.get("/agent-runs")

    assert response.status_code == 200
    body = response.text
    assert 'id="agent-runs-table"' in body
    assert 'id="agentRunDetailModal"' in body
    assert "agent_runs.js" in body
    assert "agent-run-steps.js" in body
    # 加载态容器（setAppTableLoading 依赖）
    assert 'id="loading"' in body
    # 项目表格样式（斑马纹/移动端行为）
    assert "app-data-table" in body


def test_dashboard_llm_trend_canvases():
    """LLM 用量趋势容器（tokens 与质量双图）随 LLM 卡片一起出现；已登录。

    LLM 卡片默认隐藏但仍会渲染进 DOM（自定义弹窗要能列出它们），
    所以这里校验「默认存在但带 d-none」与「启用后可见」。
    """
    app = FastAPI()
    app.include_router(pages.router)

    client = TestClient(app)
    with patch.object(
        pages, "get_current_user_from_cookie", return_value={"username": "u"}
    ):
        default_body = client.get("/dashboard").text
        with patch.object(pages, "_llm_cards_enabled", return_value=True):
            enabled_body = client.get("/dashboard").text

    assert 'id="llmTokensChart"' in default_body
    assert 'data-dashboard-card="llm-trend"' in default_body
    assert 'class="dashboard-grid__item d-none"' in default_body
    assert 'id="llmTokensChart"' in enabled_body
    assert 'id="llmQualityChart"' in enabled_body
    assert 'data-llm-available="0"' in default_body
    assert 'data-llm-available="1"' in enabled_body


class TestSharedModals:
    """同步详情 / 重试日志弹窗与 Toast 的层级约束。"""

    @staticmethod
    def _client() -> TestClient:
        app = FastAPI()
        app.include_router(pages.router)
        return TestClient(app)

    def test_retry_log_modal_available_on_dashboard_and_records(self):
        """重试日志弹窗由 base.html 提供：仪表板与记录页均可用、仅一份。

        详情弹窗同属 base.html，在 DOM 顺序上排在日志弹窗前面，使同时打开时日志弹窗位于上层。
        """
        client = self._client()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            for path in ("/dashboard", "/records"):
                html = client.get(path).text
                assert html.count('id="retryLogModal"') == 1, path
                assert html.index('id="recordDetailModal"') < html.index(
                    'id="retryLogModal"'
                ), path

    def test_toast_container_above_modal(self):
        """Toast 容器层级须高于 Bootstrap modal（1055）。"""
        root = Path(__file__).resolve().parents[2]
        css = (root / "static/css/toast.css").read_text(encoding="utf-8")
        block = css.split("#app-toast-stack {", 1)[1].split("}", 1)[0]
        assert "z-index: var(--app-z-toast" in block, "Toast 容器未引用 --app-z-toast"
        tokens = (root / "static/css/tokens.css").read_text(encoding="utf-8")
        match = re.search(r"--app-z-toast:\s*(\d+)", tokens)
        assert match, "未声明 --app-z-toast"
        assert int(match.group(1)) > 1055

    def test_bangumi_replay_detail_modal_does_not_collide_with_base(self):
        """replay 页自带的详情弹窗用 #replayDetailModal，base 的 #recordDetailModal 仍只有一份。"""
        client = self._client()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            html = client.get("/bangumi-replay").text
        assert html.count('id="recordDetailModal"') == 1
        assert html.count('id="replayDetailModal"') == 1
        assert html.count('id="replay-detail-content"') == 1
        assert "bangumi_replay.js" in html

    def test_bangumi_replay_splits_filter_and_result_cards(self):
        """待同步队列：筛选卡与结果卡各自独立，列表直接接在卡片头下方，页头不再重复探测按钮。"""
        client = self._client()
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            html = client.get("/bangumi-replay").text
        filter_at = html.index('id="replay-filter-card"')
        queue_at = html.index('id="replay-queue-card"')
        assert filter_at < queue_at
        filter_section = html[filter_at:queue_at]
        queue_section = html[queue_at:]
        assert 'id="filter-status"' in filter_section
        assert 'onclick="loadQueue(1)"' not in filter_section
        assert 'id="replay-filter-apply"' in filter_section
        assert "应用筛选" in filter_section
        assert 'onclick="clearReplayFilters()"' in filter_section
        assert 'id="replay-queue-table"' not in filter_section
        assert 'id="replay-result-count"' not in filter_section
        assert 'id="replay-result-count"' not in queue_section
        assert "rp-result-bar" not in queue_section
        assert 'id="replay-queue-table"' in queue_section
        assert 'id="replay-active-filters"' in queue_section
        assert 'id="replay-sheet-open"' in queue_section
        # 页头只保留批量补发与刷新；探测入口留在空状态里（由 JS 渲染）
        assert 'id="replay-batch-btn"' in html
        assert 'onclick="probeApi()"' not in html
        assert "探测 API" not in html

    def test_retry_sync_closes_detail_modal_first(self):
        """重试入口先关闭同步详情弹窗，避免日志弹窗被其遮挡。"""
        js = (
            Path(__file__).resolve().parents[2] / "static/js/sync-retry.js"
        ).read_text(encoding="utf-8")
        body = js.split("async function retrySync", 1)[1].split(
            "function startRetrySSE", 1
        )[0]
        assert "recordDetailModal" in body
        assert "hidden.bs.modal" in body


class TestSidebarCollapse:
    """侧边栏折叠：宽屏下收成图标栏，状态记在 localStorage。"""

    @staticmethod
    def _dashboard_html() -> str:
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            return TestClient(app).get("/dashboard", follow_redirects=False).text

    def test_dashboard_has_sidebar_toggle(self):
        """品牌区始终用一个方形图标，折叠按钮在品牌行右端；品牌图形用 CSS 蒙版随主题色着色。"""
        html = self._dashboard_html()
        assert 'id="sidebarCollapseBtn"' in html
        assert 'class="sidebar-brand__mark"' in html
        assert 'class="sidebar-brand__wordmark"' in html
        assert 'class="app-brand__mark"' in html
        assert 'class="app-brand__wordmark"' in html
        assert 'class="app-sidebar-logo"' not in html
        # 横版组合：方形图标 + logo 里的字标，品牌图形改由 CSS 蒙版加载，HTML 不再直接塞 img
        assert html.count("/static/apple-touch-icon.png") == 1
        assert "/static/logo-wordmark.png" not in html
        assert "/static/logo.png" not in html

    def test_sidebar_state_applied_before_paint(self):
        """展开/折叠状态在 <head> 内联脚本里先行落盘，避免刷新时闪一下。"""
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        assert "localStorage.getItem('app-sidebar')" in base
        assert "/static/js/sidebar.js" in base

    def test_collapsed_styles_present(self):
        """折叠样式与宽屏固定宽度都挂在 theme-base.css 上。"""
        css = (_REPO_ROOT / "static/css/theme-base.css").read_text(encoding="utf-8")
        assert 'html[data-sidebar="collapsed"]' in css
        assert "--app-sidebar-width" in css

    def test_nav_labels_animate_instead_of_disappearing(self):
        """菜单文字包在 .nav-link__text 里，靠 max-width 过渡滑出。"""
        html = self._dashboard_html()
        assert '<span class="nav-link__text">数据看板</span>' in html
        css = (_REPO_ROOT / "static/css/theme-base.css").read_text(encoding="utf-8")
        assert ".sidebar .nav-link__text {" in css
        assert "max-width: 12rem" in css
        collapsed = css.split(
            'html[data-sidebar="collapsed"] .sidebar .nav-link__text {', 1
        )
        assert "max-width: 0" in collapsed[1].split("}", 1)[0]

    def test_collapsed_nav_shows_label_tooltip(self):
        """折叠后悬停菜单项要有浮层标签，说清这是哪个菜单。"""
        css = (_REPO_ROOT / "static/css/theme-base.css").read_text(encoding="utf-8")
        assert "content: attr(data-sidebar-label)" in css
        js = (_REPO_ROOT / "static/js/sidebar.js").read_text(encoding="utf-8")
        assert "link.dataset.sidebarLabel = text" in js

    def test_brand_row_height_is_stable_between_states(self):
        """品牌行高度由图标决定，站名折叠时绝对定位隐藏，避免菜单上下跳。"""
        css = (_REPO_ROOT / "static/css/theme-base.css").read_text(encoding="utf-8")
        brand = css.split(".sidebar-brand {", 1)[1].split("}", 1)[0]
        assert "min-height: 2.125rem" in brand
        collapsed_name = css.split(
            'html[data-sidebar="collapsed"] .sidebar-brand__wordmark {', 1
        )[1].split("}", 1)[0]
        assert "position: absolute" in collapsed_name
        assert "opacity: 0" in collapsed_name


class TestConfigConsoleErrors:
    """配置页控制台报错的回归约束。"""

    @staticmethod
    def _config_html() -> str:
        app = FastAPI()
        app.include_router(pages.router)
        with patch.object(
            pages, "get_current_user_from_cookie", return_value={"username": "u"}
        ):
            return TestClient(app).get("/config", follow_redirects=False).text

    @staticmethod
    def _config_js() -> str:
        """配置页外链脚本源码（static/js/config/*.js）拼接。"""
        return "".join(
            p.read_text(encoding="utf-8")
            for p in sorted((_REPO_ROOT / "static/js/config").glob("*.js"))
        )

    def test_config_form_divs_balanced(self):
        """配置表单区域内的 div 必须配平。

        form 内遗留未闭合 div 时，HTML 解析器会忽略其后的 </form>，
        表单之后的内容（小屏「配置操作」卡片、调试工具导航）被解析进
        表单内部，控制台报 Multiple forms 警告。
        """
        html = self._config_html()
        start = html.index('<form id="config-form"')
        end = html.index("</form>", start)
        body = re.sub(r"<script\b.*?</script>", "", html[start:end], flags=re.S)
        opens = len(re.findall(r"<div\b", body))
        closes = body.count("</div>")
        assert opens == closes, f"配置表单区域 div 未配平：{opens} 开 / {closes} 闭"

    def test_config_toolbar_outside_form_and_directory_removed(self):
        """备份/恢复与高级开关位于页头（表单上方）；目录/侧栏节点全部移除。"""
        html = self._config_html()
        form_start = html.index('<form id="config-form"')
        assert 'class="card config-toolbar"' not in html
        toolbar = html[html.index('class="config-toolbar"') : form_start]
        assert 'class="config-toolbar__inner"' in toolbar
        assert 'class="config-toolbar__actions"' in toolbar
        assert "showExportRestorePointModal()" in toolbar
        assert "showImportRestorePointModal()" in toolbar
        assert "d-grid" not in toolbar
        assert toolbar.count("btn-outline-primary") == 2
        assert 'id="config-show-advanced"' in toolbar
        assert '<div class="col-12 config-main-col">' in html
        assert 'id="config-section-actions"' not in html
        # 工具栏已并入页头 page_actions，不再位于 .config-page 内容区
        main_start = html.index('<main id="mainContent"')
        page_start = html.index('<div class="config-page config-page--basic">')
        assert main_start < html.index('class="config-toolbar"') < page_start

        for removed in (
            "config-sidebar",
            "config-page-toc",
            "config-page-toc-links",
            "config-mobile-toc",
            "config-mobile-toc-btn",
            "config-mobile-bar",
            "config-toc-actions",
            "config-toc-reveal",
            "本页跳转",
            "配置目录",
        ):
            assert removed not in html, removed

    def test_config_account_title_and_single_advanced_toggle(self):
        """账号配置标题已改名；页面仅保留顶行工具栏中的一个高级设置开关。"""
        html = self._config_html()
        assert ">账号配置</h5>" in html
        assert "Bangumi 账号配置" not in html
        assert html.count('id="config-show-advanced"') == 1
        assert html.count('for="config-show-advanced"') == 1
        assert html.count("data-config-advanced-toggle") == 1
        assert 'id="config-show-advanced-top"' not in html
        assert 'id="config-show-advanced-mobile"' not in html
        toolbar = html[: html.index('<form id="config-form"')]
        assert 'id="config-show-advanced"' in toolbar
        assert 'for="config-show-advanced"' in toolbar

    def test_legacy_notification_lists_removed(self):
        """模板与脚本中不含旧的 Webhook / Email 列表容器与渲染函数。

        渠道配置由插件配置页内的 channel-*-list 承载；对不存在的容器赋值
        innerHTML 会抛 TypeError。
        """
        config = (_REPO_ROOT / "templates/config.html").read_text(encoding="utf-8")
        assert "channelConfigModal" not in config
        notify = (_REPO_ROOT / "templates/config/_notify.html").read_text(
            encoding="utf-8"
        )
        assert "渠道配置" not in notify
        assert "去插件中心配置渠道" in notify
        panes = (_REPO_ROOT / "templates/config/_channel_webhook.html").read_text(
            encoding="utf-8"
        )
        assert "channel-webhook-list" in panes
        for legacy in (
            "webhook-configs-container",
            "email-configs-container",
            "loadWebhookConfigs",
            "renderWebhookConfigs",
            "loadEmailConfigs",
            "renderEmailConfigs",
        ):
            assert legacy not in config, legacy

    def test_ui_utils_does_not_load_legacy_webhooks(self):
        """页面加载钩子不调用旧 Webhook 加载器。"""
        js = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        assert "loadWebhookConfigs" not in js

    def test_channel_toggles_refresh_channel_list(self):
        """渠道开关切换后刷新模态框内的列表。"""
        js = self._config_js()
        webhook = js.split("async function toggleWebhookEnabled", 1)[1]
        webhook_body = webhook.split("\nasync function ", 1)[0]
        assert "loadWebhookListInChannelModal()" in webhook_body
        email = js.split("async function toggleEmailEnabled", 1)[1]
        email_body = email.split("\nasync function ", 1)[0]
        assert "loadEmailListInChannelModal()" in email_body

    def test_config_page_has_no_debug_console_log(self):
        """配置页脚本不输出调试日志，控制台只保留错误与警告。"""
        config = (_REPO_ROOT / "templates/config.html").read_text(encoding="utf-8")
        assert "console.log(" not in config

    def test_release_notes_modal_blurs_focus_before_hide(self):
        """关闭发行说明弹窗前把焦点移出，避免 aria-hidden 阻止告警。"""
        js = (_REPO_ROOT / "static/js/version-release.js").read_text(encoding="utf-8")
        assert "hide.bs.modal" in js
        assert "active.blur()" in js

    def test_config_forms_disable_autofill(self):
        """配置页与通知渠道编辑表单声明 autocomplete=off，后代输入框不触发自动填充。"""
        config = (_REPO_ROOT / "templates/config.html").read_text(encoding="utf-8")
        forms = re.findall(r"<form\b[^>]*>", config)
        assert len(forms) == 2
        for tag in forms:
            assert 'autocomplete="off"' in tag, tag
        channel_forms = []
        for name in ("webhook", "email", "wecom", "dingtalk"):
            pane = (_REPO_ROOT / f"templates/config/_channel_{name}.html").read_text(
                encoding="utf-8"
            )
            found = re.findall(r"<form\b[^>]*>", pane)
            assert found, name
            channel_forms.extend(found)
        assert len(channel_forms) == 4
        for tag in channel_forms:
            assert 'autocomplete="off"' in tag, tag

    def test_config_controls_disable_autofill(self):
        """配置页所有文本类控件声明 autocomplete=off，令牌与密钥不使用填充服务。"""
        html = self._config_html()
        tags = re.findall(r"<(?:input|select|textarea)\b[^>]*>", html)
        assert tags
        skipped = {
            "checkbox",
            "radio",
            "file",
            "color",
            "range",
            "hidden",
            "submit",
            "button",
            "reset",
            "image",
        }
        missing = []
        for tag in tags:
            m = re.search(r'type="([^"]*)"', tag)
            if tag.startswith("<input") and m and m.group(1).lower() in skipped:
                continue
            if (
                'autocomplete="off"' not in tag
                and 'autocomplete="new-password"' not in tag
            ):
                missing.append(tag[:80])
        assert not missing, missing[:5]

    def test_config_password_inputs_ignore_password_managers(self):
        """配置页密码类输入框声明 off 并带各密码管理器的忽略属性。"""
        html = self._config_html()
        channels = "".join(
            (_REPO_ROOT / f"templates/config/_channel_{name}.html").read_text(
                encoding="utf-8"
            )
            for name in ("webhook", "email", "wecom", "dingtalk")
        )
        html = html + channels
        inputs = re.findall(r"<input\b[^>]*type=\"password\"[^>]*>", html)
        assert inputs
        for tag in inputs:
            assert 'autocomplete="off"' in tag, tag
            for attr in (
                "data-1p-ignore",
                'data-lpignore="true"',
                "data-bwignore",
                "data-protonpass-ignore",
                'data-form-type="other"',
            ):
                assert attr in tag, (attr, tag)

    def test_config_identity_fields_disable_autofill(self):
        """Chrome 视为账号名的文本框声明 off：同表单存在 new-password 时会被提示补 username。"""
        config = (_REPO_ROOT / "templates/config.html").read_text(encoding="utf-8")
        channels = "".join(
            (_REPO_ROOT / f"templates/config/_channel_{name}.html").read_text(
                encoding="utf-8"
            )
            for name in ("webhook", "email", "wecom", "dingtalk")
        )
        # 账号条目由 static/js/config/accounts.js 渲染，一并纳入检查
        source = config + channels + self._config_js()
        for marker in (
            'id="inline-email-smtp-username"',
            'id="inline-dingtalk-access-token"',
            "bangumi-account-username",
            "bangumi-account-media-username",
        ):
            idx = source.index(marker)
            tag = source[source.rindex("<input", 0, idx) : source.index(">", idx)]
            assert 'autocomplete="off"' in tag, marker
            assert "data-1p-ignore" in tag and "data-bwignore" in tag, marker

    def test_config_page_has_no_credential_autocomplete(self):
        """配置页不使用登录凭据提示，避免密码管理器填充站点账号。"""
        config = (_REPO_ROOT / "templates/config.html").read_text(encoding="utf-8")
        for hint in ('autocomplete="username"', 'autocomplete="current-password"'):
            assert hint not in config, hint

    def test_login_page_keeps_credential_autocomplete(self):
        """登录页保持凭据提示，且表单不关闭 autocomplete。"""
        login = (_REPO_ROOT / "templates/login.html").read_text(encoding="utf-8")
        assert 'autocomplete="username"' in login
        assert 'autocomplete="current-password"' in login
        assert 'autocomplete="off"' not in login
        assert '<form id="loginForm" autocomplete=' not in login

    def test_login_page_declares_favicon(self):
        """登录页为独立模板，同样声明站点图标，避免回退请求 /favicon.ico。"""
        # 图标必须是方形图标本身：整张 logo.png 带 "Bangumi-syncer" 字标，
        # 被浏览器压成 16px 时会变成一条模糊的横线
        login = (_REPO_ROOT / "templates/login.html").read_text(encoding="utf-8")
        assert 'rel="icon"' in login
        assert "/static/favicon.ico" in login
        assert _LOGO_LINK_AS_ICON not in login

    def test_login_page_exposes_password_toggle_and_inline_feedback(self):
        """登录页自带密码显隐、内联校验与 Caps Lock 提示，不依赖浏览器气泡。"""
        login = (_REPO_ROOT / "templates/login.html").read_text(encoding="utf-8")
        assert 'id="togglePasswordVisibility"' in login
        assert 'aria-pressed="false"' in login
        assert 'id="capsLockHint"' in login
        assert 'id="username-feedback"' in login
        assert 'id="password-feedback"' in login
        # 关闭原生校验气泡，改由内联反馈接管
        assert '<form id="loginForm" class="login-form" novalidate>' in login
        # 三层按钮状态叠放，无需切换 display 造成高度跳动
        for state in ("login-text", "login-submit__status", "login-submit__success"):
            assert state in login
        assert 'id="loginStatus"' in login

    def test_release_notes_render_deferred_until_open(self):
        """发行说明正文延迟到打开弹窗时渲染，页面加载阶段不注入图片。"""
        js = (_REPO_ROOT / "static/js/version-release.js").read_text(encoding="utf-8")
        assert "renderModalIfNeeded();" in js
        assert "setPendingReleaseInfo(" in js
        assert "var pendingReleaseInfo = null;" in js

    def test_release_notes_flag_invalidated_when_info_arrives_while_closed(self):
        """弹窗关闭时收到新版本信息须让已渲染标记失效。

        标记表示弹窗正文与待渲染内容是否一致；弹窗关闭时到达新信息而不清
        标记，下次打开会沿用旧正文。
        """
        js = (_REPO_ROOT / "static/js/version-release.js").read_text(encoding="utf-8")
        body = js.split("function setPendingReleaseInfo(j) {", 1)[1].split(
            "\n    }", 1
        )[0]
        else_part = body.split("} else {", 1)[1]
        assert "modalRendered = false;" in else_part

    def test_base_template_declares_favicon(self):
        """基础模板声明站点图标，避免浏览器默认请求 /favicon.ico 返回 404。"""
        # 同上：图标用方形 favicon.ico，而不是带字标的整张 logo.png
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        assert 'rel="icon"' in base
        assert "/static/favicon.ico" in base
        assert _LOGO_LINK_AS_ICON not in base

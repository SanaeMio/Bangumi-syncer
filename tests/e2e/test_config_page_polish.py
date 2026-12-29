"""配置页：全宽表单、顶行工具栏、高级设置显隐与自动保存改造。"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

BASIC_IDS = [
    "config-section-bgm",
    "config-section-sync",
    "config-section-advanced",
    "config-section-auth",
    "config-section-logs",
    "config-section-notify",
]


def _open_config(page, base_url: str) -> None:
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => !!window.ConfigPageUI && !!window.ConfigForm && "
        "document.querySelectorAll('#config-form [name]').length > 0",
        timeout=10000,
    )
    page.wait_for_timeout(350)


def _visible_section_ids(page) -> list[str]:
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('#config-form [id^="config-section-"]'))
            .filter((el) => {
                const style = getComputedStyle(el);
                return style.display !== 'none' && style.visibility !== 'hidden';
            })
            .map((el) => el.id)"""
    )


def _wait_reveal_idle(page, timeout: int = 3000) -> None:
    """等待高级设置展开/收起过渡结束并清理动画类。"""
    page.wait_for_function(
        "() => !document.querySelector('.config-page').classList.contains('config-reveal--animating')",
        timeout=timeout,
    )


def _wait_modal_shown(page, selector: str, timeout: int = 3000) -> None:
    """等待 Bootstrap 模态框打开过渡完成。

    打开动画期间 Bootstrap 的 Modal.hide() 会直接忽略（_isTransitioning 为真），
    测试若在过渡中点击关闭按钮，模态框会保持 visible 导致偶发失败。
    """
    page.wait_for_function(
        """(selector) => {
            const el = document.querySelector(selector);
            const dialog = el && el.querySelector('.modal-dialog');
            if (!el || !dialog || !el.classList.contains('show')) return false;
            const animations = el.getAnimations
                ? el.getAnimations({ subtree: true })
                : [];
            if (
                animations.some((anim) => {
                    const timing =
                        anim.effect && anim.effect.getComputedTiming
                            ? anim.effect.getComputedTiming()
                            : null;
                    // 还原点弹窗内含装饰性无限循环动画，不阻塞模态框打开完成判定
                    if (timing && timing.iterations === Infinity) return false;
                    return anim.playState === 'running';
                })
            )
                return false;
            const instance = window.bootstrap && window.bootstrap.Modal
                ? window.bootstrap.Modal.getInstance(el)
                : null;
            return !instance || instance._isTransitioning === false;
        }""",
        arg=selector,
        timeout=timeout,
    )


def _enable_advanced(page) -> None:
    """打开「显示高级设置」并等待展开过渡完成。"""
    toggle = page.locator("#config-show-advanced")
    if not toggle.is_checked():
        toggle.check()
    _wait_reveal_idle(page)


def test_config_advanced_toggle_and_wide_layout(authed_page, base_url: str):
    """默认只展示常用分区与字段，开关打开后展示全部；隐藏字段仍可序列化。"""
    page = authed_page
    page.set_viewport_size({"width": 1920, "height": 1000})
    _open_config(page, base_url)

    assert page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-page--basic')"
    )
    assert _visible_section_ids(page) == BASIC_IDS

    layout = page.evaluate(
        """() => {
            const row = document.querySelector('.config-page > .row.g-3').getBoundingClientRect();
            const main = document.querySelector('.config-main-col').getBoundingClientRect();
            const shell = document.querySelector('.app-shell').getBoundingClientRect();
            return { row: row.width, main: main.width, shell: shell.width };
        }"""
    )
    assert layout["main"] / layout["row"] > 0.98
    assert layout["main"] > layout["shell"] * 0.8
    assert (
        page.locator(
            ".config-sidebar, .config-page-toc, #config-page-toc-links, "
            "#config-mobile-bar, #config-mobile-toc"
        ).count()
        == 0
    )

    # 同步配置与安全配置高级项默认隐藏；网络高级项隐藏
    for hidden_selector in (
        "#webhook-auth-enabled",
        "#match-confidence-threshold",
        "#test-skip-permission-check",
        "#api-rate-limit",
        "#api-rate-burst",
        "#web-base-path",
        "#mcp-base-url",
        "#session-timeout",
        "#https-only",
        "#max-login-attempts",
        "#lockout-duration",
        "#log-file",
        "#sync-records-retention-days",
        "#ech-ech-config",
    ):
        assert not page.locator(hidden_selector).is_visible(), hidden_selector
    assert not page.get_by_text("匹配增强（LLM）", exact=True).is_visible()
    assert not page.get_by_text("Bangumi API 限速", exact=True).is_visible()

    # 基础模式可见内容：安全配置前三项、日志配置卡片、网络常规项
    for visible_selector in (
        "#auth-enabled",
        "#auth-username",
        "#auth-password",
        "#script-proxy",
        "#ech-mode",
        "#config-section-logs",
        "#debug-mode",
        "#log-level",
        "#config-section-notify",
    ):
        assert page.locator(visible_selector).is_visible(), visible_selector
    assert (
        "外网环境建议启用认证，修改密码后需重新登录"
        in page.locator("#config-section-auth").inner_text()
    )
    assert (
        page.locator("#config-section-auth .card-header-title").inner_text().strip()
        == "安全配置"
    )
    network_text = page.locator("#config-section-advanced").inner_text()
    assert "日志级别" not in network_text
    assert (
        page.locator("#config-section-logs .card-header-title").inner_text().strip()
        == "日志配置"
    )

    # 关闭高级设置时，隐藏卡片/字段里的字段仍在 DOM 且仍会被 ConfigForm 序列化提交
    serialized = page.evaluate("() => window.ConfigForm.serialize()")
    assert serialized["sync"]["api_rate_limit"] is not None
    assert serialized["sync"]["match_confidence_threshold"] is not None
    assert "webhook_auth_enabled" in serialized["auth"]
    assert serialized["auth"]["session_timeout"] is not None
    assert serialized["dev"]["log_level"] is not None
    assert serialized["dev"]["log_file"] is not None
    assert "sync_records_retention_days" in serialized["dev"]
    assert "ech_ech_config" in serialized["dev"]
    assert "web" in serialized and "base_path" in serialized["web"]
    assert "llm" in serialized and "api_base" in serialized["llm"]
    assert (
        "bangumi_archive" in serialized and "enabled" in serialized["bangumi_archive"]
    )
    assert "notify_airing_today" in serialized

    page.locator("#config-show-advanced").check()
    _wait_reveal_idle(page)
    ids = _visible_section_ids(page)
    assert all(section_id in ids for section_id in BASIC_IDS)
    assert "config-section-llm" in ids
    assert "config-section-bangumi-archive" in ids
    assert len(ids) > len(BASIC_IDS)
    for visible_selector in (
        "#webhook-auth-enabled",
        "#match-confidence-threshold",
        "#test-skip-permission-check",
        "#api-rate-limit",
        "#web-base-path",
        "#mcp-base-url",
        "#session-timeout",
        "#https-only",
        "#max-login-attempts",
        "#lockout-duration",
        "#log-file",
        "#sync-records-retention-days",
        "#ech-ech-config",
    ):
        assert page.locator(visible_selector).is_visible(), visible_selector
    assert page.get_by_text("匹配增强（LLM）", exact=True).is_visible()
    assert page.get_by_text("Bangumi API 限速", exact=True).is_visible()
    # 通知配置移出高级分区后，无论高级开关如何都应保持可见
    assert page.locator("#config-section-notify").is_visible()
    assert (
        page.evaluate("() => localStorage.getItem('app-config-show-advanced')") == "1"
    )
    assert page.locator("#config-show-advanced").is_checked()
    assert page.locator("[data-config-advanced-toggle]").count() == 1

    page.locator("#config-show-advanced").uncheck()
    _wait_reveal_idle(page)
    assert _visible_section_ids(page) == BASIC_IDS
    assert not page.locator("#web-base-path").is_visible()
    assert not page.locator("#session-timeout").is_visible()
    assert (
        page.evaluate("() => localStorage.getItem('app-config-show-advanced')") == "0"
    )


def test_config_directory_removed_and_toolbar_layout(authed_page, base_url: str):
    """目录 / 跳转 UI 全部移除；顶行工具栏包含唯一高级开关与横向还原点按钮。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 900})
    _open_config(page, base_url)

    for selector in (
        ".config-sidebar",
        ".config-sidebar-col",
        ".config-page-toc",
        "#config-page-toc-links",
        "#config-mobile-toc",
        "#config-mobile-toc-btn",
        "#config-mobile-bar",
        "#config-mobile-toc-links",
        ".config-toc-actions",
        ".config-toc-reveal",
        ".config-mobile-toc__panel",
    ):
        assert page.locator(selector).count() == 0, selector
    assert page.get_by_text("本页跳转", exact=True).count() == 0
    assert page.get_by_text("配置目录", exact=True).count() == 0
    assert page.locator('button[onclick="saveConfig()"]').count() == 0
    assert page.locator('button[onclick^="loadConfig"]').count() == 0
    assert page.locator("#config-section-actions").count() == 0

    toolbar = page.locator(".config-toolbar")
    expect(toolbar).to_be_visible()
    structure = page.evaluate(
        """() => {
            const toolbar = document.querySelector('.config-toolbar');
            const form = document.getElementById('config-form');
            const pageEl = document.querySelector('.config-page');
            const title = document.querySelector('.app-page-title');
            const header = toolbar.closest('.app-main > .d-flex');
            const tip = toolbar.querySelector(
                '.config-advanced-toggle [data-bs-toggle="tooltip"]'
            );
            const tRect = toolbar.getBoundingClientRect();
            const titleRect = title.getBoundingClientRect();
            const headerRect = header.getBoundingClientRect();
            const headerContentRight =
                headerRect.right - parseFloat(getComputedStyle(header).paddingRight || '0');
            return {
                beforeForm: !!(
                    toolbar.compareDocumentPosition(form) &
                    Node.DOCUMENT_POSITION_FOLLOWING
                ),
                toggleInToolbar: !!toolbar.querySelector('#config-show-advanced'),
                toggleCount: toolbar.querySelectorAll(
                    '[data-config-advanced-toggle]'
                ).length,
                allToggles: document.querySelectorAll(
                    '[data-config-advanced-toggle]'
                ).length,
                actionCount: toolbar.querySelectorAll(
                    '.config-toolbar__actions .btn'
                ).length,
                tooltipTitle: tip ? tip.getAttribute('title') : '',
                tooltipTabindex: tip ? tip.getAttribute('tabindex') : null,
                labelText: toolbar
                    .querySelector('label[for="config-show-advanced"]')
                    .textContent.trim(),
                inCard: !!toolbar.closest('.card'),
                inConfigPage: !!(pageEl && pageEl.contains(toolbar)),
                sameRowAsTitle:
                    Math.abs(
                        (tRect.top + tRect.bottom) / 2 -
                        (titleRect.top + titleRect.bottom) / 2
                    ) < 1,
                titleMarginBottom: getComputedStyle(title).marginBottom,
                titleLeftOfToolbar: titleRect.right <= tRect.left,
                rightAlignedToHeader: Math.abs(headerContentRight - tRect.right) < 2,
            };
        }"""
    )
    assert structure["beforeForm"] is True
    assert structure["toggleInToolbar"] is True
    assert structure["toggleCount"] == 1
    assert structure["allToggles"] == 1
    assert structure["actionCount"] == 2
    assert structure["inCard"] is False
    assert structure["inConfigPage"] is False
    assert structure["sameRowAsTitle"] is True
    assert structure["titleMarginBottom"] == "0px"
    assert structure["titleLeftOfToolbar"] is True
    assert structure["rightAlignedToHeader"] is True
    assert (
        structure["tooltipTitle"]
        and "关闭时只显示常用配置" in structure["tooltipTitle"]
    )
    assert structure["tooltipTabindex"] == "0"
    assert structure["labelText"] == "显示高级设置"
    assert (
        page.locator("#config-show-advanced-mobile, #config-show-advanced-top").count()
        == 0
    )

    export_btn = toolbar.get_by_role("button", name="导出还原点")
    import_btn = toolbar.get_by_role("button", name="导入还原点")
    expect(export_btn).to_be_visible()
    expect(import_btn).to_be_visible()
    actions = page.evaluate(
        """() => {
            const buttons = Array.from(
                document.querySelectorAll('.config-toolbar__actions .btn')
            );
            const rects = buttons.map((b) => b.getBoundingClientRect());
            const inner = document
                .querySelector('.config-toolbar__inner')
                .getBoundingClientRect();
            return {
                count: buttons.length,
                sameRow:
                    rects.length === 2 &&
                    Math.abs(rects[0].top - rects[1].top) < 2,
                ordered:
                    rects.length === 2 && rects[1].left >= rects[0].right,
                inside: rects.every(
                    (r) => r.left >= inner.left && r.right <= inner.right + 1
                ),
            };
        }"""
    )
    assert actions["count"] == 2
    assert actions["sameRow"]
    assert actions["ordered"]
    assert actions["inside"]


def _mock_config_posts(page, *, fail_times: int = 0) -> list[dict]:
    """拦截 POST /api/config：返回成功或按次数 500，GET 等请求放行。"""
    posts: list[dict] = []
    state = {"fail_times": fail_times}

    def handler(route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        payload = route.request.post_data_json or {}
        posts.append(payload)
        if state["fail_times"] > 0:
            state["fail_times"] -= 1
            route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "模拟配置保存失败"}, ensure_ascii=False),
            )
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "success", "message": "配置已保存"}),
        )

    page.route("**/api/config", handler)
    return posts


def test_config_autosave_debounced_and_no_initial_trigger(authed_page, base_url: str):
    """初始加载不触发自动保存；用户输入防抖后自动提交，仅用顶部 toast 反馈。"""
    page = authed_page
    posts = _mock_config_posts(page)
    _open_config(page, base_url)
    page.wait_for_timeout(1200)
    assert posts == [], "初始加载不应触发自动保存"
    assert page.locator("#config-autosave-status").count() == 0

    _enable_advanced(page)
    log_file = page.locator("#log-file")
    log_file.fill("first")
    page.wait_for_timeout(150)
    log_file.fill("second")
    page.wait_for_timeout(200)
    assert page.locator("#config-autosave-status").count() == 0
    autosave_toast = page.locator(
        "#app-toast-stack .app-toast--success", has_text="配置已自动保存"
    )
    # 防抖等待期间不弹成功 toast，保存完成后只弹顶部 toast
    expect(autosave_toast).to_have_count(0)
    expect(autosave_toast).to_contain_text("配置已自动保存", timeout=5000)
    page.wait_for_timeout(200)

    assert len(posts) == 1, "连续输入应合并为一次保存"
    assert posts[0]["dev"]["log_file"] == "second"


def test_config_autosave_failure_keeps_input_and_allows_retry(
    authed_page, base_url: str
):
    """自动保存失败：保留输入、展示常驻失败提示并提供重试，不再出现右下角胶囊。"""
    page = authed_page
    posts = _mock_config_posts(page, fail_times=1)
    _open_config(page, base_url)

    _enable_advanced(page)
    log_file = page.locator("#log-file")
    log_file.fill("./retry.log")
    status = page.locator("#config-save-status")
    status.wait_for(state="visible", timeout=10000)
    expect(status).to_contain_text("配置未保存")
    expect(page.locator("#app-toast-stack")).to_contain_text(
        "配置保存失败", timeout=5000
    )
    assert log_file.input_value() == "./retry.log"
    assert page.locator("#config-autosave-status").count() == 0
    expect(status.get_by_role("button", name="仅重试配置")).to_be_visible()

    status.get_by_role("button", name="仅重试配置").click()
    page.wait_for_timeout(1200)
    expect(page.locator("#config-save-status")).to_have_count(0)
    assert len(posts) == 2
    assert posts[1]["dev"]["log_file"] == "./retry.log"
    assert log_file.input_value() == "./retry.log"
    success_toasts = page.locator(
        "#app-toast-stack .app-toast--success", has_text="配置已自动保存"
    )
    expect(success_toasts).to_contain_text("配置已自动保存", timeout=5000)
    toast_text = " ".join(success_toasts.all_text_contents())
    assert "配置保存成功" not in toast_text
    assert "账号与配置已保存" not in toast_text


def test_config_advanced_reveal_transition_and_rapid_toggle(authed_page, base_url: str):
    """展开/收起使用高度 + 透明度过渡；快速连续切换后状态正确且不残留动画类。"""
    page = authed_page
    _open_config(page, base_url)
    assert not page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-reveal--animating')"
    )

    transition = page.evaluate(
        """() => {
            const wrapper = document.querySelector(
                '.config-reveal--advanced-section, .config-reveal--advanced-item'
            );
            const style = getComputedStyle(wrapper);
            return {
                property: style.transitionProperty,
                duration: style.transitionDuration,
                rows: style.gridTemplateRows,
            };
        }"""
    )
    assert "grid-template-rows" in transition["property"]
    assert "opacity" in transition["property"]
    assert transition["duration"] != "0s"
    assert transition["rows"] in ("0px", "0fr")

    # 连续快速切换：中间态不残留，最终回到基础模式且折叠完成
    page.locator("#config-show-advanced").check()
    page.wait_for_timeout(40)
    assert page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-reveal--animating')"
    )
    page.locator("#config-show-advanced").uncheck()
    _wait_reveal_idle(page)
    assert _visible_section_ids(page) == BASIC_IDS
    assert not page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-reveal--animating')"
    )
    collapsed_height = page.evaluate(
        """() => {
            const wrapper = document.querySelector('.config-reveal--advanced-section');
            return wrapper.getBoundingClientRect().height;
        }"""
    )
    assert collapsed_height == 0

    # 再次展开后恢复正常高度
    page.locator("#config-show-advanced").check()
    _wait_reveal_idle(page)
    expanded_height = page.evaluate(
        """() => document.querySelector('.config-reveal--advanced-section')
            .getBoundingClientRect().height"""
    )
    assert expanded_height > 0
    assert "config-section-llm" in _visible_section_ids(page)


def test_config_advanced_reveal_respects_reduced_motion(authed_page, base_url: str):
    """减少动效偏好下直接切换，不播放过渡也不残留动画类。"""
    page = authed_page
    page.emulate_media(reduced_motion="reduce")
    _open_config(page, base_url)

    page.locator("#config-show-advanced").check()
    page.wait_for_function(
        "() => document.querySelector('.config-page').classList.contains('config-page--advanced')"
    )
    assert not page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-reveal--animating')"
    )
    assert "config-section-llm" in _visible_section_ids(page)
    duration = page.evaluate(
        """() => getComputedStyle(
            document.querySelector('.config-reveal--advanced-section')
        ).transitionDuration"""
    )
    assert duration.split(", ")[0] in ("0s", "0ms")

    page.locator("#config-show-advanced").uncheck()
    page.wait_for_function(
        "() => document.querySelector('.config-page').classList.contains('config-page--basic')"
    )
    assert _visible_section_ids(page) == BASIC_IDS


def test_config_advanced_preference_initial_render_skips_animation(
    authed_page, base_url: str
):
    """刷新后恢复高级模式偏好时不播放首次展开动画。"""
    page = authed_page
    page.add_init_script("window.localStorage.setItem('app-config-show-advanced', '1')")
    _open_config(page, base_url)
    assert "config-section-llm" in _visible_section_ids(page)
    assert not page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-reveal--animating')"
    )
    assert not page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-advanced-no-anim')"
    )


def test_config_section_order_bangumi_before_sync(authed_page, base_url: str):
    """账号配置位于同步配置前，各 section id 保持可用。"""
    page = authed_page
    _open_config(page, base_url)

    order = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('#config-form [id^="config-section-"]')
        ).map((el) => el.id)"""
    )
    assert order[0] == "config-section-bgm"
    assert order[1] == "config-section-sync"
    assert all(section_id in order for section_id in BASIC_IDS)
    tops = page.evaluate(
        """() => ({
            bgm: document.querySelector('#config-section-bgm').getBoundingClientRect().top,
            sync: document.querySelector('#config-section-sync').getBoundingClientRect().top,
        })"""
    )
    assert tops["bgm"] < tops["sync"]


def test_config_network_groups_layout_and_smart_helper_removed(
    authed_page, base_url: str
):
    """网络配置四组顺序、SSL 与 HTTP 同行，且智能配置入口完全移除。"""
    page = authed_page
    page.set_viewport_size({"width": 1920, "height": 1000})
    _open_config(page, base_url)

    assert page.locator('button[onclick="showProxyHelper()"]').count() == 0
    assert page.locator("#proxy-helper").count() == 0
    assert page.locator("button", has_text="智能配置").count() == 0
    network_text = page.locator("#config-section-advanced").inner_text()
    assert "智能配置" not in network_text
    assert "HTTP 代理与连接" not in network_text
    assert "DNS 与 ECH" not in network_text

    titles = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('#config-section-advanced .config-subsection__title')
        ).map((el) => el.textContent.trim())"""
    )
    assert titles == ["HTTP 代理", "反向代理", "MCP", "ECH", "GitHub 镜像"]

    geom = page.evaluate(
        """() => {
            const proxy = document.querySelector('#script-proxy');
            const ssl = document.querySelector('#ssl-verify');
            const proxyCol = proxy.closest('.col-12');
            const sslCol = ssl.closest('.col-12');
            const row = proxyCol.parentElement;
            const pr = proxyCol.getBoundingClientRect();
            const sr = sslCol.getBoundingClientRect();
            return {
                sameRow: Math.abs(pr.top - sr.top) < 4,
                proxyWidth: pr.width,
                sslWidth: sr.width,
                rowWidth: row.getBoundingClientRect().width,
                inputWidth: proxy.getBoundingClientRect().width,
                sslRightOfProxy: sr.left >= pr.right - 1,
            };
        }"""
    )
    assert geom["sameRow"]
    assert geom["sslRightOfProxy"]
    assert geom["proxyWidth"] > geom["sslWidth"]
    assert geom["inputWidth"] < geom["rowWidth"] * 0.8
    assert page.locator('label[for="ssl-verify"]').count() == 1
    assert page.locator('label[for="script-proxy"]').count() == 1

    # 窄屏下自动换行，不挤压在同一行
    page.set_viewport_size({"width": 600, "height": 900})
    page.wait_for_timeout(120)
    narrow = page.evaluate(
        """() => {
            const proxyCol = document.querySelector('#script-proxy').closest('.col-12');
            const sslCol = document.querySelector('#ssl-verify').closest('.col-12');
            const pr = proxyCol.getBoundingClientRect();
            const sr = sslCol.getBoundingClientRect();
            return {
                sameRow: Math.abs(pr.top - sr.top) < 4,
                stacked: sr.top >= pr.bottom - 1,
                proxyWidth: pr.width,
                rowWidth: proxyCol.parentElement.getBoundingClientRect().width,
            };
        }"""
    )
    assert not narrow["sameRow"]
    assert narrow["stacked"]
    assert narrow["proxyWidth"] > narrow["rowWidth"] * 0.9


def test_config_webhook_auth_moved_to_security_section(authed_page, base_url: str):
    """Webhook 认证移入安全配置高级项，保留隐藏可选与显隐联动。"""
    page = authed_page
    _mock_config_posts(page)
    _open_config(page, base_url)

    field = page.locator('input[name="auth.webhook_auth_enabled"]')
    assert field.count() == 1
    relation = field.evaluate(
        """(el) => ({
            inAuth: !!el.closest('#config-section-auth'),
            inSync: !!el.closest('#config-section-sync'),
        })"""
    )
    assert relation == {"inAuth": True, "inSync": False}
    assert page.locator("#webhook-key-section").evaluate(
        "(el) => !!el.closest('#config-section-auth')"
    )
    assert not page.locator("#webhook-auth-enabled").is_visible()
    assert not page.locator("#webhook-key").is_visible()
    assert "webhook_auth_enabled" in page.evaluate(
        "() => window.ConfigForm.serialize()['auth']"
    )

    page.locator("#config-show-advanced").check()
    _wait_reveal_idle(page)
    assert page.locator("#webhook-auth-enabled").is_visible()

    page.locator("#webhook-auth-enabled").check()
    assert page.locator("#webhook-key-section").is_visible()
    page.locator("#webhook-auth-enabled").uncheck()
    assert not page.locator("#webhook-key-section").is_visible()


def test_config_control_heights_and_row_alignment(authed_page, base_url: str):
    """输入框/下拉/自定义下拉/输入组按钮高度一致，开关与同行输入中心线对齐。"""
    page = authed_page
    page.set_viewport_size({"width": 1920, "height": 1000})
    _open_config(page, base_url)
    page.locator("#config-show-advanced").check()
    _wait_reveal_idle(page)
    page.locator("#blocked-keywords-add-btn").click()
    page.wait_for_timeout(80)

    metrics = page.evaluate(
        """() => {
            const rect = (el) => el.getBoundingClientRect();
            const centerY = (el) => {
                const r = rect(el);
                return r.top + r.height / 2;
            };
            const appBtn = (selectId) => {
                const host = document.getElementById(selectId).closest('.app-select-host');
                return host.querySelector('.app-select');
            };
            const switchWrap = (id) =>
                document.getElementById(id).closest('.form-check.form-switch');
            const input = document.querySelector('#ech-doh-url');
            const selectBtn = appBtn('ech-mode');
            const logBtn = appBtn('log-level');
            const groupInput = document.querySelector('#blocked-keywords-input');
            const groupBtn = document.querySelector('#blocked-keywords-input-area button.btn');
            const arrow = selectBtn.querySelector('i');
            return {
                heights: {
                    input: rect(input).height,
                    selectBtn: rect(selectBtn).height,
                    logSelectBtn: rect(logBtn).height,
                    groupInput: rect(groupInput).height,
                    groupBtn: rect(groupBtn).height,
                },
                centers: {
                    echMode: centerY(selectBtn),
                    dohInput: centerY(input),
                    dohSwitch: centerY(document.getElementById('ech-doh-use-proxy')),
                    dohSwitchWrapH: rect(switchWrap('ech-doh-use-proxy')).height,
                    proxyInput: centerY(document.getElementById('script-proxy')),
                    sslSwitch: centerY(document.getElementById('ssl-verify')),
                    sslSwitchWrapH: rect(switchWrap('ssl-verify')).height,
                    authSwitch: centerY(document.getElementById('auth-enabled')),
                    authUser: centerY(document.getElementById('auth-username')),
                    authPass: centerY(document.getElementById('auth-password')),
                    debugSwitch: centerY(document.getElementById('debug-mode')),
                    logSelect: centerY(logBtn),
                    logFile: centerY(document.getElementById('log-file')),
                    retention: centerY(document.getElementById('sync-records-retention-days')),
                    inputH: rect(input).height,
                },
                arrowCentered:
                    Math.abs(centerY(arrow) - centerY(selectBtn)) < 1.5,
            };
        }"""
    )
    h = metrics["heights"]
    for key in ("selectBtn", "logSelectBtn", "groupInput", "groupBtn"):
        assert abs(h[key] - h["input"]) <= 0.6, (key, h)

    c = metrics["centers"]
    peer_pairs = (
        ("echMode", "dohInput"),
        ("dohInput", "dohSwitch"),
        ("proxyInput", "sslSwitch"),
        ("authSwitch", "authUser"),
        ("authUser", "authPass"),
        ("debugSwitch", "logSelect"),
        ("logSelect", "logFile"),
        ("debugSwitch", "logFile"),
    )
    for left, right in peer_pairs:
        assert abs(c[left] - c[right]) <= 1.5, (left, right, c)
    assert abs(c["dohSwitchWrapH"] - c["inputH"]) <= 0.6
    assert abs(c["sslSwitchWrapH"] - c["inputH"]) <= 0.6
    assert metrics["arrowCentered"]

    # 自定义下拉展开面板可正常打开且选项可见
    btn_id = page.locator("#ech-mode").evaluate(
        "el => el.closest('.app-select-host').querySelector('.app-select').id"
    )
    btn = page.locator(f"#{btn_id}")
    btn.click()
    expect(btn).to_have_attribute("aria-expanded", "true")
    host = page.locator(f"#{btn_id}").locator("xpath=..")
    expect(host.locator(".dropdown-menu.show")).to_be_visible()
    assert host.locator(".dropdown-item").count() >= 3
    page.keyboard.press("Escape")
    expect(btn).to_have_attribute("aria-expanded", "false")


def test_config_mobile_toolbar_toggle_and_actions(authed_page, base_url: str):
    """移动端共享顶行工具栏：开关与紧凑还原点按钮同行对齐，无溢出且点击区域足够。"""
    page = authed_page
    page.set_viewport_size({"width": 375, "height": 844})
    _open_config(page, base_url)

    for width in (375, 390, 360, 768):
        page.set_viewport_size({"width": width, "height": 844})
        page.wait_for_timeout(120)
        toolbar = page.locator(".config-toolbar")
        expect(toolbar).to_be_visible()
        toggle = page.locator("#config-show-advanced")
        assert toggle.count() == 1
        assert toggle.is_visible()
        assert page.locator("[data-config-advanced-toggle]").count() == 1
        assert (
            page.locator(
                "#config-show-advanced-mobile, #config-show-advanced-top"
            ).count()
            == 0
        )
        assert (
            page.locator(
                ".config-sidebar, .config-page-toc, #config-mobile-bar, "
                "#config-mobile-toc"
            ).count()
            == 0
        )
        label = page.locator('label[for="config-show-advanced"]')
        assert label.is_visible()
        assert label.inner_text().strip() == "显示高级设置"
        tooltip = toolbar.locator('.config-advanced-toggle [data-bs-toggle="tooltip"]')
        assert tooltip.count() == 1
        assert "关闭时只显示常用配置" in tooltip.get_attribute("title")
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
        )
        actions = page.evaluate(
            """() => {
                const buttons = Array.from(
                    document.querySelectorAll('.config-toolbar__actions .btn')
                );
                const rects = buttons.map((b) => b.getBoundingClientRect());
                const inner = document
                    .querySelector('.config-toolbar__inner')
                    .getBoundingClientRect();
                const title = document
                    .querySelector('.app-page-title')
                    .getBoundingClientRect();
                const toolbar = document
                    .querySelector('.config-toolbar')
                    .getBoundingClientRect();
                const toggleWrap = document
                    .querySelector('.config-advanced-toggle')
                    .getBoundingClientRect();
                const label = document.querySelector(
                    'label[for="config-show-advanced"]'
                );
                const mid = (r) => (r.top + r.bottom) / 2;
                const buttonsMid = rects.length
                    ? rects.reduce((sum, r) => sum + mid(r), 0) / rects.length
                    : 0;
                return {
                    count: buttons.length,
                    sameRow:
                        rects.length === 2 &&
                        Math.abs(rects[0].top - rects[1].top) < 2,
                    ordered:
                        rects.length === 2 && rects[1].left >= rects[0].right,
                    inside: rects.every(
                        (r) => r.left >= inner.left && r.right <= inner.right + 1
                    ),
                    toolbarInsideViewport:
                        inner.left >= -1 && inner.right <= window.innerWidth + 1,
                    stackedGap: toolbar.top - title.bottom,
                    toggleSameRow: Math.abs(mid(toggleWrap) - buttonsMid) < 1,
                    innerHeight: inner.height,
                    buttonsCompact: rects.every(
                        (r) => r.width >= 44 && r.width < inner.width * 0.4
                    ),
                    touchTargets: rects.every((r) => r.height >= 44),
                    rightAlignedToInner:
                        rects.length > 0 &&
                        Math.abs(rects[rects.length - 1].right - inner.right) < 2,
                    labelNotClipped:
                        label.scrollWidth <= label.clientWidth + 1,
                    buttonsTextNotClipped: buttons.every(
                        (b) => b.scrollWidth <= b.clientWidth + 1
                    ),
                };
            }"""
        )
        assert actions["count"] == 2
        assert actions["sameRow"]
        assert actions["ordered"]
        assert actions["inside"]
        assert actions["toolbarInsideViewport"]
        assert 8 <= actions["stackedGap"] <= 16
        assert actions["toggleSameRow"]
        assert actions["innerHeight"] <= 48
        assert actions["buttonsCompact"]
        assert actions["touchTargets"]
        assert actions["rightAlignedToInner"]
        assert actions["labelNotClipped"]
        assert actions["buttonsTextNotClipped"]
        assert not toggle.is_checked()

    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(120)
    page.locator("#config-show-advanced").check()
    assert page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-page--advanced')"
    )
    assert page.locator("#config-section-llm").is_visible()
    _wait_reveal_idle(page)
    assert (
        page.evaluate("() => localStorage.getItem('app-config-show-advanced')") == "1"
    )
    page.locator("#config-show-advanced").uncheck()
    _wait_reveal_idle(page)
    assert page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-page--basic')"
    )
    assert (
        page.evaluate("() => localStorage.getItem('app-config-show-advanced')") == "0"
    )


def test_config_toolbar_backup_and_restore_actions(authed_page, base_url: str):
    """顶行导出还原点会先落盘待保存修改，导入按钮可打开还原点模态框。"""
    page = authed_page
    posts = _mock_config_posts(page)
    export_posts: list[dict] = []

    def export_handler(route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        export_posts.append(route.request.post_data_json or {})
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": {
                        "summary": {
                            "app_version": "1.0.0",
                            "config_sections": 5,
                            "accounts": 1,
                            "blocked_keywords": 0,
                            "mappings": 1,
                            "mapping_rules": 0,
                            "sync_records": 2,
                            "db_size_bytes": 1024,
                            "env_override_names": [],
                        },
                        "browser_preference_keys": ["app-theme"],
                    },
                }
            ),
        )

    page.route("**/api/config/restore-point/summary", export_handler)
    _open_config(page, base_url)

    _enable_advanced(page)
    page.locator("#log-file").fill("./toolbar-restore-point.log")
    page.locator(".config-toolbar").get_by_role("button", name="导出还原点").click()
    expect(page.locator("#restorePointModal")).to_be_visible()
    _wait_modal_shown(page, "#restorePointModal")
    expect(page.locator("#rp-export-state-badge")).to_have_text(
        "可以导出", timeout=10000
    )
    assert len(posts) == 1, "导出还原点前应先落盘自动保存的修改"
    assert posts[0]["dev"]["log_file"] == "./toolbar-restore-point.log"
    page.locator("#restorePointModal .btn-close").click()
    expect(page.locator("#restorePointModal")).to_be_hidden()

    page.locator(".config-toolbar").get_by_role("button", name="导入还原点").click()
    expect(page.locator("#restorePointModal")).to_be_visible()
    _wait_modal_shown(page, "#restorePointModal")
    page.locator("#restorePointModal .btn-close").click()
    expect(page.locator("#restorePointModal")).to_be_hidden()


def test_restore_point_export_modal_flow(authed_page, base_url: str):
    """导出还原点：展示概览与浏览器偏好，确认后下载并进入成功态。"""
    page = authed_page
    summary = {
        "app_version": "1.2.3",
        "config_sections": 5,
        "accounts": 2,
        "blocked_keywords": 3,
        "mappings": 4,
        "mapping_rules": 1,
        "sync_records": 6,
        "db_size_bytes": 2048,
        "env_override_names": ["HTTP_PROXY"],
    }
    captured: dict = {}

    def summary_handler(route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": {
                        "summary": summary,
                        "browser_preference_keys": ["app-theme", "app-color"],
                    },
                }
            ),
        )

    def export_handler(route) -> None:
        captured["body"] = route.request.post_data_json or {}
        route.fulfill(
            status=200,
            headers={
                "Content-Type": "application/zip",
                "X-Restore-Point-Filename": "test-restore-point.zip",
                "X-Restore-Point-Size": "7",
            },
            body="PK-zip!",
        )

    page.route("**/api/config/restore-point/summary", summary_handler)
    page.route("**/api/config/restore-point/export", export_handler)
    _open_config(page, base_url)
    page.evaluate(
        "() => { localStorage.setItem('app-theme', 'dark'); localStorage.setItem('app-color', 'sakura'); }"
    )

    page.locator(".config-toolbar").get_by_role("button", name="导出还原点").click()
    expect(page.locator("#restorePointModal")).to_be_visible()
    _wait_modal_shown(page, "#restorePointModal")
    expect(page.locator("#rp-export-state-badge")).to_have_text(
        "可以导出", timeout=10000
    )
    expect(page.locator("#rp-export-prefs")).to_contain_text("深色模式")
    expect(page.locator("#rp-export-prefs")).to_contain_text("班娘粉")
    expect(page.locator("#rp-env-warning")).to_contain_text("HTTP_PROXY")

    page.locator("#rp-export-confirm").click()
    expect(page.locator("#rp-export-success")).to_be_visible(timeout=10000)
    expect(page.locator("#rp-export-success-file")).to_contain_text(
        "test-restore-point.zip"
    )
    assert captured["body"]["browser_preferences"]["app-theme"] == "dark"
    page.locator("#rp-export-success .btn").click()
    expect(page.locator("#restorePointModal")).to_be_hidden()


def test_restore_point_import_preview_flow(authed_page, base_url: str):
    """导入还原点：上传后展示校验预览，可取消回到上传态。"""
    page = authed_page
    preview = {
        "import_id": "e2e-import-id",
        "source": {
            "app_version": "1.2.3",
            "created_at": "2026-01-01T11:00:00+08:00",
            "schema_version": 1,
        },
        "summary": {
            "config_sections": 5,
            "accounts": 2,
            "blocked_keywords": 3,
            "mappings": 4,
            "mapping_rules": 1,
            "sync_records": 6,
            "db_size_bytes": 2048,
            "mcp_keys": ["mcp/private.pem"],
            "browser_preference_keys": ["app-theme", "app-color"],
        },
        "browser_preferences": {"app-theme": "dark", "app-color": "sakura"},
        "warnings": ["还原点来自版本 1.2.3"],
    }

    def inspect_handler(route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "success", "data": preview}),
        )

    page.route("**/api/config/restore-point/inspect", inspect_handler)
    page.route(
        "**/api/config/restore-point/inspect/e2e-import-id",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "success", "data": {"deleted": True}}),
        ),
    )
    _open_config(page, base_url)

    page.locator(".config-toolbar").get_by_role("button", name="导入还原点").click()
    expect(page.locator("#restorePointModal")).to_be_visible()
    _wait_modal_shown(page, "#restorePointModal")
    page.locator("#rp-file-input").set_input_files(
        {
            "name": "restore.zip",
            "mimeType": "application/zip",
            "buffer": b"PK-zip!",
        }
    )
    expect(page.locator("#rp-preview-view")).to_be_visible(timeout=10000)
    expect(page.locator("#rp-preview-meta")).to_contain_text("来源版本 1.2.3")
    expect(page.locator("#rp-preview-meta")).to_contain_text("北京时间")
    expect(page.locator("#rp-preview-prefs")).to_contain_text("深色模式")
    expect(page.locator("#rp-preview-warnings")).to_contain_text("还原点来自版本")
    expect(page.locator("#rp-import-confirm")).to_be_enabled()

    page.locator("#rp-preview-cancel").click()
    expect(page.locator("#rp-import-view")).to_be_visible()
    page.locator("#restorePointModal .btn-close").click()
    expect(page.locator("#restorePointModal")).to_be_hidden()


def test_config_subsection_title_refined_style(authed_page, base_url: str):
    """分组标题采用主题色短竖条 + 渐隐细线，嵌套子分组更轻，移动端不溢出。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 900})
    _open_config(page, base_url)

    metrics = page.evaluate(
        """() => {
            const title = document.querySelector(
                '#config-section-advanced .config-subsection__title'
            );
            const style = getComputedStyle(title);
            const before = getComputedStyle(title, '::before');
            const after = getComputedStyle(title, '::after');
            return {
                text: title.textContent.trim(),
                display: style.display,
                alignItems: style.alignItems,
                fontWeight: style.fontWeight,
                fontSize: parseFloat(style.fontSize),
                letterSpacing: style.letterSpacing,
                beforeContent: before.content,
                beforeWidth: parseFloat(before.width),
                beforeHeight: parseFloat(before.height),
                beforeImage: before.backgroundImage,
                afterContent: after.content,
                afterHeight: parseFloat(after.height),
                afterImage: after.backgroundImage,
                overflow: title.scrollWidth - title.clientWidth,
            };
        }"""
    )
    assert metrics["text"] == "HTTP 代理"
    assert metrics["display"] == "flex"
    assert metrics["alignItems"] == "center"
    assert metrics["fontWeight"] == "600"
    assert metrics["letterSpacing"] not in ("normal", "0px")
    assert metrics["beforeContent"] not in ("none", "normal")
    assert metrics["beforeWidth"] == 3
    assert metrics["beforeHeight"] > 0
    assert "gradient" in metrics["beforeImage"]
    assert metrics["afterContent"] not in ("none", "normal")
    assert metrics["afterHeight"] == 1
    assert "gradient" in metrics["afterImage"]
    assert metrics["overflow"] <= 1

    # 展开高级设置后，嵌套子分组标题层级更轻且不挤压内容
    page.locator("#config-show-advanced").check()
    _wait_reveal_idle(page)
    nested = page.evaluate(
        """() => {
            const title = document.querySelector(
                '.config-sub-block .config-subsection__title'
            );
            const style = getComputedStyle(title);
            const before = getComputedStyle(title, '::before');
            return {
                display: style.display,
                fontSize: parseFloat(style.fontSize),
                beforeWidth: parseFloat(before.width),
                overflow: title.scrollWidth - title.clientWidth,
            };
        }"""
    )
    assert nested["display"] == "flex"
    assert nested["fontSize"] < metrics["fontSize"]
    assert nested["beforeWidth"] == 2
    assert nested["overflow"] <= 1

    # 移动端无横向溢出
    page.set_viewport_size({"width": 375, "height": 844})
    page.wait_for_timeout(120)
    assert page.evaluate(
        "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    )
    overflow_widths = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('.config-subsection__title')
        ).map((el) => el.scrollWidth - el.clientWidth)"""
    )
    assert max(overflow_widths) <= 1


def test_config_logs_fields_single_row_and_advanced_only(authed_page, base_url: str):
    """日志配置四项桌面端同排 4 列；后两项（日志文件 / 保留天数）仅高级模式显示。"""
    page = authed_page
    page.set_viewport_size({"width": 1920, "height": 1000})
    _open_config(page, base_url)

    for selector in ("#debug-mode", "#log-level"):
        assert page.locator(selector).is_visible(), selector
    for selector in ("#log-file", "#sync-records-retention-days"):
        assert not page.locator(selector).is_visible(), selector

    _enable_advanced(page)
    for selector in (
        "#debug-mode",
        "#log-level",
        "#log-file",
        "#sync-records-retention-days",
    ):
        assert page.locator(selector).is_visible(), selector

    geom = page.evaluate(
        """() => {
            const cols = ['debug-mode', 'log-level', 'log-file', 'sync-records-retention-days']
                .map((id) => document.getElementById(id).closest('[class*="col-"]'));
            const rects = cols.map((el) => el.getBoundingClientRect());
            return {
                count: cols.length,
                sameRow: rects.every((r) => Math.abs(r.top - rects[0].top) < 4),
                ordered: rects.every(
                    (r, i) => i === 0 || r.left >= rects[i - 1].right - 1
                ),
                widths: rects.map((r) => Math.round(r.width)),
            };
        }"""
    )
    assert geom["count"] == 4
    assert geom["sameRow"]
    assert geom["ordered"]
    assert max(geom["widths"]) - min(geom["widths"]) <= 2

    # 中等宽度折成两列，且不产生横向溢出
    page.set_viewport_size({"width": 768, "height": 900})
    page.wait_for_timeout(150)
    narrow = page.evaluate(
        """() => {
            const cols = ['debug-mode', 'log-level', 'log-file', 'sync-records-retention-days']
                .map((id) => document.getElementById(id).closest('[class*="col-"]'));
            const rects = cols.map((el) => el.getBoundingClientRect());
            return {
                twoPerRow:
                    Math.abs(rects[0].top - rects[1].top) < 4 &&
                    Math.abs(rects[2].top - rects[3].top) < 4 &&
                    rects[2].top > rects[0].bottom - 1,
                overflow: document.documentElement.scrollWidth - window.innerWidth,
            };
        }"""
    )
    assert narrow["twoPerRow"]
    assert narrow["overflow"] <= 1


def test_config_manual_ech_config_is_advanced_option(authed_page, base_url: str):
    """手动 ECH 配置仅在打开高级设置后显示，关闭时字段仍保留并可序列化。"""
    page = authed_page
    _open_config(page, base_url)
    field = page.locator("#ech-ech-config")
    assert page.locator("#ech-mode").is_visible()
    assert page.locator("#ech-hosts").is_visible()
    assert not field.is_visible()
    assert field.evaluate("el => !!el.closest('.config-reveal--advanced-item')")
    assert "ech_ech_config" in page.evaluate(
        "() => window.ConfigForm.serialize()['dev']"
    )

    _enable_advanced(page)
    assert field.is_visible()
    page.locator("#config-show-advanced").uncheck()
    _wait_reveal_idle(page)
    assert not field.is_visible()


def test_config_account_cards_collapsed_profile_links_and_toggle(
    authed_page, base_url: str
):
    """账号卡片默认折叠；头像/用户名链接到主页（空用户名不生成链接），可展开收起。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))

    accounts = [
        {
            "section_name": "bangumi-alice",
            "username": "alice",
            "media_server_usernames": ["PlexAlice"],
            "auth_method": "oauth",
            "nickname": "Alice",
            "avatar": "https://lain.bgm.tv/pic/user/l/000/00/00/1.jpg",
            "bangumi_user_id": "1",
            "expires_at": 4102444800,
            "private": False,
            "is_primary": True,
            "enabled": True,
            "has_token": True,
        },
        {
            "section_name": "bangumi-bob",
            "username": "bob",
            "media_server_usernames": [],
            "auth_method": "manual",
            "nickname": "",
            "avatar": "",
            "bangumi_user_id": "",
            "expires_at": None,
            "private": True,
            "is_primary": False,
            "enabled": False,
            "has_token": True,
        },
    ]

    def accounts_handler(route) -> None:
        if route.request.method != "GET":
            route.continue_()
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": accounts,
                    "primary": "bangumi-alice",
                },
                ensure_ascii=False,
            ),
        )

    def bulk_handler(route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "message": "账号已保存",
                    "changed": 0,
                    "data": [],
                },
                ensure_ascii=False,
            ),
        )

    profile_requests: list[str] = []

    def profile_handler(route) -> None:
        query = parse_qs(urlparse(route.request.url).query)
        requested = (query.get("username") or [""])[0]
        profile_requests.append(requested)
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": {"username": requested, "nickname": "", "avatar": ""},
                },
                ensure_ascii=False,
            ),
        )

    page.route("**/api/bangumi/accounts/profile**", profile_handler)
    page.route("**/api/bangumi/accounts", accounts_handler)
    page.route("**/api/bangumi/accounts/bulk", bulk_handler)
    page.route("https://lain.bgm.tv/**", lambda route: route.abort())

    _open_config(page, base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#bangumi-accounts-container > "
        '[id^="bangumi-account-"]\').length === 2',
        timeout=10000,
    )
    cards = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]')

    for index in range(2):
        card = cards.nth(index)
        assert card.evaluate(
            "el => el.classList.contains('bangumi-account-card--collapsed')"
        )
        assert not card.locator(".bangumi-account-username").is_visible()
        assert (
            card.locator(".bangumi-account-body").evaluate(
                "el => el.getBoundingClientRect().height"
            )
            == 0
        )
        assert (
            card.locator(".bangumi-account-collapse-btn").get_attribute("aria-expanded")
            == "false"
        )

    alice = cards.nth(0)
    name_link = alice.locator(".bangumi-account-name-link")
    assert name_link.get_attribute("href") == "https://bgm.tv/user/alice"
    assert name_link.get_attribute("target") == "_blank"
    assert "noopener" in (name_link.get_attribute("rel") or "")
    assert name_link.inner_text().strip() == "Alice"
    assert name_link.locator("i, svg").count() == 0
    assert "@alice" in (name_link.get_attribute("title") or "")
    assert "@alice" in (name_link.get_attribute("aria-label") or "")
    avatar_link = alice.locator("a.bangumi-account-avatar")
    assert avatar_link.get_attribute("href") == "https://bgm.tv/user/alice"
    assert avatar_link.get_attribute("target") == "_blank"
    assert "noopener" in (avatar_link.get_attribute("rel") or "")
    assert "@alice" in (avatar_link.get_attribute("aria-label") or "")
    assert alice.locator(".bangumi-account-avatar__initial").inner_text() == "A"
    assert alice.locator(".bangumi-account-avatar__initial").is_visible()
    assert "媒体库用户名：PlexAlice" in alice.inner_text()
    assert "媒体：" not in alice.inner_text()
    assert alice.locator(".js-primary-badge").inner_text().strip() == "首选中"
    assert "OAuth 授权" in alice.inner_text()
    assert alice.get_by_role("button", name="设为首选").count() == 0
    assert alice.get_by_role("button", name="停用").is_visible()
    assert alice.get_by_role("button", name="断开 OAuth").is_visible()

    bob = cards.nth(1)
    assert (
        bob.locator(".bangumi-account-name-link").get_attribute("href")
        == "https://bgm.tv/user/bob"
    )
    assert bob.locator(".bangumi-account-name-link").inner_text().strip() == "bob"
    assert (
        bob.locator("a.bangumi-account-avatar").get_attribute("href")
        == "https://bgm.tv/user/bob"
    )
    assert bob.locator(".bangumi-account-avatar__initial").inner_text() == "B"
    assert bob.locator(".js-enabled-badge").inner_text().strip() == "已停用"
    assert "手动令牌" in bob.inner_text()
    assert bob.get_by_role("button", name="设为首选").is_visible()
    assert bob.get_by_role("button", name="启用").is_visible()
    page.wait_for_timeout(180)
    assert profile_requests == ["bob"]

    # 展开 / 收起账号卡片
    toggle = alice.locator(".bangumi-account-collapse-btn")
    toggle.click()
    expect(alice.locator(".bangumi-account-username")).to_be_visible()
    assert toggle.get_attribute("aria-expanded") == "true"
    assert alice.locator(".bangumi-account-username").input_value() == "alice"
    assert alice.locator(".bangumi-account-media-username").input_value() == "PlexAlice"
    assert not alice.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )
    toggle.click()
    assert toggle.get_attribute("aria-expanded") == "false"
    page.wait_for_timeout(360)
    assert alice.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )
    assert (
        alice.locator(".bangumi-account-body").evaluate(
            "el => el.getBoundingClientRect().height"
        )
        == 0
    )
    assert not alice.locator(".bangumi-account-username").is_visible()

    # 手动新增卡片保持展开便于填写；用户名实时更新头像/链接，空用户名不生成链接
    page.evaluate("() => window.ConfigPageUI.pauseAutoSave()")
    page.get_by_role("button", name="手动添加").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#bangumi-accounts-container > "
        '[id^="bangumi-account-"]\').length === 3',
        timeout=5000,
    )
    new_card = cards.nth(2)
    assert not new_card.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )
    assert new_card.locator(".bangumi-account-username").is_visible()
    assert new_card.locator("a.bangumi-account-name-link").count() == 0
    assert new_card.locator("a.bangumi-account-avatar").count() == 0
    assert "未填写用户名" in new_card.locator(".bangumi-account-name").inner_text()

    username_input = new_card.locator(".bangumi-account-username")
    username_input.fill("carol")
    assert (
        new_card.locator(".bangumi-account-name-link").get_attribute("href")
        == "https://bgm.tv/user/carol"
    )
    assert (
        new_card.locator("a.bangumi-account-avatar").get_attribute("href")
        == "https://bgm.tv/user/carol"
    )
    assert new_card.locator(".bangumi-account-avatar__initial").inner_text() == "C"

    username_input.fill("")
    assert new_card.locator("a.bangumi-account-name-link").count() == 0
    assert new_card.locator("a.bangumi-account-avatar").count() == 0
    assert page_errors == []


def test_config_account_card_stays_expanded_across_autosave_edits(
    authed_page, base_url: str
):
    """展开账号卡片后连续修改独立同步偏好，自动保存刷新列表后卡片须保持展开。"""
    page = authed_page
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    accounts_state = [
        {
            "section_name": "bangumi-alice",
            "username": "alice",
            "media_server_usernames": ["PlexAlice"],
            "auth_method": "oauth",
            "nickname": "Alice",
            "avatar": "",
            "bangumi_user_id": "1",
            "expires_at": 4102444800,
            "private": False,
            "sync_preferences": {},
            "is_primary": True,
            "enabled": True,
            "has_token": True,
        }
    ]
    get_count = 0
    bulk_count = 0

    def accounts_handler(route) -> None:
        nonlocal get_count
        if route.request.method != "GET":
            route.continue_()
            return
        get_count += 1
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": accounts_state,
                    "primary": "bangumi-alice",
                },
                ensure_ascii=False,
            ),
        )

    def bulk_handler(route) -> None:
        nonlocal bulk_count
        bulk_count += 1
        payload = route.request.post_data_json or {}
        incoming = payload.get("accounts") or []
        for item in incoming:
            sec = item.get("section_name")
            for acc in accounts_state:
                if acc["section_name"] == sec:
                    acc["private"] = bool(item.get("private"))
                    if "sync_preferences" in item:
                        acc["sync_preferences"] = dict(
                            item.get("sync_preferences") or {}
                        )
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "message": "账号已保存",
                    "changed": 1,
                    "data": accounts_state,
                },
                ensure_ascii=False,
            ),
        )

    def config_post_handler(route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {"status": "success", "message": "配置已保存"}, ensure_ascii=False
            ),
        )

    page.route(
        "**/api/bangumi/accounts/profile**",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": {"username": "alice", "nickname": "Alice", "avatar": ""},
                },
                ensure_ascii=False,
            ),
        ),
    )
    page.route("**/api/bangumi/accounts", accounts_handler)
    page.route("**/api/bangumi/accounts/bulk", bulk_handler)
    page.route("**/api/config", config_post_handler)
    page.route("https://lain.bgm.tv/**", lambda route: route.abort())

    _open_config(page, base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#bangumi-accounts-container > "
        '[id^="bangumi-account-"]\').length === 1',
        timeout=10000,
    )
    card = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]').nth(0)
    assert card.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )

    # 展开卡片
    card.locator(".bangumi-account-collapse-btn").click()
    expect(card.locator(".bangumi-account-custom-prefs")).to_be_visible()

    # 第一次变更：开启「为本账号独立配置同步偏好」并切换地区按钮，触发自动保存与列表重载
    prev_bulk = bulk_count
    prev_get = get_count
    card.locator(".bangumi-account-custom-prefs").check()
    card.locator('.region-picker__btn[data-region="jp"]').click()
    deadline_ms = 8000
    waited = 0
    while (bulk_count <= prev_bulk or get_count <= prev_get) and waited < deadline_ms:
        page.wait_for_timeout(150)
        waited += 150
    assert bulk_count > prev_bulk
    assert get_count > prev_get
    page.wait_for_timeout(200)

    # 重建后的卡片必须仍保持展开，且刚刚修改的选项生效
    card = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]').nth(0)
    assert not card.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )
    assert (
        card.locator(".bangumi-account-collapse-btn").get_attribute("aria-expanded")
        == "true"
    )
    expect(card.locator(".account-prefs-panel")).to_be_visible()
    assert (
        card.locator('.region-picker__btn[data-region="jp"]').get_attribute(
            "aria-pressed"
        )
        == "true"
    )

    # 第二次连续变更：切换「启用三次元支持」，再次等待自动保存重载后仍保持展开
    prev_bulk = bulk_count
    prev_get = get_count
    card.locator(".bangumi-account-pref-real-action").check()
    waited = 0
    while (bulk_count <= prev_bulk or get_count <= prev_get) and waited < deadline_ms:
        page.wait_for_timeout(150)
        waited += 150
    assert bulk_count > prev_bulk
    assert get_count > prev_get
    page.wait_for_timeout(200)

    card = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]').nth(0)
    assert not card.evaluate(
        "el => el.classList.contains('bangumi-account-card--collapsed')"
    )
    assert card.locator(".bangumi-account-pref-real-action").is_checked()
    assert (
        card.locator('.region-picker__btn[data-region="jp"]').get_attribute(
            "aria-pressed"
        )
        == "true"
    )
    assert page_errors == []


def test_config_network_proxy_order_mcp_panel_and_focus_tooltip(
    authed_page, base_url: str
):
    """反代字段顺序：Web 路径前缀位于图片反代右侧；MCP URL 独立分组且说明收进 tooltip。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    _open_config(page, base_url)

    for selector in ("#bgm-api-proxy", "#bgm-next-proxy", "#bgm-image-proxy"):
        assert page.locator(selector).is_visible(), selector
    for selector in ("#web-base-path", "#mcp-base-url"):
        assert not page.locator(selector).is_visible(), selector

    _enable_advanced(page)
    geometry = page.evaluate(
        """() => {
            const ids = ['bgm-api-proxy', 'bgm-next-proxy', 'bgm-image-proxy', 'web-base-path'];
            const cols = ids.map((id) => document.getElementById(id).closest('[class*="col-"]'));
            const row = cols[0].parentElement;
            const rects = cols.map((el) => el.getBoundingClientRect());
            const mcp = document.querySelector('.config-network-mcp');
            const mcpRect = mcp.getBoundingClientRect();
            const rowRect = row.getBoundingClientRect();
            const mcpReveal = mcp.closest('.config-reveal--advanced-item');
            return {
                order: Array.from(row.children).map((el) => el.querySelector('input')?.id || ''),
                sameRowAsImage: Math.abs(rects[2].top - rects[3].top) < 4,
                webRightOfImage: rects[3].left >= rects[2].right - 1,
                mcpStandalone: !!mcpReveal && !row.contains(mcp),
                mcpFullWidth: mcpRect.width > rowRect.width * 0.9,
                mcpBelowRow: mcpRect.top >= Math.max(...rects.map((r) => r.bottom)) - 1,
                mcpHasNoVisibleLongCopy:
                    !mcp.innerText.includes('MCP 客户端将通过该地址访问'),
                mcpHasOriginHint: mcp.innerText.includes('检测到当前访问地址'),
                mcpHasFillButton: mcp.innerText.includes('一键填入'),
                mcpTooltipTitle: mcp
                    .querySelector('.config-tooltip-trigger')
                    ?.getAttribute('title') || '',
            };
        }"""
    )
    assert geometry["order"] == [
        "bgm-api-proxy",
        "bgm-next-proxy",
        "bgm-image-proxy",
        "web-base-path",
    ]
    assert geometry["sameRowAsImage"]
    assert geometry["webRightOfImage"]
    assert geometry["mcpStandalone"]
    assert geometry["mcpFullWidth"]
    assert geometry["mcpBelowRow"]
    assert geometry["mcpHasNoVisibleLongCopy"]
    assert geometry["mcpHasOriginHint"]
    assert geometry["mcpHasFillButton"]
    for needle in (
        "MCP 客户端将通过该地址访问",
        "反代 / 局域网 / 域名部署请填此处",
        "OAuth issuer",
        "MCP_BASE_URL",
        "重启服务才生效",
    ):
        assert needle in geometry["mcpTooltipTitle"], needle

    trigger = page.locator(".config-network-mcp .config-tooltip-trigger")
    assert trigger.get_attribute("tabindex") == "0"
    tooltip = page.locator(".config-help-tooltip .tooltip-inner")

    # 鼠标悬停与键盘聚焦都可触发
    trigger.hover()
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text("MCP 客户端将通过该地址访问")
    expect(tooltip).to_contain_text("反代 / 局域网 / 域名部署请填此处")
    page.mouse.move(0, 0)
    expect(tooltip).to_be_hidden(timeout=3000)
    trigger.focus()
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text("MCP_BASE_URL")
    trigger.evaluate("el => el.blur()")


def test_config_notify_basic_tooltip_and_unified_card_buttons(
    authed_page, base_url: str
):
    """通知配置在基础模式直接可见；提示收进标题 tooltip；卡片头小按钮样式统一。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    _open_config(page, base_url)

    assert page.evaluate(
        "() => document.querySelector('.config-page').classList.contains('config-page--basic')"
    )
    notify = page.locator("#config-section-notify")
    expect(notify).to_be_visible()
    assert not notify.evaluate("el => !!el.closest('.config-reveal')")
    assert notify.locator(".alert-info").count() == 0
    assert notify.locator(".card-header-title").inner_text().strip() == "通知配置"

    trigger = notify.locator(".card-header .config-tooltip-trigger")
    assert trigger.get_attribute("tabindex") == "0"
    assert "规则按顺序匹配" in (trigger.get_attribute("title") or "")
    assert "60秒冷却时间" in (trigger.get_attribute("aria-label") or "")
    trigger.hover()
    tooltip = page.locator(".config-help-tooltip .tooltip-inner")
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text("规则按顺序匹配")
    expect(tooltip).to_contain_text("60秒冷却时间")
    page.mouse.move(0, 0)
    trigger.evaluate("el => el.blur()")

    channel_btn = notify.get_by_role("button", name="渠道配置")
    new_btn = notify.get_by_role("button", name="新建配置")
    expect(channel_btn).to_be_visible()
    expect(new_btn).to_be_visible()
    assert channel_btn.get_attribute("onclick") == "showChannelConfigModal()"
    assert new_btn.get_attribute("onclick") == "showNotificationRuleModal()"

    metrics = page.evaluate(
        """() => {
            const parseColor = (value) => {
                if (value.startsWith('color(srgb')) {
                    const m = value.match(
                        /color\\(srgb\\s+([\\d.]+)\\s+([\\d.]+)\\s+([\\d.]+)(?:\\s*\\/\\s*([\\d.]+))?\\)/
                    );
                    return m
                        ? [Number(m[1]) * 255, Number(m[2]) * 255, Number(m[3]) * 255]
                        : [0, 0, 0];
                }
                const m = value.match(/rgba?\\(([^)]+)\\)/);
                if (!m) return [0, 0, 0];
                const parts = m[1].split(/[,\\s/]+/).filter(Boolean).map(Number);
                return [parts[0], parts[1], parts[2]];
            };
            const luminance = (rgb) =>
                [0.2126, 0.7152, 0.0722].reduce((sum, weight, i) => {
                    const c = rgb[i] / 255;
                    const lin = c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
                    return sum + weight * lin;
                }, 0);
            const contrast = (a, b) => {
                const la = luminance(parseColor(a));
                const lb = luminance(parseColor(b));
                return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
            };
            const buttons = Array.from(
                document.querySelectorAll('.config-card > .card-header .btn-sm')
            );
            return buttons.map((b) => {
                const s = getComputedStyle(b);
                const r = b.getBoundingClientRect();
                return {
                    text: b.textContent.trim().replace(/\\s+/g, ' '),
                    display: s.display,
                    radius: s.borderRadius,
                    fontWeight: s.fontWeight,
                    fontSize: s.fontSize,
                    height: Math.round(r.height),
                    backgroundColor: s.backgroundColor,
                    backgroundImage: s.backgroundImage,
                    borderColor: s.borderColor,
                    color: s.color,
                    contrast: contrast(s.color, s.backgroundColor),
                    transition: s.transitionProperty,
                };
            });
        }"""
    )
    assert len(metrics) >= 6, metrics
    assert all(m["display"] in ("inline-flex", "flex") for m in metrics), metrics
    assert all(m["fontWeight"] == "600" for m in metrics), metrics
    assert all(m["radius"] == "999px" for m in metrics), metrics
    heights = [m["height"] for m in metrics]
    assert max(heights) - min(heights) <= 1, metrics
    assert all("transform" in m["transition"] for m in metrics), metrics
    primary_texts = {"OAuth 授权", "新建配置", "新建任务", "添加关键词"}
    primary = [m for m in metrics if m["text"] in primary_texts]
    assert len(primary) == 4, metrics
    assert len({m["backgroundColor"] for m in primary}) == 1, primary
    assert len({m["borderColor"] for m in primary}) == 1, primary
    assert len({m["color"] for m in primary}) == 1, primary
    assert all(m["contrast"] >= 4.5 for m in primary), primary
    # 浅染底：亮色主题下背景亮度显著高于主题实色按钮，不再出现偏深豆沙底
    assert all(m["backgroundImage"] == "none" for m in primary), primary
    assert all(m["contrast"] >= 4.5 for m in metrics), metrics


def test_config_second_round_tooltips_titles_and_archive_warning(
    authed_page, base_url: str
):
    """OAuth / fongmi / Archive 说明改问号悬停；Archive 警告保留；Replay 标题更新。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    _open_config(page, base_url)
    _enable_advanced(page)

    oauth = page.locator("#config-section-bangumi-oauth")
    expect(oauth).to_be_visible()
    assert oauth.locator("p.text-muted.small").count() == 0
    oauth_tip = oauth.locator(".card-header .config-tooltip-trigger")
    oauth_title = oauth_tip.get_attribute("title") or ""
    assert "应用凭证已内置" in oauth_title
    assert "bgm.tv/dev/app" in oauth_title
    assert "BANGUMI_OAUTH_CLIENT_ID" in oauth_title
    assert oauth_tip.get_attribute("tabindex") == "0"
    oauth_tip.focus()
    tooltip = page.locator(".config-help-tooltip .tooltip-inner")
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text("BANGUMI_OAUTH_CLIENT_ID")
    oauth_tip.evaluate("el => el.blur()")

    fongmi = page.locator("#config-section-fongmi")
    expect(fongmi).to_be_visible()
    assert fongmi.locator(".alert-info").count() == 0
    fongmi_title = (
        fongmi.locator(".card-header .config-tooltip-trigger").get_attribute("title")
        or ""
    )
    assert "http://设备IP:9978/media" in fongmi_title
    assert "network_mode: host" in fongmi_title

    archive = page.locator("#config-section-bangumi-archive")
    expect(archive).to_be_visible()
    assert archive.locator(".alert-info").count() == 0
    warning = archive.locator(".alert-warning")
    expect(warning).to_have_count(1)
    expect(warning).to_contain_text("此功能占用的磁盘较大")
    archive_title = (
        archive.locator(".card-header .config-tooltip-trigger").get_attribute("title")
        or ""
    )
    assert "大幅减少对bangumi的api请求" in archive_title
    assert "3-8 分钟" in archive_title

    replay = page.locator("#config-section-bangumi-replay")
    expect(replay).to_be_visible()
    assert replay.locator(".card-header-title").inner_text().strip() == "自动补发"
    assert "待同步队列补发" not in page.locator("body").inner_text()

    # 窄屏无横向溢出
    for width in (1024, 768, 390):
        page.set_viewport_size({"width": width, "height": 950})
        page.wait_for_timeout(120)
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
        ), width


_BUTTON_STYLE_JS = """el => {
    const canvas = document.createElement('canvas');
    canvas.width = 1;
    canvas.height = 1;
    const ctx = canvas.getContext('2d');
    const parseColor = (value) => {
        ctx.clearRect(0, 0, 1, 1);
        ctx.fillStyle = '#000';
        ctx.fillStyle = value;
        ctx.fillRect(0, 0, 1, 1);
        return Array.from(ctx.getImageData(0, 0, 1, 1).data).slice(0, 3);
    };
    const luminance = (rgb) =>
        [0.2126, 0.7152, 0.0722].reduce((sum, weight, i) => {
            const c = rgb[i] / 255;
            const lin = c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
            return sum + weight * lin;
        }, 0);
    const contrast = (a, b) => {
        const la = luminance(parseColor(a));
        const lb = luminance(parseColor(b));
        return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
    };
    const s = getComputedStyle(el);
    return {
        backgroundColor: s.backgroundColor,
        backgroundImage: s.backgroundImage,
        borderColor: s.borderColor,
        color: s.color,
        borderRadius: s.borderRadius,
        contrast: contrast(s.color, s.backgroundColor),
        bgLuminance: luminance(parseColor(s.backgroundColor)),
    };
}"""


def test_config_account_profile_lookup_real_nickname_avatar_and_debounce(
    authed_page, base_url: str
):
    """手工账号异步补齐真实昵称/头像、失败回退、媒体库文案、输入防抖与竞态保护。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))

    accounts = [
        {
            "section_name": "bangumi-sanae",
            "username": "sanae_test",
            "media_server_usernames": ["PlexSanae"],
            "auth_method": "manual",
            "nickname": "",
            "avatar": "",
            "bangumi_user_id": "",
            "expires_at": None,
            "private": False,
            "is_primary": True,
            "enabled": True,
            "has_token": True,
        },
        {
            "section_name": "bangumi-broken",
            "username": "broken_avatar",
            "media_server_usernames": [],
            "auth_method": "manual",
            "nickname": "",
            "avatar": "",
            "bangumi_user_id": "",
            "expires_at": None,
            "private": False,
            "is_primary": False,
            "enabled": True,
            "has_token": True,
        },
    ]
    profile_map = {
        "sanae_test": (
            "真实昵称",
            "https://lain.bgm.tv/pic/user/l/000/00/00/9.png",
        ),
        "broken_avatar": ("坏头像昵称", "https://lain.bgm.tv/broken.png"),
        "debounce_user": (
            "防抖昵称",
            "https://lain.bgm.tv/pic/user/l/000/00/00/10.png",
        ),
        "fast_user": ("新昵称", "https://lain.bgm.tv/pic/user/l/000/00/00/11.png"),
    }
    profile_requests: list[str] = []
    pending_slow: list = []

    def profile_handler(route) -> None:
        query = parse_qs(urlparse(route.request.url).query)
        requested = (query.get("username") or [""])[0]
        profile_requests.append(requested)
        if requested == "slow_user":
            pending_slow.append(route)
            return
        nickname, avatar = profile_map.get(requested, ("", ""))
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": {
                        "username": requested,
                        "nickname": nickname,
                        "avatar": avatar,
                    },
                },
                ensure_ascii=False,
            ),
        )

    def image_handler(route) -> None:
        if route.request.url.endswith("/broken.png"):
            route.abort()
            return
        route.fulfill(
            status=200,
            content_type="image/svg+xml",
            body='<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"></svg>',
        )

    def accounts_handler(route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "status": "success",
                    "data": accounts,
                    "primary": "bangumi-sanae",
                },
                ensure_ascii=False,
            ),
        )

    page.route("**/api/bangumi/accounts/profile**", profile_handler)
    page.route("**/api/bangumi/accounts", accounts_handler)
    page.route("https://lain.bgm.tv/**", image_handler)

    _open_config(page, base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#bangumi-accounts-container > "
        '[id^="bangumi-account-"]\').length === 2',
        timeout=10000,
    )
    cards = page.locator('#bangumi-accounts-container > [id^="bangumi-account-"]')
    sanae = cards.nth(0)
    broken = cards.nth(1)

    sanae_name = sanae.locator(".bangumi-account-name-link")
    expect(sanae_name).to_have_text("真实昵称", timeout=5000)
    assert sanae_name.locator("i, svg").count() == 0
    assert sanae_name.get_attribute("href") == "https://bgm.tv/user/sanae_test"
    assert "@sanae_test" in (sanae_name.get_attribute("title") or "")
    assert "真实昵称" in (sanae_name.get_attribute("aria-label") or "")
    assert "@sanae_test" in (sanae_name.get_attribute("aria-label") or "")
    avatar_link = sanae.locator("a.bangumi-account-avatar")
    assert avatar_link.get_attribute("href") == "https://bgm.tv/user/sanae_test"
    assert "@sanae_test" in (avatar_link.get_attribute("title") or "")
    assert "真实昵称" in (avatar_link.get_attribute("aria-label") or "")
    rendered_avatar = avatar_link.get_attribute("data-rendered-avatar") or ""
    assert "sanae_test" in rendered_avatar
    assert "https://lain.bgm.tv/pic/user/l/000/00/00/9.png" in rendered_avatar
    img = sanae.locator(".bangumi-account-avatar__img")
    expect(img).to_have_count(1)
    expect(img).to_have_attribute(
        "src", "https://lain.bgm.tv/pic/user/l/000/00/00/9.png"
    )
    assert "真实昵称" in (img.get_attribute("alt") or "")
    assert img.get_attribute("referrerpolicy") == "no-referrer"
    assert img.get_attribute("loading") == "lazy"
    page.wait_for_function(
        "() => { const img = document.querySelector('#bangumi-account-0 "
        ".bangumi-account-avatar__img'); return !!img && img.complete && img.naturalWidth > 0; }",
        timeout=3000,
    )
    sanae_initial = sanae.locator(".bangumi-account-avatar__initial")
    assert sanae_initial.text_content() == "真"
    expect(sanae_initial).to_be_hidden()
    subline = sanae.locator(".bangumi-account-subline").inner_text()
    assert "媒体库用户名：PlexSanae" in subline
    assert "媒体：" not in subline

    # 头像加载失败：移除 img 并保留昵称首字母占位
    expect(broken.locator(".bangumi-account-name-link")).to_have_text(
        "坏头像昵称", timeout=5000
    )
    page.wait_for_function(
        "() => !document.querySelector('#bangumi-account-1 .bangumi-account-avatar__img')",
        timeout=3000,
    )
    broken_initial = broken.locator(".bangumi-account-avatar__initial")
    expect(broken_initial).to_be_visible()
    assert broken_initial.inner_text() == "坏"
    assert broken.locator(".bangumi-account-alias").inner_text().strip() == ""
    page.wait_for_timeout(150)
    assert sorted(profile_requests) == ["broken_avatar", "sanae_test"]

    # 新增卡片输入用户名：先显示用户名的首字母占位，防抖后只请求一次并替换真实资料
    page.evaluate("() => window.ConfigPageUI.pauseAutoSave()")
    page.get_by_role("button", name="手动添加").click()
    new_card = cards.nth(2)
    username_input = new_card.locator(".bangumi-account-username")
    expect(username_input).to_be_visible()
    username_input.press_sequentially("debounce_user", delay=40)
    new_name = new_card.locator(".bangumi-account-name-link")
    expect(new_name).to_have_text("debounce_user")
    assert new_name.get_attribute("href") == "https://bgm.tv/user/debounce_user"
    new_initial = new_card.locator(".bangumi-account-avatar__initial")
    assert new_initial.inner_text() == "D"
    expect(new_initial).to_be_visible()
    expect(new_card.locator(".bangumi-account-avatar__img")).to_have_count(0)
    assert "debounce_user" not in profile_requests
    page.wait_for_timeout(220)
    assert "debounce_user" not in profile_requests
    expect(new_name).to_have_text("防抖昵称", timeout=3000)
    expect(new_card.locator(".bangumi-account-avatar__img")).to_have_attribute(
        "src", "https://lain.bgm.tv/pic/user/l/000/00/00/10.png"
    )
    page.wait_for_function(
        "() => { const img = document.querySelector('#bangumi-account-2 "
        ".bangumi-account-avatar__img'); return !!img && img.complete && img.naturalWidth > 0; }",
        timeout=3000,
    )
    expect(new_card.locator(".bangumi-account-avatar__initial")).to_be_hidden()
    assert profile_requests.count("debounce_user") == 1

    # 旧用户名的慢响应不能覆盖新用户名资料
    username_input.fill("slow_user")
    for _ in range(30):
        if pending_slow:
            break
        page.wait_for_timeout(100)
    assert pending_slow, "slow_user profile request should be pending"
    username_input.fill("fast_user")
    expect(new_card.locator(".bangumi-account-name-link")).to_have_text(
        "新昵称", timeout=3000
    )
    pending_slow[0].fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps(
            {
                "status": "success",
                "data": {"username": "slow_user", "nickname": "旧昵称", "avatar": ""},
            },
            ensure_ascii=False,
        ),
    )
    page.wait_for_timeout(200)
    assert (
        new_card.locator(".bangumi-account-name-link").inner_text().strip() == "新昵称"
    )
    assert "旧昵称" not in new_card.inner_text()
    assert page_errors == []


def test_primary_buttons_solid_global_consistency_and_dark_contrast(
    authed_page, base_url: str
):
    """主按钮全局同一套实色样式：配置页/其他页面一致、亮暗主题 AA、悬停可辨。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 900})
    _open_config(page, base_url)

    config_btn = page.locator("#bangumi-oauth-connect")
    expect(config_btn).to_be_visible()
    light = config_btn.evaluate(_BUTTON_STYLE_JS)
    assert light["contrast"] >= 4.5, light
    assert light["backgroundImage"] == "none", light
    # 实色主色填充（不再是近白浅染），亮色下亮度明显低于原浅染底
    assert light["bgLuminance"] < 0.6, light

    config_btn.hover()
    page.wait_for_timeout(250)
    light_hover = config_btn.evaluate(_BUTTON_STYLE_JS)
    assert light_hover["contrast"] >= 4.5, light_hover
    assert light_hover["backgroundColor"] != light["backgroundColor"]
    page.mouse.move(0, 0)

    page.goto(f"{base_url}/logs")
    page.wait_for_load_state("load")
    logs_btn = page.locator('button[onclick="refreshLogs()"]')
    expect(logs_btn).to_be_visible()
    other = logs_btn.evaluate(_BUTTON_STYLE_JS)
    for key in (
        "backgroundColor",
        "backgroundImage",
        "borderColor",
        "color",
    ):
        assert other[key] == light[key], (key, other[key], light[key])
    assert other["contrast"] >= 4.5, other

    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'dark')")
    page.wait_for_timeout(120)
    dark = logs_btn.evaluate(_BUTTON_STYLE_JS)
    assert dark["contrast"] >= 4.5, dark
    # 暗色主色同样为实色填充，亮度低于浅色主色（不再是近白浅染）
    assert dark["bgLuminance"] < 0.4, dark
    logs_btn.hover()
    page.wait_for_timeout(250)
    dark_hover = logs_btn.evaluate(_BUTTON_STYLE_JS)
    assert dark_hover["contrast"] >= 4.5, dark_hover
    assert dark_hover["backgroundColor"] != dark["backgroundColor"]


def test_config_auth_safety_reminder_inline_tooltip(authed_page, base_url: str):
    """安全提醒在「安全配置」标题旁直接简要展示，悬停/聚焦可读完整提醒且移动端不溢出。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    _open_config(page, base_url)

    section = page.locator("#config-section-auth")
    full = "安全提醒：在外网环境下强烈建议启用认证功能。修改密码后需要重新登录。"
    short = "外网环境建议启用认证，修改密码后需重新登录"
    assert section.locator(".alert.alert-warning.mt-3").count() == 0
    assert short in section.inner_text()
    tip = section.locator(".config-auth-safety-tip")
    expect(tip).to_be_visible()
    assert tip.inner_text().strip() == short
    assert tip.get_attribute("title") == full
    assert tip.get_attribute("aria-label") == full
    assert tip.get_attribute("tabindex") == "0"

    geom = page.evaluate(
        """() => {
            const title = document.querySelector('#config-section-auth .card-header-title');
            const tip = document.querySelector('#config-section-auth .config-auth-safety-tip');
            const header = document.querySelector('#config-section-auth .card-header');
            const tr = title.getBoundingClientRect();
            const pr = tip.getBoundingClientRect();
            const hr = header.getBoundingClientRect();
            const style = getComputedStyle(tip);
            return {
                rightOfTitle: pr.left >= tr.right - 1,
                sameRow:
                    Math.abs(pr.top + pr.height / 2 - (tr.top + tr.height / 2)) < 6,
                height: pr.height,
                insideHeader: pr.right <= hr.right + 1 && pr.left >= hr.left - 1,
                radius: style.borderRadius,
                fontSize: parseFloat(style.fontSize),
                whiteSpace: style.whiteSpace,
                alertBlock: !!document.querySelector(
                    '#config-section-auth .alert.alert-warning.mt-3'
                ),
            };
        }"""
    )
    assert geom["rightOfTitle"]
    assert geom["sameRow"]
    assert geom["height"] < 32
    assert geom["insideHeader"]
    assert geom["radius"] == "999px"
    assert geom["fontSize"] <= 13
    assert geom["whiteSpace"] == "normal"
    assert geom["alertBlock"] is False

    tooltip = page.locator(".config-help-tooltip .tooltip-inner")
    tip.hover()
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text(full)
    page.mouse.move(0, 0)
    expect(tooltip).to_be_hidden(timeout=3000)
    tip.focus()
    expect(tooltip).to_be_visible(timeout=3000)
    expect(tooltip).to_contain_text("修改密码后需要重新登录")
    tip.evaluate("el => el.blur()")

    for width in (768, 390):
        page.set_viewport_size({"width": width, "height": 950})
        page.wait_for_timeout(120)
        expect(tip).to_be_visible()
        mobile = page.evaluate(
            """() => {
                const tip = document.querySelector('#config-section-auth .config-auth-safety-tip');
                const header = document.querySelector('#config-section-auth .card-header');
                const pr = tip.getBoundingClientRect();
                const hr = header.getBoundingClientRect();
                return {
                    insideHeader: pr.left >= hr.left - 1 && pr.right <= hr.right + 1,
                    text: tip.innerText.trim(),
                };
            }"""
        )
        assert mobile["insideHeader"], width
        assert mobile["text"] == short, width
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
        ), width


def test_config_channel_modal_layout_tabs_animation_and_editor(
    authed_page, base_url: str
):
    """渠道配置弹窗：跨宽度布局、分段标签、左右滑动切换、空态/有配置态与内联编辑保存。"""
    page = authed_page
    page.set_viewport_size({"width": 1440, "height": 950})
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    saved_webhooks: list[dict] = []

    webhooks = [
        {
            "id": 1,
            "enabled": True,
            "url": "https://example.com/hooks/bangumi-sync",
            "method": "POST",
            "headers": "",
            "template": "",
        },
        {
            "id": 2,
            "enabled": False,
            "url": "https://example.com/hooks/backup",
            "method": "GET",
            "headers": "",
            "template": "",
        },
    ]

    def webhook_handler(route) -> None:
        method = route.request.method
        if method == "GET":
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {"status": "success", "data": webhooks}, ensure_ascii=False
                ),
            )
        elif method == "POST":
            payload = route.request.post_data_json or {}
            saved_webhooks.append(payload)
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {"status": "success", "data": {"id": 3, **payload}},
                    ensure_ascii=False,
                ),
            )
        else:
            route.continue_()

    def empty_handler(payload: list) -> None:
        def handler(route) -> None:
            if route.request.method == "GET":
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(
                        {"status": "success", "data": payload}, ensure_ascii=False
                    ),
                )
            else:
                route.continue_()

        return handler

    page.route("**/api/notification/webhooks", webhook_handler)
    page.route("**/api/notification/emails", empty_handler([]))
    page.route(
        "**/api/notification/wecoms",
        empty_handler(
            [
                {
                    "id": 7,
                    "enabled": True,
                    "key": "wecom-demo-key",
                    "msg_type": "markdown",
                    "template": "",
                }
            ]
        ),
    )
    page.route("**/api/notification/dingtalks", empty_handler([]))

    _open_config(page, base_url)
    page.locator("#config-section-notify").get_by_role(
        "button", name="渠道配置"
    ).click()
    modal = page.locator("#channelConfigModal")
    expect(modal).to_be_visible()
    expect(modal.locator("#channel-webhook-list .channel-item")).to_have_count(2)
    expect(modal.locator("#channel-webhook-list")).to_contain_text("Webhook #1")
    assert modal.locator("#channel-webhook-list .channel-item--enabled").count() == 1
    assert modal.locator("#channel-webhook-list .channel-item__dot").count() == 2
    assert (
        modal.locator("#inline-webhook-url").get_attribute("placeholder")
        == "https://your-webhook-url.com/hook"
    )
    assert modal.locator("#tab-webhook").get_attribute("aria-selected") == "true"
    assert modal.locator("#tab-webhook").get_attribute("aria-controls") == (
        "channel-webhook-pane"
    )
    assert modal.locator("#channel-webhook-pane").get_attribute("aria-labelledby") == (
        "tab-webhook"
    )

    # 各宽度下弹窗保持可用宽度且无横向溢出
    for width in (1440, 1024, 768, 390):
        page.set_viewport_size({"width": width, "height": 950})
        page.wait_for_timeout(140)
        metrics = page.evaluate(
            """() => {
                const modal = document.getElementById('channelConfigModal');
                const dialog = modal.querySelector('.modal-dialog');
                const body = modal.querySelector('.modal-body');
                const tabs = Array.from(
                    modal.querySelectorAll('.channel-config-tabs .nav-link')
                );
                const tab = tabs[0];
                const card = modal.querySelector('#channel-webhook-list .channel-item');
                return {
                    dialogWidth: dialog.getBoundingClientRect().width,
                    dialogLeft: dialog.getBoundingClientRect().left,
                    dialogRight: dialog.getBoundingClientRect().right,
                    viewport: window.innerWidth,
                    docOverflow: document.documentElement.scrollWidth - window.innerWidth,
                    bodyOverflow: body.scrollWidth - body.clientWidth,
                    tabFont: parseFloat(getComputedStyle(tab).fontSize),
                    tabInside: tabs.every((el) => {
                        const r = el.getBoundingClientRect();
                        return r.left >= 0 && r.right <= window.innerWidth + 1;
                    }),
                    cardInside:
                        !!card &&
                        card.getBoundingClientRect().right <= body.getBoundingClientRect().right + 1,
                    cardWidth: card ? card.getBoundingClientRect().width : 0,
                };
            }"""
        )
        assert metrics["docOverflow"] <= 1, width
        assert metrics["bodyOverflow"] <= 1, width
        assert metrics["tabInside"], width
        assert metrics["cardInside"], width
        assert metrics["dialogLeft"] >= 0 and metrics["dialogRight"] <= width + 1
        if width >= 768:
            min_width = 1000 if width >= 1200 else width - 48
            assert metrics["dialogWidth"] >= min_width, (width, metrics)
        assert metrics["tabFont"] >= 11.5, (width, metrics)
        assert metrics["cardWidth"] >= 300, (width, metrics)

    page.set_viewport_size({"width": 1440, "height": 950})
    page.wait_for_timeout(140)

    # 切换标签播放左右滑动动画并同步 aria-selected / tabindex
    modal.locator("#tab-email").click()
    slide_left = page.evaluate(
        """() => {
            const c = document.getElementById('channelConfigTabContent');
            return {
                cls: c.className,
                height: c.style.height,
                leaving: c.querySelectorAll('.channel-pane-leaving').length,
                entering: c.querySelectorAll('.channel-pane-entering').length,
                selected: document.getElementById('tab-email').getAttribute('aria-selected'),
                prevSelected: document.getElementById('tab-webhook').getAttribute('aria-selected'),
            };
        }"""
    )
    assert "is-sliding-left" in slide_left["cls"]
    assert slide_left["leaving"] == 1 and slide_left["entering"] == 1
    assert slide_left["height"] != ""
    assert slide_left["selected"] == "true"
    assert slide_left["prevSelected"] == "false"
    page.wait_for_function(
        """() => {
            const c = document.getElementById('channelConfigTabContent');
            return !c.classList.contains('is-tab-switching') &&
                c.querySelectorAll('.channel-pane-leaving, .channel-pane-entering').length === 0 &&
                c.style.height === '';
        }""",
        timeout=3000,
    )
    expect(modal.locator("#channel-email-pane")).to_be_visible()
    expect(modal.locator("#channel-email-list")).to_contain_text("暂无邮件配置")
    assert modal.locator("#channel-email-list .channel-pane__empty").count() == 1

    modal.locator("#tab-webhook").click()
    page.wait_for_function(
        "() => document.getElementById('channelConfigTabContent').classList.contains('is-sliding-right')",
        timeout=1000,
    )
    page.wait_for_function(
        "() => !document.getElementById('channelConfigTabContent').classList.contains('is-tab-switching')",
        timeout=3000,
    )

    # 键盘左右键切换标签
    modal.locator("#tab-webhook").focus()
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(350)
    assert modal.locator("#tab-email").get_attribute("aria-selected") == "true"
    expect(modal.locator("#channel-email-pane")).to_be_visible()
    page.keyboard.press("Home")
    page.wait_for_timeout(350)
    assert modal.locator("#tab-webhook").get_attribute("aria-selected") == "true"
    expect(modal.locator("#channel-webhook-pane")).to_be_visible()

    # 减少动效：直接切换不挂滑动临时类
    page.emulate_media(reduced_motion="reduce")
    modal.locator("#tab-wecom").click()
    expect(modal.locator("#channel-wecom-pane")).to_be_visible()
    reduced_state = page.evaluate(
        """() => {
            const c = document.getElementById('channelConfigTabContent');
            return {
                cls: c.className,
                height: c.style.height,
                leaving: c.querySelectorAll('.channel-pane-leaving').length,
                entering: c.querySelectorAll('.channel-pane-entering').length,
            };
        }"""
    )
    assert "is-tab-switching" not in reduced_state["cls"]
    assert reduced_state["height"] == ""
    assert reduced_state["leaving"] == 0 and reduced_state["entering"] == 0
    page.emulate_media(reduced_motion="no-preference")

    # 有配置态卡片 + 内联编辑添加并保存
    expect(modal.locator("#channel-wecom-list .channel-item")).to_have_count(1)
    expect(modal.locator("#channel-wecom-list")).to_contain_text("企业微信 #7")
    assert modal.locator("#tab-wecom").get_attribute("aria-selected") == "true"
    modal.locator("#tab-webhook").click()
    page.wait_for_timeout(350)
    modal.locator("#channel-webhook-pane .channel-pane__add").click()
    editor = modal.locator("#channel-webhook-editor")
    expect(editor).to_be_visible()
    assert editor.locator(".channel-editor__title").inner_text().strip() == (
        "添加 Webhook 配置"
    )
    assert modal.locator("#inline-webhook-method option").count() == 2
    assert (
        modal.locator("#inline-webhook-template").get_attribute("placeholder")
        == "留空则使用内置模板（推荐）"
    )
    modal.locator("#inline-webhook-url").fill("https://example.com/hooks/new")
    modal.locator("#inline-webhook-template").fill(
        '{"title": "{title}", "extra": "__type_fields__"}'
    )
    editor.get_by_role("button", name="保存").click()
    page.wait_for_function(
        "() => document.getElementById('channel-webhook-editor').style.display === 'none'",
        timeout=5000,
    )
    assert len(saved_webhooks) == 1, saved_webhooks
    assert saved_webhooks[0]["url"] == "https://example.com/hooks/new"
    assert saved_webhooks[0]["enabled"] is True
    assert saved_webhooks[0]["method"] == "POST"
    assert '"extra": "__type_fields__"' in saved_webhooks[0]["template"]

    # 暗色主题下弹窗表面跟随主题，无横向溢出
    light_bg = modal.locator(".modal-content").evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )
    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'dark')")
    page.wait_for_timeout(150)
    dark_bg = modal.locator(".modal-content").evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )
    assert dark_bg != light_bg
    assert page.evaluate(
        "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    )
    page.evaluate("() => document.documentElement.removeAttribute('data-theme')")

    modal.locator(".modal-footer .btn").click()
    expect(modal).to_be_hidden()
    assert page_errors == []

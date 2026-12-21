"""配置页：全宽表单、顶行工具栏、高级设置显隐与自动保存改造。"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

BASIC_IDS = [
    "config-section-bgm",
    "config-section-sync",
    "config-section-advanced",
    "config-section-auth",
    "config-section-logs",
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
    ):
        assert page.locator(visible_selector).is_visible(), visible_selector
    assert "安全提醒" in page.locator("#config-section-auth").inner_text()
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
    ):
        assert page.locator(visible_selector).is_visible(), visible_selector
    assert page.get_by_text("匹配增强（LLM）", exact=True).is_visible()
    assert page.get_by_text("Bangumi API 限速", exact=True).is_visible()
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
    """目录 / 跳转 UI 全部移除；顶行工具栏包含唯一高级开关与横向备份 / 恢复按钮。"""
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
            const tip = toolbar.querySelector(
                '.config-advanced-toggle [data-bs-toggle="tooltip"]'
            );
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
            };
        }"""
    )
    assert structure["beforeForm"] is True
    assert structure["toggleInToolbar"] is True
    assert structure["toggleCount"] == 1
    assert structure["allToggles"] == 1
    assert structure["actionCount"] == 2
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

    backup = toolbar.get_by_role("button", name="备份配置")
    restore = toolbar.get_by_role("button", name="恢复配置")
    expect(backup).to_be_visible()
    expect(restore).to_be_visible()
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
    """初始加载不触发自动保存；用户输入防抖后自动提交并给出状态反馈。"""
    page = authed_page
    posts = _mock_config_posts(page)
    _open_config(page, base_url)
    page.wait_for_timeout(1200)
    assert posts == [], "初始加载不应触发自动保存"

    log_file = page.locator("#log-file")
    log_file.fill("first")
    page.wait_for_timeout(150)
    log_file.fill("second")
    expect(page.locator("#config-autosave-status")).to_be_visible()
    page.wait_for_timeout(1500)

    assert len(posts) == 1, "连续输入应合并为一次保存"
    assert posts[0]["dev"]["log_file"] == "second"
    expect(page.locator("#config-autosave-status")).to_contain_text("已保存")
    assert page.locator("#toast-container .toast").count() == 0, (
        "自动保存成功不应再弹右下角重复 toast"
    )


def test_config_autosave_failure_keeps_input_and_allows_retry(
    authed_page, base_url: str
):
    """自动保存失败：保留输入、展示失败状态并提供重试。"""
    page = authed_page
    posts = _mock_config_posts(page, fail_times=1)
    _open_config(page, base_url)

    log_file = page.locator("#log-file")
    log_file.fill("./retry.log")
    status = page.locator("#config-save-status")
    status.wait_for(state="visible", timeout=10000)
    expect(status).to_contain_text("配置未保存")
    expect(page.locator("#toast-container")).to_contain_text(
        "配置保存失败", timeout=5000
    )
    assert log_file.input_value() == "./retry.log"
    expect(page.locator("#config-autosave-status")).to_contain_text("保存失败")
    expect(page.locator(".config-autosave-status__retry")).to_be_visible()

    page.locator(".config-autosave-status__retry").click()
    page.wait_for_timeout(1200)
    expect(page.locator("#config-save-status")).to_have_count(0)
    assert len(posts) == 2
    assert posts[1]["dev"]["log_file"] == "./retry.log"
    assert log_file.input_value() == "./retry.log"
    expect(page.locator("#config-autosave-status")).to_contain_text("已保存")
    toast_text = page.locator("#toast-container").text_content() or ""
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
    """网络配置三组顺序、SSL 与 HTTP 同行，且智能配置入口完全移除。"""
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
    assert titles == ["HTTP 代理", "反向代理", "ECH"]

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
    """移动端共享顶行工具栏：唯一高级开关直接可见，备份/恢复横向并排且无溢出。"""
    page = authed_page
    page.set_viewport_size({"width": 375, "height": 844})
    _open_config(page, base_url)

    for width in (375, 390, 768):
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
                };
            }"""
        )
        assert actions["count"] == 2
        assert actions["sameRow"]
        assert actions["ordered"]
        assert actions["inside"]
        assert actions["toolbarInsideViewport"]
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
    """顶行备份会先落盘待保存修改，恢复按钮可正常打开模态框。"""
    page = authed_page
    posts = _mock_config_posts(page)
    backup_posts: list[dict] = []

    def backup_handler(route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        backup_posts.append(route.request.post_data_json or {})
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "success", "data": {}}),
        )

    def backups_handler(route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "success", "data": {"backups": []}}),
        )

    page.route("**/api/config/backup", backup_handler)
    page.route("**/api/config/backups", backups_handler)
    _open_config(page, base_url)

    page.locator("#log-file").fill("./toolbar-backup.log")
    page.locator(".config-toolbar").get_by_role("button", name="备份配置").click()
    page.wait_for_function("() => !!document.querySelector('.toast')", timeout=10000)
    expect(page.locator("#toast-container")).to_contain_text("配置备份成功")
    assert len(posts) == 1, "备份前应先落盘自动保存的修改"
    assert posts[0]["dev"]["log_file"] == "./toolbar-backup.log"
    assert len(backup_posts) == 1

    page.locator(".config-toolbar").get_by_role("button", name="恢复配置").click()
    expect(page.locator("#restoreConfigModal")).to_be_visible()
    page.locator("#restoreConfigModal .btn-close").click()
    expect(page.locator("#restoreConfigModal")).to_be_hidden()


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

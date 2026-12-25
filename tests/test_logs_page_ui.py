"""日志管理页（/logs）改版的页面结构与交互契约测试。

只覆盖日志页自身的新增结构/行为；胶囊按钮等公共契约仍由 tests/test_ui_css.py 负责。
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = REPO_ROOT / "templates" / "logs.html"
JS_PATH = REPO_ROOT / "static" / "js" / "logs.js"
CSS_PATH = REPO_ROOT / "static" / "css" / "logs.css"


@pytest.fixture(scope="module")
def html():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def js():
    return JS_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def css():
    raw = CSS_PATH.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", raw, flags=re.S)


def _block(source, name):
    match = re.search(
        r"{%\s*block\s+" + re.escape(name) + r"\s*%}(.*?){%\s*endblock\s*%}",
        source,
        re.S,
    )
    assert match, f"template is missing block {name}"
    return match.group(1)


def _rules(css, selector):
    """Return declaration bodies of every exact-selector rule in document order."""
    pattern = re.compile(r"(?:^|\})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", re.S)
    return pattern.findall(css)


def _rule(css, selector):
    bodies = _rules(css, selector)
    assert bodies, f"missing CSS rule for {selector}"
    return bodies[0]


# ── 模板结构 ────────────────────────────────────────────────────────────────


class TestLogsTemplateStructure:
    def test_page_css_block_only_scopes_logs_stylesheet(self, html):
        block = _block(html, "page_css")
        hrefs = re.findall(r'href="([^"]+)"', block)
        assert len(hrefs) == 1
        assert "/static/css/logs.css" in hrefs[0]
        assert "{% block page_actions %}" in html
        assert "app-action-capsule--inline" in html

    def test_stats_use_one_compact_row_without_xl_four_column_layout(self, html):
        assert 'class="row row-cols-2 row-cols-md-4 g-2 log-stats"' in html
        assert "row-cols-xl-4" not in html
        assert html.count("stats-card log-stat") == 4
        # 四个数值 id 由 stats_card 宏渲染（模板源码里是宏参数）
        for value_id in ("log-size", "log-lines", "log-modified", "log-errors"):
            assert f"'{value_id}'" in html, value_id

    def test_filter_toolbar_sits_directly_before_log_viewer(self, html):
        filters_at = html.index('id="log-filters"')
        viewer_at = html.index('id="log-content"')
        assert filters_at < viewer_at
        section = html[filters_at:viewer_at]
        for needle in (
            'id="log-filter-toggle"',
            'aria-controls="log-filter-body"',
            'aria-expanded="false"',
            'id="log-filter-body"',
            'id="log-search"',
            'placeholder="搜索番名、用户名或错误信息"',
            'aria-label="搜索日志"',
            'id="log-level"',
            'id="log-lines-limit"',
            'onclick="applyLogFilter()"',
            'onclick="resetLogFilters()"',
        ):
            assert needle in section, needle
        # 筛选条位于日志卡头部开关之后，而不是独立的顶部卡片
        assert html.index('id="grouped-view"') < filters_at
        assert 'id="debug-mode-hint"' in section

    def test_initial_content_is_loading_skeleton_not_plain_pre(self, html):
        assert 'id="log-content"' in html
        assert 'class="log-viewer"' in html
        assert 'data-log-state="loading"' in html
        assert 'aria-busy="true"' in html
        assert "app-loading-state" in html
        assert "app-skeleton" in html
        assert "<pre" not in html

    def test_wrap_toggle_exposes_state(self, html):
        assert 'id="log-wrap-toggle"' in html
        assert 'aria-pressed="true"' in html
        assert 'id="log-wrap-state"' not in html
        assert "log-wrap-toggle__state" not in html
        assert "自动换行" in html

    def test_back_to_latest_button_starts_hidden(self, html):
        assert 'id="log-back-to-latest"' in html
        buttons = re.findall(r'<button[^>]*id="log-back-to-latest"[^>]*>', html, re.S)
        assert len(buttons) == 1
        button = buttons[0]
        assert "log-follow-btn" in button
        assert "is-hidden" in button
        assert 'aria-hidden="true"' in button
        assert 'onclick="returnToLatestLogs()"' in button
        assert "回到最新" in html

    def test_legacy_controls_and_clear_modal_are_preserved(self, html):
        for element_id in (
            "grouped-view",
            "auto-refresh",
            "log-level",
            "log-search",
            "log-lines-limit",
            "debug-mode-hint",
            "clearLogsModal",
            "backup-before-clear",
        ):
            assert f'id="{element_id}"' in html, element_id
        assert re.search(r'id="grouped-view"\s+checked', html)
        assert re.search(r'id="auto-refresh"\s+checked', html)
        assert 'onclick="clearLogs()"' in html
        assert 'onclick="confirmClearLogs()"' in html
        assert "清空前创建备份" in html
        assert 'data-bs-dismiss="modal"' in html

    def test_scripts_block_only_loads_logs_script(self, html):
        block = _block(html, "scripts")
        assert len(re.findall(r"<script\b", block)) == 1
        assert "/static/js/logs.js" in block


# ── 脚本契约 ────────────────────────────────────────────────────────────────


class TestLogsScriptContracts:
    def test_every_looked_up_id_exists_in_template(self, html, js):
        template_ids = set(re.findall(r'id="([^"]+)"', html))
        # 统计数值的 id 经 stats_card 宏输出，不在模板字面量 id="..." 中
        template_ids |= set(
            re.findall(r"stats_card\(\s*'[^']+'\s*,\s*'[^']+'\s*,\s*'([^']+)'", html)
        )
        js_ids = set(re.findall(r"getElementById\('([^']+)'\)", js))
        assert js_ids, "logs.js no longer looks up any DOM ids"
        assert not (js_ids - template_ids), js_ids - template_ids
        # 新增筛选/换行/跟随/统计控件都必须被脚本实际接管
        for required in (
            "log-wrap-toggle",
            "log-back-to-latest",
            "log-filter-toggle",
            "log-filters",
            "log-filter-count",
            "log-size",
            "log-lines",
            "log-modified",
            "log-errors",
        ):
            assert required in js_ids, required
        assert "log-wrap-state" not in js_ids

    def test_inline_onclick_handlers_are_exported_on_window(self, html, js):
        handlers = set(re.findall(r'onclick="([A-Za-z_$][\w$]*)\(', html))
        assert handlers == {
            "applyLogFilter",
            "clearLogs",
            "confirmClearLogs",
            "refreshLogs",
            "resetLogFilters",
            "returnToLatestLogs",
        }
        for name in sorted(handlers):
            assert re.search(rf"window\.{name}\s*=", js), name

    def test_polling_visibility_pause_and_signature_dedupe_are_kept(self, js):
        assert "setInterval(" in js
        assert re.search(r"loadLogs\(\{ reason: 'poll' \}\);?\s*\}, 5000\);", js)
        assert "visibilitychange" in js
        assert "document.hidden" in js
        assert "stopAutoRefresh()" in js
        assert "startAutoRefresh()" in js
        assert "sameSignature" in js
        assert "lastDataSignature" in js
        assert "lastGrouped" in js
        assert "requestSeq" in js
        # 分组参数仍随请求发送
        assert "params.set('grouped', 'true')" in js
        assert "apiFetch('/api/logs?'" in js

    def test_run_id_focus_and_clear_backup_are_kept(self, js):
        assert "applyUrlRunIdFocus" in js
        assert "focusPendingGroupCard" in js
        assert "backup-before-clear" in js
        assert "/api/logs/clear" in js
        assert "backup" in js

    def test_polling_sends_conditional_modified_size_and_handles_not_modified(self, js):
        assert "params.set('modified'" in js
        assert "params.set('size'" in js
        assert "data.not_modified" in js
        assert "stats.size === lastSize" in js
        assert "Object.assign({}, appliedFilter)" in js

    def test_empty_and_error_states_are_rendered_separately(self, js):
        empty = js[
            js.index("function renderEmptyState") : js.index(
                "function renderErrorState"
            )
        ]
        error = js[js.index("function renderErrorState") :]
        assert "app-empty-state" in empty
        assert "暂无日志" in empty
        assert "没有匹配的日志" in empty
        assert "appendChild(wrap)" in empty
        assert "app-error-state" in error
        assert "日志加载失败" in error
        assert "appendChild(wrap)" in error
        # 二者都会退出分组布局并各自标记状态，失败态不会被当成空数据
        assert "container.dataset.logState = 'empty'" in empty
        assert "container.dataset.logState = 'error'" in error
        assert "container.classList.remove('log-viewer--grouped')" in empty
        assert "container.classList.remove('log-viewer--grouped')" in error
        # 失败态提供重试并回到加载态
        assert "retry" in error
        assert "loadLogs(" in error
        # 空态只有“筛选无结果”才给重置按钮
        assert "hasActiveFilters(filter)" in empty
        assert "resetLogFilters()" in empty
        # data-log-state 区分 loading / content / empty / error
        for state in ("loading", "content", "empty", "error"):
            assert f"currentLogState = '{state}'" in js, state
            assert f"dataset.logState = '{state}'" in js, state

    def test_stack_is_collapsed_by_default_and_remembers_expansion(self, html, js):
        assert "log-stack" not in html
        assert "new Set()" in js
        assert "openStackKeys.has(key)" in js
        details_start = js.index("function buildStackDetails")
        details_body = js[details_start : details_start + 2400]
        assert "document.createElement('details')" in details_body
        assert "openStackKeys.has(key)" in details_body
        assert "details.open = true" in details_body
        # 只有记录过的 key 才默认展开：直接构造 details 时没有 open 属性
        assert "details.open = true" not in js[:details_start]
        # 堆栈折叠状态在重绘间保留，内容变化才重置
        assert "openStackKeys.clear()" in js

    def test_stack_blocks_are_rendered_inside_details_not_as_rows(self, js):
        start = js.index("function buildStackDetails")
        block = js[start : start + 2000]
        assert "className = 'log-stack__summary'" in block
        assert "className = 'log-stack__body'" in block
        assert "className = 'log-stack__line'" in block
        assert "summary" in block
        assert "异常堆栈" in block

    def test_row_renderer_uses_fixed_columns_and_highlight_only_for_matches(self, js):
        row = js[
            js.index("function buildLogRow") : js.index("function buildFragmentRow")
        ]
        assert "log-line__time" in row
        assert "log-line__level" in row
        assert "log-line__message" in row
        assert "log-level-badge log-level-badge--" in row
        assert "log-stack" not in row
        assert "buildStackDetails" in row
        assert "appendHighlighted" in row
        assert "log-match" in js[js.index("function appendHighlighted") :]
        # 行本身不拼接级别颜色/内联样式
        assert "style." not in row
        assert "log-line--error" not in row

    def test_wrap_toggle_switches_class_and_pressed_state(self, js):
        assert "log-viewer--nowrap" in js
        assert "aria-pressed" in js
        assert "log-wrap-state" not in js
        assert "logWrapEnabled ? '开' : '关'" not in js
        assert "logWrapEnabled = !logWrapEnabled" in js

    def test_numeric_stats_reuse_shared_count_animation(self, js):
        # 日志行数 / 错误数量复用看板的数字补间动效；大小与最后修改保持文本原样
        assert "window.animateStatNumber" in js
        stats_fn = js[
            js.index("function displayLogStats") : js.index(
                "function animateLogStatNumber"
            )
        ]
        assert "animateLogStatNumber(linesEl, lines)" in stats_fn
        assert "animateLogStatNumber(errorsEl, errors)" in stats_fn
        assert "sizeEl.textContent = formatFileSize(size)" in stats_fn
        assert "modifiedEl.textContent" in stats_fn
        helper = js[
            js.index("function animateLogStatNumber") : js.index(
                "function updateDebugHint"
            )
        ]
        assert "return Math.round(current).toLocaleString();" in helper

    def test_follow_state_machine_contract(self, js):
        assert re.search(r"FOLLOW_BOTTOM_THRESHOLD\s*=\s*\d+", js)
        assert "function isNearBottom" in js
        assert "function handleLogScroll" in js
        assert "function handleSelectionChange" in js
        assert "document.addEventListener('selectionchange'" in js
        assert "addEventListener('scroll', handleLogScroll, true)" in js
        assert "pendingRender" in js
        assert "function flushPendingRender" in js
        assert "hasActiveSelection" in js
        assert "function returnToLatestLogs" in js
        assert "log-follow-btn--new" in js
        assert "is-hidden" in js
        # 向上翻阅 / 选中文字都只暂停，不打断筛选参数
        scroll_fn = js[
            js.index("function handleLogScroll") : js.index(
                "function handleSelectionChange"
            )
        ]
        assert "followPaused = true" in scroll_fn
        assert "isNearBottom(scrollEl)" in scroll_fn
        select_fn = js[
            js.index("function handleSelectionChange") : js.index(
                "function flushPendingRender"
            )
        ]
        assert "followPaused = true" in select_fn
        assert "isNearBottom(scrollEl)" in select_fn
        # 回到最新恢复跟随且保留当前筛选（重绘使用已应用的 filter，不重置控件）
        back_fn = js[
            js.index("function returnToLatestLogs") : js.index(
                "function applyUrlRunIdFocus"
            )
        ]
        assert "followPaused = false" in back_fn
        assert "hasNewLogs = false" in back_fn
        assert "scrollToBottom()" in back_fn
        assert "resetLogFilters" not in back_fn
        # 暂停时新数据到达标记“新日志”，但由 pending/scroll 逻辑保留位置
        handle_fn = js[
            js.index("function handleLoadedData") : js.index(
                "function renderLoadedData"
            )
        ]
        assert "followPaused" in handle_fn
        assert "hasNewLogs = true" in handle_fn
        assert "hasActiveSelection()" in handle_fn


# ── 样式契约 ────────────────────────────────────────────────────────────────


class TestLogsStyles:
    def test_stylesheet_exists(self):
        assert CSS_PATH.is_file()
        assert CSS_PATH.stat().st_size > 1000

    def test_tokens_only_no_forced_dark_canvas(self, css):
        # 不写死黑底/白字，颜色全部走主题 token
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
        assert "rgb(" not in css and "rgba(" not in css and "hsl(" not in css
        assert "data-theme" not in css
        # 文件前部的移动端媒体查询也定义了 .log-viewer，这里取含背景声明的基础规则
        viewer_rules = [b for b in _rules(css, ".log-viewer") if "background" in b]
        assert len(viewer_rules) == 1
        viewer = viewer_rules[0]
        assert "background: var(--app-bg-card-header)" in viewer
        assert "font-family: var(--app-font-mono)" in viewer
        for token in (
            "var(--app-bg-card-header)",
            "var(--app-text-muted)",
            "var(--app-red-soft)",
            "var(--app-orange-soft)",
            "var(--app-primary-soft)",
        ):
            assert token in css, token

    def test_fixed_columns_for_time_level_message(self, css):
        assert "--log-time-col: 23ch" in css
        assert "--log-level-col: 4.8rem" in css
        line = _rule(css, ".log-line")
        assert "display: grid" in line
        assert (
            "grid-template-columns: var(--log-time-col) var(--log-level-col) minmax(0, 1fr)"
            in line
        )
        assert "column-gap: var(--log-gap)" in line
        time_rule = _rule(css, ".log-line__time")
        assert "font-variant-numeric: tabular-nums" in time_rule
        assert "text-overflow: ellipsis" in time_rule
        message_rule = _rule(css, ".log-line__message")
        assert "white-space: pre-wrap" in message_rule
        assert "overflow-wrap: anywhere" in message_rule

    def test_only_level_badge_and_match_words_are_coloured(self, css):
        line = _rule(css, ".log-line")
        assert "color: var(--app-text)" in line
        # 旧版整行语义色被显式压回正文色
        override = re.search(
            r"\.log-viewer \.log-line,.*?\.log-viewer \.log-line\.log-line--error\s*\{([^}]*)\}",
            css,
            re.S,
        )
        assert override, "neutral row override is missing"
        assert "color: var(--app-text)" in override.group(1)
        for level in ("error", "warning", "info", "debug"):
            badge = _rule(css, f".log-level-badge--{level}")
            assert "color:" in badge and "background:" in badge
        # 旧版按级别给整行染色的规则不应存在于本页样式
        assert not re.search(
            r"\.log-line(?:--(?:error|warning|info|debug))?\s*\{[^}]*color:\s*var\(--app-(?:red|orange|primary)\)",
            css,
            re.S,
        )
        match_rule = _rule(css, ".log-match")
        assert "background: var(--app-orange-soft)" in match_rule

    def test_nowrap_mode_keeps_explicit_switch_state(self, css):
        assert ".log-viewer--nowrap .log-line__message" in css
        nowrap_rule = _rule(css, ".log-viewer--nowrap .log-line__message")
        assert "white-space: pre" in nowrap_rule
        assert ".log-viewer--nowrap .log-stack__line" in css
        # 换行开关自身有按下/未按下两态样式（关闭态沿用轨道默认外观）
        assert ".log-wrap-toggle::before" in css
        assert ".log-wrap-toggle[aria-pressed='true']" in css
        assert ".log-wrap-toggle__state" not in css

    def test_wrap_toggle_pressed_state_drops_dark_rim(self, css):
        # 开启态不再叠加深色描边（与旁边 form-switch 选中态一致），只保留主题色胶囊
        pressed = _rule(css, ".log-wrap-toggle[aria-pressed='true']::before")
        assert "background-color: var(--app-primary)" in pressed
        assert "box-shadow: none" in pressed
        assert "--app-text" not in pressed
        # 未开启态仍使用 token 边框，键盘焦点环保留
        off = _rule(css, ".log-wrap-toggle::before")
        assert "var(--app-border-strong)" in off
        assert ".log-wrap-toggle:focus-visible" in css
        assert "outline: 2px solid var(--app-border-focus)" in css

    def test_stack_is_a_native_details_with_chevron(self, css):
        assert ".log-stack[open] .log-stack__chevron" in css
        summary = _rule(css, ".log-stack__summary")
        assert "list-style: none" in summary
        assert "::-webkit-details-marker" in css
        assert "overflow-x: auto" in _rule(css, ".log-stack__body")

    def test_module_tag_parsed_and_context_tags_hidden_in_group_body(self, js, css):
        assert "TAG_RE = /^\\[(run|req|batch|mod):" in js
        assert "hideContextTags" in js
        assert "tag.type !== 'mod'" in js
        assert "log-tag log-tag--module" in js
        assert "hideContextTags: true" in js
        module_rule = _rule(css, ".log-tag--module")
        assert "border: 1px solid var(--app-border)" in module_rule
        assert "background: transparent" in module_rule

    def test_mobile_filter_collapse_and_compact_columns(self, css):
        assert "@media (max-width: 991.98px)" in css
        assert ".log-filters.is-open .log-filters__body" in css
        assert ".log-filter-toggle" in css
        assert "display: none" in _rule(css, ".log-filter-toggle")
        assert "@media (min-width: 992px)" in css
        mobile = css[css.index("@media (max-width: 575.98px)") :]
        assert "--log-time-col: 8ch" in mobile
        assert "--log-level-col: 3.6rem" in mobile
        assert ".log-time-full" in mobile and ".log-time-short" in mobile
        assert ".log-viewer:not(.log-viewer--nowrap) .log-tag" in mobile
        assert "word-break: break-all" in mobile
        # 极窄屏统计数值不裁切
        narrow = css[
            css.index("@media (max-width: 374.98px)") : css.index(
                "@media (max-width: 575.98px)"
            )
        ]
        assert "overflow-wrap: anywhere" in narrow

    def test_follow_button_has_new_log_indicator_and_motion_guard(self, css):
        assert ".log-follow-btn--new .log-follow-btn__dot" in css
        assert "prefers-reduced-motion" in css
        assert ".log-follow-btn" in css
        btn = _rule(css, ".log-follow-btn")
        assert "position: absolute" in btn

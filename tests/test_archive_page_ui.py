"""离线数据页（/bangumi-archive）UI 回归：统计卡对齐看板、导入区合并与样式 token。"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = REPO_ROOT / "templates" / "bangumi_archive.html"
CSS_PATH = REPO_ROOT / "static" / "css" / "archive.css"
JS_PATH = REPO_ROOT / "static" / "js" / "bangumi_archive.js"


@pytest.fixture(scope="module")
def html():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def css():
    raw = CSS_PATH.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", raw, flags=re.S)


@pytest.fixture(scope="module")
def js():
    return JS_PATH.read_text(encoding="utf-8")


def _rule(css, selector):
    pattern = re.compile(r"(?:^|\})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", re.S)
    bodies = pattern.findall(css)
    assert bodies, f"missing CSS rule for {selector}"
    return bodies[0]


def _media_blocks(css, query):
    head = f"@media {query} {{"
    blocks = []
    pos = 0
    while True:
        found = css.find(head, pos)
        if found == -1:
            break
        start = found + len(head)
        depth = 1
        idx = start
        while depth and idx < len(css):
            if css[idx] == "{":
                depth += 1
            elif css[idx] == "}":
                depth -= 1
            idx += 1
        blocks.append(css[start : idx - 1])
        pos = idx
    assert blocks, f"missing media block for {query}"
    return "\n".join(blocks)


def _last_media_block(css, query):
    head = f"@media {query} {{"
    start = css.rindex(head) + len(head)
    depth = 1
    idx = start
    while depth and idx < len(css):
        if css[idx] == "{":
            depth += 1
        elif css[idx] == "}":
            depth -= 1
        idx += 1
    return css[start : idx - 1]


def _slice(html, start_marker, end_marker):
    start = html.index(start_marker)
    end = html.index(end_marker, start)
    return html[start:end]


class TestArchiveStatsCards:
    """统计卡复用看板 stats_card 宏：SVG 图标、字号与入场错峰一致。"""

    def test_reuses_dashboard_stats_macro_and_svg_icons(self, html):
        assert '{% from "_macros/ui.html" import stats_card %}' in html
        calls = re.findall(
            r"stats_card\(\s*'([^']+)'\s*,\s*'([^']+)'\s*,\s*'([^']+)'", html
        )
        assert calls == [
            ("check-circle", "启用状态", "archive-enabled"),
            ("database", "Active 库", "archive-active"),
            ("gauge", "库大小", "archive-db-size"),
            ("calendar", "Dump 日期", "archive-dump-date"),
        ]
        # 旧的手写 Bootstrap 图标不再用于统计卡
        assert "bi-toggle-on" not in html
        assert "bi-hdd" not in html
        assert "bi-calendar-event" not in html
        assert "value_class='stats-value--compact'" in html

    def test_stats_cards_animate_in_with_stagger_variables(self, html, css):
        for index in range(4):
            assert f'style="--app-stagger-i: {index}"' in html
        col = _rule(css, ".archive-page .archive-stats > .col")
        assert "animation: app-fade-up 0.22s var(--app-ease-smooth) backwards;" in col
        assert "var(--app-stagger-i" in col
        assert "var(--app-stagger-step" in col

    def test_stats_typography_and_icon_motion_follow_design_tokens(self, css):
        label = _rule(css, ".archive-page .stats-card .stats-label")
        assert "var(--app-fs-xs)" in label
        assert "var(--app-fw-semibold)" in label
        assert "var(--app-lh-snug)" in label
        value = _rule(css, ".archive-page .stats-card .stats-value")
        assert "var(--app-fs-2xl)" in value
        assert "font-weight: 700;" in value
        assert "var(--app-lh-tight)" in value
        compact = _rule(css, ".archive-page .stats-card .stats-value--compact")
        assert "var(--stats-value-compact-font, var(--app-fs-md))" in compact
        assert "font-size: 1.1rem" not in css
        icon = _rule(css, ".archive-page .stats-card .stats-icon .anim-icon")
        assert "color: inherit;" in icon
        assert "transition: transform var(--app-duration-fast)" in icon
        hover = _rule(
            css,
            ".archive-page .stats-card:is(:hover, :focus-within) .stats-icon .anim-icon",
        )
        assert "transform: scale(1.06);" in hover

    def test_reduced_motion_disables_archive_card_motion(self, css):
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".archive-page .archive-stats > .col," in reduced
        assert ".archive-page .stats-card .stats-icon .anim-icon {" in reduced
        assert "animation: none !important;" in reduced
        assert "transform: none !important;" in reduced


class TestArchiveLayoutMerge:
    """布局合并：最近导入并入任务卡、操作说明精简、保留全部脚本锚点。"""

    def test_recent_import_is_merged_into_progress_card(self, html):
        assert "archive-import-card" not in html
        assert '<h5 class="m-0 fw-semibold">最近导入</h5>' not in html
        block = _slice(html, 'id="archive-progress-card"', 'id="archive-tables-card"')
        for element_id in (
            "archive-progress-stage",
            "archive-progress-percent",
            "archive-progress-bar",
            "archive-progress-message",
            "archive-progress-retry",
            "archive-progress-log",
            "archive-last-import",
            "archive-import-duration",
            "archive-next-run",
            "archive-cron",
        ):
            assert f'id="{element_id}"' in block, element_id
        assert "导入状态" in block
        assert block.index("archive-last-import") < block.index("archive-progress-bar")

    def test_every_js_looked_up_id_exists_in_template(self, html, js):
        template_ids = set(re.findall(r'id="([^"]+)"', html))
        template_ids |= set(
            re.findall(r"stats_card\(\s*'[^']+'\s*,\s*'[^']+'\s*,\s*'([^']+)'", html)
        )
        js_ids = set(re.findall(r"getElementById\('([^']+)'\)", js))
        assert js_ids
        assert not (js_ids - template_ids), js_ids - template_ids

    def test_actions_card_uses_one_compact_hint_and_keeps_controls(self, html):
        block = _slice(html, 'id="archive-actions-card"', 'id="archive-progress-card"')
        assert "archive-actions-hint" in block
        assert "alert alert-info" not in block
        assert "<h6" not in block
        for phrase in ("服务端解压", "GitHub", ".zip", "1GB", "锁定"):
            assert phrase in block, phrase
        for needle in (
            'id="archiveTriggerBtn"',
            'id="archiveForceBtn"',
            'onclick="triggerArchiveUpdate(false)"',
            'onclick="triggerArchiveUpdate(true)"',
            'id="archive-upload-form"',
            'id="archive-upload-input"',
            'id="archive-upload-file-name"',
            "archive-file-picker",
            "archive-file-input",
            'id="archive-upload-btn"',
            'onclick="uploadLocalZip()"',
            'class="input-group archive-upload-row"',
            'id="archive-upload-file-meta"',
            'id="archive-upload-status"',
            'id="archive-mutex-note"',
            'id="archive-action-status"',
        ):
            assert needle in block, needle

    def test_actions_card_sits_above_progress_card(self, html):
        """导入操作卡位于统计卡之后、导入状态卡之前。"""
        actions = html.index('id="archive-actions-card"')
        progress = html.index('id="archive-progress-card"')
        stats = html.index(
            'class="row row-cols-1 row-cols-md-2 row-cols-xl-4 g-3 mb-3 archive-stats"'
        )
        assert stats < actions < progress

    def test_tables_and_paths_are_merged_into_one_card(self, html, css):
        """各表行数与数据源/路径合并为同一张卡，保留原 id 与复制按钮。"""
        assert 'id="archive-paths-card"' not in html
        block = _slice(html, 'id="archive-tables-card"', 'id="archive-error-card"')
        for element_id in (
            "archive-tables-card",
            "archive-row-counts-total",
            "archive-row-counts",
            "archive-data-dir",
            "archive-active-path",
            "archive-dump-filename",
            "archive-dump-size",
            "archive-live",
        ):
            assert f'id="{element_id}"' in block, element_id
        assert "离线数据信息" in block
        assert "各表行数" not in block
        # 「数据源与路径」分组小标题已移除，表内英文标签改为中文
        assert "数据源与路径" not in block
        assert "archive-paths-block__title" not in html
        assert "archive-paths-block__title" not in css
        assert "当前库路径" in block
        assert "快照文件名" in block
        assert "快照文件大小" in block
        assert "Active 库路径" not in block
        assert "Dump 文件名" not in block
        assert block.count('data-copy-target="archive-data-dir"') == 1
        assert block.count('data-copy-target="archive-active-path"') == 1
        paths_block = _rule(css, ".archive-page .archive-paths-block")
        assert "var(--app-space-4)" in paths_block
        assert "var(--app-divider)" in paths_block

    def test_row_count_table_names_are_localized(self, js):
        for raw, label in (
            ("subject", "条目"),
            ("episode", "剧集"),
            ("subject_relation", "条目关联"),
        ):
            assert raw in js
            assert label in js

    def test_cards_keep_consistent_spacing_and_tables_card_is_independent(
        self, html, css
    ):
        assert 'class="card archive-status-card" id="archive-progress-card"' in html
        assert 'class="card" id="archive-tables-card"' in html
        assert 'class="archive-info-grid mb-3"' in html
        assert 'class="card mb-3" id="archive-actions-card"' in html
        assert 'class="card mb-3 d-none" id="archive-error-card"' in html
        assert "mb-4" not in html
        # 导入状态在左、数据信息在右，同一行且等高
        progress = html.index('id="archive-progress-card"')
        tables = html.index('id="archive-tables-card"')
        grid = html.index('class="archive-info-grid mb-3"')
        assert grid < progress < tables
        info_grid = _rule(css, ".archive-page .archive-info-grid")
        assert "display: grid;" in info_grid
        assert "repeat(2, minmax(0, 1fr))" in info_grid
        assert "align-items: stretch;" in info_grid
        card = _rule(css, ".archive-page .archive-info-grid > section > .card")
        assert "height: 100%;" in card
        assert "margin-bottom: 0;" in card

    def test_merged_layout_styles_use_tokens_and_mobile_touch_sizes(self, css):
        summary = _rule(css, ".archive-page .archive-summary")
        assert "var(--app-space-4)" in summary
        assert "var(--app-divider)" in summary
        meta_label = _rule(css, ".archive-page .archive-meta__label")
        assert "var(--app-fs-xs)" in meta_label
        meta_value = _rule(css, ".archive-page .archive-meta__value")
        assert "var(--app-fs-base)" in meta_value
        hint = _rule(css, ".archive-page .archive-actions-hint")
        assert "var(--app-space-4)" in hint
        grid = _rule(css, ".archive-page .archive-actions-grid")
        assert "display: flex;" in grid
        assert "justify-content: space-between;" in grid
        assert "align-items: center;" in grid
        group = _rule(css, ".archive-page .archive-action-group")
        assert "var(--app-space-2)" in group
        assert "border:" not in group
        assert "padding:" not in group
        upload = _rule(css, ".archive-page .archive-action-group--upload")
        assert "flex: 1 1 auto;" in upload
        mobile = _media_blocks(css, "(max-width: 767.98px)")
        assert ".archive-page .archive-actions-grid {" in mobile
        assert "flex-direction: column;" in mobile
        assert ".archive-page .archive-action-group--upload {" in mobile
        assert "flex: 0 0 auto;" in mobile
        upload_row = re.search(r"\.archive-page \.archive-upload-row \{([^}]*)\}", css)
        assert upload_row and "flex-direction: column;" in upload_row.group(1)
        assert "min-height: 44px;" in css
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
        assert "rgb(" not in css and "rgba(" not in css and "hsl(" not in css


class TestArchiveFeedbackPolish:
    """浏览器预览反馈：进度行显隐、强制更新悬浮提示、侧栏离线数据导航。"""

    def test_progress_message_and_log_rows_hidden_by_default(self, html):
        assert 'id="archive-progress-message-row"' in html
        row = re.search(
            r'<div class="[^"]*d-none[^"]*"\s+id="archive-progress-message-row"', html
        )
        assert row
        log = re.search(
            r'<div class="archive-log d-none"\s+id="archive-progress-log"', html
        )
        assert log

    def test_progress_rows_toggle_by_task_state(self, js):
        # 空闲：消息行与日志行都隐藏；运行中：仅保留下方日志行
        assert "function _setProgressMessageVisible(visible)" in js
        assert "_setProgressMessageVisible(stale)" in js
        assert "stage === 'idle'" in js
        assert "logEl.classList.add('d-none')" in js
        assert "logEl.classList.remove('d-none')" in js
        assert "function _logHasContent()" in js
        assert "logEl.classList.toggle('d-none', !_logHasContent())" in js
        assert "logEl.classList.add('d-none');\n}" in js

    def test_force_update_hint_is_hover_focus_tooltip(self, html, css, js):
        wrap = _slice(
            html,
            '<span class="archive-force-wrap">',
            "强制更新会忽略 dump 日期检查，重复导入同一份数据。</span>",
        )
        assert 'id="archiveForceBtn"' in wrap
        assert 'aria-describedby="archiveForceHint"' in wrap
        assert "title=" not in wrap
        assert "forceBtn.title" not in js
        assert 'id="archiveForceHint"' in wrap
        assert 'role="tooltip"' in wrap
        assert "强制更新会忽略 dump 日期检查，重复导入同一份数据。" in html
        hint = _rule(css, ".archive-page .archive-action-hint")
        assert "opacity: 0;" in hint
        assert "visibility: hidden;" in hint
        assert "pointer-events: none;" in hint
        assert "var(--app-bg-card)" in hint
        assert "var(--app-border)" in hint
        assert "var(--app-shadow-sm)" in hint
        assert "var(--app-z-tooltip)" in hint
        reveal = re.search(
            r"\.archive-page \.archive-force-wrap:is\(:hover, :focus-within\) "
            r"\.archive-action-hint[^{]*\{([^}]*)\}",
            css,
        )
        assert reveal
        assert "opacity: 1;" in reveal.group(1)
        assert "visibility: visible;" in reveal.group(1)
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".archive-page .archive-action-hint {" in reduced
        assert "transition: none;" in reduced

    def test_force_hint_not_clipped_by_actions_card(self, css):
        card = _rule(css, ".archive-page #archive-actions-card")
        assert "position: relative;" in card
        assert "z-index: 2;" in card
        assert "overflow: visible;" in card

    def test_sidebar_archive_nav_renamed_and_animated(self):
        from app.core.navigation_registry import get_nav

        item = get_nav("bangumi-archive")
        assert item is not None
        assert item.title == "离线数据"
        assert "sidebar-nav__archive" in item.extra_item_class
        base = (REPO_ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        theme_css = (REPO_ROOT / "static" / "css" / "theme-base.css").read_text(
            encoding="utf-8"
        )
        assert "Archive 离线库" not in base
        assert "item.extra_item_class" in base
        assert "sidebar-archive-nav-in" in theme_css
        assert "sidebar-archive-nav-out" in theme_css
        assert (
            ".sidebar .nav.flex-column>.nav-item.sidebar-nav__archive.is-nav-entering"
            in theme_css
        )
        assert ".is-nav-leaving" in theme_css
        assert "var(--app-stagger-i" in theme_css
        sidebar_js = (REPO_ROOT / "static" / "js" / "sidebar.js").read_text(
            encoding="utf-8"
        )
        assert "function syncArchiveNavPresence()" in sidebar_js
        assert "app-nav-archive-on" in sidebar_js
        assert "is-nav-entering" in sidebar_js
        assert "syncArchiveNavPresence()" in sidebar_js

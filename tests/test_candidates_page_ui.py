"""候选确认页 UI 回归：筛选与结果分卡、无独立标签、下拉与按钮同高、表格对齐同步记录。"""

from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _css(name: str) -> str:
    return (_REPO_ROOT / "static/css" / name).read_text(encoding="utf-8")


def _template(name: str) -> str:
    return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    return css.split(f"{selector} {{", 1)[1].split("}", 1)[0]


def _media_block(css: str, query: str) -> str:
    head = f"@media {query} {{"
    start = css.index(head) + len(head)
    depth = 1
    idx = start
    while depth and idx < len(css):
        if css[idx] == "{":
            depth += 1
        elif css[idx] == "}":
            depth -= 1
        idx += 1
    return css[start : idx - 1]


class TestCandidatesFilterAndListCards:
    def test_filter_and_list_are_separate_cards(self):
        html = _template("pending_candidates.html")
        guide_at = html.index('class="alert alert-info pc-guide"')
        filter_at = html.index('id="candidates-filter-card"')
        list_at = html.index('id="candidates-list-card"')
        assert guide_at < filter_at < list_at

        filter_section = html[filter_at:list_at]
        list_section = html[list_at:]
        assert 'id="filter-status"' in filter_section
        assert 'onclick="loadPendingCandidates(1)"' not in filter_section
        assert "应用筛选" not in filter_section
        assert 'onclick="clearPendingFilters()"' in filter_section
        assert 'id="pending-candidates-table"' not in filter_section
        assert 'id="pending-candidates-table"' in list_section
        assert 'id="pending-candidates-status"' in list_section
        assert 'id="candidateDetailModal"' in html

        # 不再复用会与下方列表粘成一张卡片的 filter-card 外壳
        assert 'class="card mb-4 filter-card' not in filter_section
        assert "filter_card(" not in html

    def test_filter_has_no_visible_label_and_controls_share_row(self):
        html = _template("pending_candidates.html")
        filter_section = html[
            html.index('id="candidates-filter-card"') : html.index(
                'id="candidates-list-card"'
            )
        ]
        assert 'for="filter-status"' not in filter_section
        assert 'class="form-label"' not in filter_section
        select_tag = re.search(
            r'<select\b[^>]*id="filter-status"[^>]*>', filter_section, re.S
        )
        assert select_tag and 'aria-label="状态"' in select_tag.group(0)

        assert 'class="app-filter-row"' in filter_section
        assert 'class="app-filter-control"' in filter_section
        assert 'class="app-filter-actions"' in filter_section
        row = filter_section.split('class="app-filter-row"', 1)[1]
        assert 'id="filter-status"' in row
        assert 'onclick="loadPendingCandidates(1)"' not in row
        assert "应用筛选" not in row
        assert "clearPendingFilters()" in row
        js = (_REPO_ROOT / "static/js/pending_candidates.js").read_text(
            encoding="utf-8"
        )
        assert "statusFilter.addEventListener('change'" in js
        assert "loadPendingCandidates(1)" in js

    def test_template_preserves_dom_hooks(self):
        html = _template("pending_candidates.html")
        for needle in (
            'id="candidates-filter-card"',
            'id="candidates-list-card"',
            'id="filter-status"',
            'onclick="clearPendingFilters()"',
            'onclick="loadPendingCandidates()"',
            'id="pending-candidates-status"',
            'id="pending-candidates-table-wrap"',
            'id="pending-candidates-table"',
            'id="candidateDetailModal"',
            'id="candidate-detail-error"',
            'id="candidate-detail-content"',
            "pagination()",
            "loading_state()",
        ):
            assert needle in html, needle
        assert html.count('scope="col"') == 7
        # 模板内 id 唯一
        ids = re.findall(r'id="([^"]+)"', html)
        assert len(ids) == len(set(ids))

    def test_js_referenced_ids_exist_in_template(self):
        html = _template("pending_candidates.html")
        js = (_REPO_ROOT / "static/js/pending_candidates.js").read_text(
            encoding="utf-8"
        )
        template_ids = set(re.findall(r'id="([^"]+)"', html))
        referenced = set(re.findall(r"getElementById\('([^']+)'\)", js))
        assert referenced
        assert not (referenced - template_ids), referenced - template_ids


class TestCandidatesTableStyle:
    def test_list_card_table_fills_card(self):
        css = _css("pending-candidates.css")
        body = _block(css, ".pc-list-card > .card-body")
        assert "padding: 0;" in body
        pagination = _block(css, ".pc-list-card .app-pagination")
        assert "margin-top: 0;" in pagination
        assert "padding: var(--app-space-3) var(--app-space-5);" in pagination

        wrap = _block(css, "#pending-candidates-table-wrap")
        assert "overflow-x: auto;" in wrap
        table = _block(css, "#pending-candidates-table")
        assert "width: 100%;" in table
        assert "border-radius: 0;" in table
        assert "background: transparent;" in table
        header = _block(css, "#pending-candidates-table thead th")
        assert "linear-gradient(" in header
        assert "var(--app-text-muted)" in header

        actions = _block(
            css, "#pending-candidates-table .records-table-actions .btn-action"
        )
        assert "border-radius: var(--app-radius-xs);" in actions
        assert "box-shadow: none;" in actions

    def test_table_uses_theme_tokens_and_neutralizes_striped_rows(self):
        css = _css("pending-candidates.css")
        assert (
            "#pending-candidates-table.table-striped > tbody > tr:nth-of-type(odd) > *"
            in css
        )
        assert (
            "#pending-candidates-table tbody tr:not(:has(.app-empty-state)):nth-child(even) td"
            in css
        )
        assert "color-mix(in srgb, var(--app-bg-card-header) 45%, transparent)" in css
        assert "color-mix(in srgb, var(--app-primary) 7%, var(--app-bg-card))" in css
        empty = _block(
            css, "#pending-candidates-table tbody tr:has(.app-empty-state) td"
        )
        assert "padding: 0;" in empty
        assert "background: transparent;" in empty

    def test_filter_and_list_cards_stay_independent(self):
        css = _css("pending-candidates.css")
        assert ".app-main > .pc-filter-card," in css
        assert ".app-main > #candidates-list-card," in css
        cards = _block(
            css,
            ".app-main > .pc-filter-card,\n.app-main > #candidates-list-card,\n"
            ".app-main > .pc-filter-card:hover,\n.app-main > #candidates-list-card:hover",
        )
        assert "transform: none;" in cards

    def test_mobile_layout_is_compact_and_responsive(self):
        mobile = _media_block(_css("pending-candidates.css"), "(max-width: 991.98px)")
        assert (
            "#pending-candidates-table-wrap {\n        overflow-x: visible;" in mobile
        )
        table = _block(mobile, "#pending-candidates-table")
        assert "min-width: 0;" in table
        assert "width: 100%;" in table
        assert "#pending-candidates-table tbody td" in mobile

        narrow = _media_block(_css("pending-candidates.css"), "(max-width: 575.98px)")
        row = _block(narrow, ".pc-filter-row")
        assert "flex-direction: column;" in row
        actions = _block(narrow, ".pc-filter-actions")
        assert "width: 100%;" in actions
        assert "margin-left: 0;" in actions


class TestSharedFilterControlHeight:
    def test_shared_filter_controls_match_buttons(self):
        css = _css("components.css")
        controls = _block(
            css,
            ".app-filter-control__select,\n.app-filter-control .app-select,\n"
            ".filter-card .form-select,\n.filter-card .app-select,\n"
            ".log-filters__body .form-select,\n.log-filters__body .form-control,\n"
            ".log-filters__body .app-select",
        )
        assert "min-height: var(--app-control-h);" in controls
        assert "height: var(--app-control-h);" in controls
        assert "border-radius: var(--app-radius-btn);" in controls
        assert "padding-top: 0.3rem;" in controls
        assert "padding-bottom: 0.3rem;" in controls

        buttons = _block(
            css,
            ".app-filter-actions .btn,\n"
            ".filter-card .btn:not(.btn-sm):not(.btn-close),\n"
            ".log-filters__body .btn",
        )
        assert "min-height: var(--app-control-h);" in buttons
        assert "height: var(--app-control-h);" in buttons
        assert "border-radius: var(--app-radius-btn);" in buttons
        assert "padding: 0.35rem 0.95rem;" in buttons

    def test_shared_filter_controls_keep_mobile_touch_height(self):
        css = _css("components.css")
        head = "@media (max-width: 991.98px) {"
        start = css.rindex(head) + len(head)
        depth = 1
        idx = start
        while depth and idx < len(css):
            if css[idx] == "{":
                depth += 1
            elif css[idx] == "}":
                depth -= 1
            idx += 1
        mobile = css[start : idx - 1]
        assert ".app-filter-control .app-select" in mobile
        assert ".log-filters__body .form-select" in mobile
        assert ".app-filter-actions .btn" in mobile
        assert "min-height: 2.75rem;" in mobile
        assert "height: 2.75rem;" in mobile

"""待同步队列页 UI 回归：下拉只保留单个箭头、队列表格与卡片视觉统一。"""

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


class TestReplaySelectCaret:
    def test_filter_select_uses_single_app_select_caret(self):
        html = _template("bangumi_replay.html")
        assert "rp-filter-control__caret" not in html
        assert 'id="filter-status"' in html
        assert '<i class="bi bi-chevron-down' not in html

        css = _css("replay.css")
        assert ".rp-filter-control__caret" not in css
        block = _block(css, ".rp-filter-control .app-select")
        assert "border-radius: var(--app-radius-pill);" in block
        assert "padding: 0.25rem 0.65rem 0.25rem 1.95rem;" in block

    def test_app_select_suppresses_pseudo_and_background_arrows(self):
        css = _css("components.css")
        arrow = _block(
            css,
            ".app-select.dropdown-toggle::before,\n.app-select.dropdown-toggle::after,\n.app-select::before,\n.app-select::after",
        )
        assert "display: none !important;" in arrow
        assert "content: none !important;" in arrow
        assert "background-image: none;" in _block(css, ".app-select")


class TestReplayQueueTablePolish:
    def test_queue_card_and_table_drop_nested_surface(self):
        css = _css("replay.css")
        wrap = _block(css, "#replay-queue-table-wrap")
        assert "border:" not in wrap
        assert "background:" not in wrap

        table = _block(css, "#replay-queue-table")
        assert "width: 100%;" in table
        assert "border-radius: 0;" in table
        assert "background: transparent;" in table

        main = _css("replay.css")
        assert ".app-main > .rp-filter-card," in main
        assert ".app-main > #replay-queue-card," in main
        assert "transform: none;" in _block(
            main,
            ".app-main > .rp-filter-card,\n.app-main > #replay-queue-card,\n"
            ".app-main > .rp-filter-card:hover,\n.app-main > #replay-queue-card:hover",
        )

    def test_table_uses_theme_tokens_and_neutralizes_striped_rows(self):
        css = _css("replay.css")
        assert (
            "#replay-queue-table.table-striped > tbody > tr:nth-of-type(odd) > *" in css
        )
        assert "color-mix(in srgb, var(--app-bg-card-header) 45%, transparent)" in css
        assert "color-mix(in srgb, var(--app-primary) 7%, var(--app-bg-card))" in css
        assert "#replay-queue-table .records-table-actions .btn-action {" in css
        assert "border-radius: var(--app-radius-xs);" in _block(
            css, "#replay-queue-table .records-table-actions .btn-action"
        )
        assert "background: transparent;" in _block(
            css, "#replay-queue-table tbody tr:has(.rp-state-cell) td"
        )

    def test_mobile_layout_is_compact_and_responsive(self):
        mobile = _media_block(_css("replay.css"), "(max-width: 991.98px)")
        assert "#replay-queue-table thead {\n        display: none;" in mobile
        assert "#replay-queue-table tbody {" in mobile
        assert "display: grid;" in _block(mobile, "#replay-queue-table tbody tr")
        assert "#replay-queue-table tbody td.rp-col-reason" in mobile
        assert "#replay-queue-card > .card-body" in mobile

    def test_template_preserves_queue_hooks(self):
        html = _template("bangumi_replay.html")
        for needle in (
            'id="replay-queue-card"',
            'id="replay-feedback"',
            'id="replay-queue-table-wrap"',
            'id="replay-queue-table"',
            'onclick="clearReplayFilters()"',
        ):
            assert needle in html, needle
        assert 'onclick="loadQueue(1)"' not in html
        assert "应用筛选" not in html
        js = (_REPO_ROOT / "static/js/bangumi_replay.js").read_text(encoding="utf-8")
        assert "statusFilter.addEventListener('change'" in js
        assert html.count('scope="col"') == 6

    def test_result_bar_removed_from_queue_card(self):
        html = _template("bangumi_replay.html")
        assert 'id="replay-result-count"' not in html
        assert "rp-result-bar" not in html

        css = _css("replay.css")
        assert ".rp-result-bar" not in css
        assert ".rp-result-count" not in css

        js = (_REPO_ROOT / "static/js/bangumi_replay.js").read_text(encoding="utf-8")
        assert "replay-result-count" not in js

    def test_filter_controls_and_actions_are_grouped_compactly(self):
        css = _css("replay.css")
        body = _block(css, ".rp-filter-card > .card-body")
        assert "padding-top: var(--app-space-3);" in body
        assert "padding-bottom: var(--app-space-3);" in body
        control = _block(css, ".rp-filter-control")
        assert "flex: 0 1 11rem;" in control
        actions = _block(css, ".rp-filter-actions")
        assert "margin-left: auto;" not in actions

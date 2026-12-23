"""映射管理页（/mappings）列表与共享页头的前端回归测试。

覆盖：移除列表提示与表头、扁平行列表布局、共享页头对齐样式；
保持列表交互契约（表格 / 操作列 / 脚本锚点）不变。
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MAPPINGS_TEMPLATE = _REPO_ROOT / "templates" / "mappings.html"
_MAPPINGS_CSS = _REPO_ROOT / "static" / "css" / "mappings.css"
_MAPPINGS_JS = _REPO_ROOT / "static" / "js" / "mappings.js"
_BASE_TEMPLATE = _REPO_ROOT / "templates" / "base.html"
_COMPONENTS_CSS = _REPO_ROOT / "static" / "css" / "components.css"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _css(path: Path) -> str:
    return re.sub(r"/\*.*?\*/", "", _read(path), flags=re.S)


def _rules(css: str, selector: str) -> list[str]:
    pattern = re.compile(r"(?:^|\})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", re.S)
    return pattern.findall(css)


def _rule(css: str, selector: str) -> str:
    bodies = _rules(css, selector)
    assert bodies, f"missing CSS rule for {selector}"
    return bodies[0]


class TestMappingsTemplateCleanup:
    def test_list_hint_removed_from_template_and_css(self):
        html = _read(_MAPPINGS_TEMPLATE)
        for needle in (
            "mapping-list-hint",
            "来源名称命中后",
            "类型与季度范围显示在下一行",
        ):
            assert needle not in html, needle
        assert ".mapping-list-hint" not in _css(_MAPPINGS_CSS)

    def test_mapping_relation_column_header_removed(self):
        html = _read(_MAPPINGS_TEMPLATE)
        assert ">映射关系<" not in html
        assert "mapping-actions-head" not in html

        table_start = html.index('id="mappings-table"')
        table_end = html.index("</table>", table_start)
        table_html = html[table_start:table_end]
        assert "<thead" not in table_html
        assert "<th" not in table_html

        css = _css(_MAPPINGS_CSS)
        assert "#mappings-table thead" not in css
        assert "mapping-actions-head" not in css

    def test_dynamic_rows_keep_main_and_actions_columns(self):
        js = _read(_MAPPINGS_JS)
        # 精确映射与正则规则两类行都渲染两列：主信息 + 操作
        assert js.count('class="mapping-main-cell"') == 2
        assert js.count('class="mapping-actions-cell"') == 2

    def test_target_link_has_no_external_icon(self):
        """目标链接本身就是可点击胶囊，不再额外挂新窗口小图标。"""
        js = _read(_MAPPINGS_JS)
        assert "bi-box-arrow-up-right" not in js
        assert 'class="mapping-target-link"' in js
        assert 'target="_blank"' in js
        assert 'rel="noopener"' in js
        assert 'aria-label="打开 Bangumi 条目' in js

        css = _css(_MAPPINGS_CSS)
        assert ".mapping-target-link > .bi" not in css
        assert ".mapping-target-link:hover > .bi" not in css

    def test_list_contract_ids_preserved(self):
        html = _read(_MAPPINGS_TEMPLATE)
        for element_id in (
            "add-mapping-btn",
            "mappings-count",
            "mappings-status",
            "mappings-table-wrap",
            "mappings-table",
            "empty-state",
            "deleteModal",
            "importModal",
            "import-text",
            "test-regex-input",
            "test-title-input",
            "test-result",
        ):
            assert f'id="{element_id}"' in html, element_id
        assert 'aria-label="自定义映射列表"' in html


class TestMappingsLayoutStyles:
    def test_rows_are_flat_list_not_nested_cards(self):
        css = _css(_MAPPINGS_CSS)
        table = _rule(css, "#mappings-table")
        assert "border-collapse: collapse;" in table
        assert "border-spacing" not in css

        cell = _rule(css, "#mappings-table tbody td")
        assert "background: transparent;" in cell
        assert "border-bottom: 1px solid var(--app-divider);" in cell
        assert "border-radius" not in cell

        # 不再给每行首尾 td 画独立卡片边框 / 圆角
        assert "#mappings-table tbody td:first-child" not in css
        assert not _rules(css, "#mappings-table tbody td:last-child")
        assert "box-shadow" not in _rule(css, "#mappings-table tbody tr.mapping-row")

    def test_source_target_columns_align_and_actions_stay_right(self):
        css = _css(_MAPPINGS_CSS)
        pair = _rule(css, ".mapping-pair")
        assert "display: grid;" in pair
        assert (
            "grid-template-columns: minmax(0, max-content) auto minmax(0, max-content);"
            in pair
        )
        assert "justify-content: start;" in pair
        assert "align-items: center;" in pair

        actions = _rule(css, ".mapping-actions-cell")
        assert "width: 1%;" in actions
        assert "text-align: right;" in actions

        actions_cell = _rule(css, "#mappings-table tbody td.mapping-actions-cell")
        assert "padding-left: var(--app-space-4);" in actions_cell

    def test_card_body_padding_and_mobile_stack(self):
        css = _css(_MAPPINGS_CSS)
        body = _rule(css, ".mapping-list-card > .card-body")
        assert (
            "padding: var(--app-space-2) var(--app-space-5) var(--app-space-3);" in body
        )

        mobile_match = re.search(
            r"@media \(max-width: 991\.98px\) \{(.*?)\n\}\n\n@media \(max-width: 767\.98px\)",
            css,
            re.S,
        )
        assert mobile_match, "missing mobile layout block"
        mobile = mobile_match.group(1)
        assert (
            ".mapping-pair {\n        grid-template-columns: minmax(0, 1fr);" in mobile
        )
        assert "transform: rotate(90deg);" in mobile
        assert ".mapping-actions-cell {\n        width: 100%;" in mobile

    def test_rows_are_compact_single_line(self):
        """行内来源 / 目标 / 操作排成一行，压紧上下留白，避免行高膨胀。"""
        css = _css(_MAPPINGS_CSS)
        cell = _rule(css, "#mappings-table tbody td")
        assert "padding: 0.75rem 0;" in cell

        name = _rule(css, ".mapping-source-name")
        assert "white-space: nowrap;" in name
        assert "text-overflow: ellipsis;" in name

        link = _rule(css, ".mapping-target-link")
        assert "white-space: nowrap;" in link
        assert "padding: 0.125rem 0.625rem;" in link

        arrow = _rule(css, ".mapping-arrow")
        assert "width: 1.25rem;" in arrow
        assert "height: 1.25rem;" in arrow

        side = _rule(css, ".mapping-row-side")
        assert "flex-wrap: nowrap;" in side

        mobile_match = re.search(
            r"@media \(max-width: 991\.98px\) \{(.*?)\n\}\n\n@media \(max-width: 767\.98px\)",
            css,
            re.S,
        )
        assert mobile_match, "missing mobile layout block"
        mobile = mobile_match.group(1)
        assert (
            ".mapping-source-name,\n    #mappings-table .mapping-pattern {\n        white-space: normal;"
            in mobile
        )
        assert ".mapping-row-side {\n        flex-wrap: wrap;" in mobile

    def test_styles_use_theme_tokens_without_hardcoded_colors(self):
        css = _css(_MAPPINGS_CSS)
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
        assert "var(--app-divider)" in css
        assert "var(--app-state-hover)" in css


class TestSharedPageHeader:
    def test_base_header_uses_shared_class(self):
        base = _read(_BASE_TEMPLATE)
        assert base.count("app-page-header") == 1
        assert (
            'class="d-flex justify-content-between flex-wrap flex-md-nowrap '
            'align-items-center pt-4 pb-3 mb-4 app-page-header"' in base
        )
        # 垂直对齐交给共享样式，工具栏不再保留会顶偏中线的 mb-2
        assert "btn-toolbar mb-2" not in base

    def test_shared_header_aligns_title_and_actions_for_all_pages(self):
        css = _css(_COMPONENTS_CSS)
        header = _rule(css, ".app-page-header")
        assert "display: flex;" in header
        assert "align-items: center;" in header
        assert "justify-content: space-between;" in header
        assert "padding-left: var(--app-space-5);" in header
        assert "padding-right: var(--app-space-5);" in header

        title = _rule(css, ".app-page-header > .app-page-title")
        assert "margin-bottom: 0;" in title

        toolbar = _rule(css, ".app-page-header > .btn-toolbar")
        assert "display: flex;" in toolbar
        assert "align-items: center;" in toolbar
        assert "justify-content: flex-end;" in toolbar
        assert "margin-bottom: 0;" in toolbar
        assert "margin-left: auto;" in toolbar

        mobile = re.search(
            r"@media \(max-width: 991\.98px\) \{\s*"
            r"\.app-page-header \{([^}]*)\}",
            css,
            re.S,
        )
        assert mobile, "missing mobile page header gutter rule"
        assert "padding-left: var(--app-space-4);" in mobile.group(1)
        assert "padding-right: var(--app-space-4);" in mobile.group(1)

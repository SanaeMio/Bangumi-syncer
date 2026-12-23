"""候选确认页 UI 回归：即时筛选、结果卡 chips、下拉与按钮同高、表格对齐同步记录。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_NODE = shutil.which("node")
requires_node = pytest.mark.skipif(
    _NODE is None, reason="需要 node 运行 pending_candidates.js 行为测试"
)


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
        assert 'onclick="applyPendingFilters()"' in filter_section
        assert "应用筛选" in filter_section
        assert 'onclick="clearPendingFilters()"' in filter_section
        assert 'id="pending-candidates-table"' not in filter_section
        assert 'id="pending-candidates-table"' in list_section
        assert 'id="pending-candidates-status"' in list_section
        assert 'id="candidates-active-filters"' in list_section
        assert 'id="candidateDetailModal"' in html
        assert "app-live-filter" in filter_section
        assert "app-inline-filter" in filter_section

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
        assert 'class="form-label"' not in filter_section
        assert 'for="filter-status"' in filter_section
        assert "visually-hidden" in filter_section
        assert "app-filter-control" not in filter_section
        assert "app-inline-filter" in filter_section
        assert "app-live-filter__actions" in filter_section
        row = filter_section.split('class="app-filter-row"', 1)[1]
        assert 'id="filter-status"' in row
        assert 'onclick="loadPendingCandidates(1)"' not in row
        assert "clearPendingFilters()" in row
        js = (_REPO_ROOT / "static/js/pending_candidates.js").read_text(
            encoding="utf-8"
        )
        assert "AppFilter.create" in js
        assert "_pendingFilter.onControlChange()" in js
        assert "_pendingFilter.commitDraft()" in js

    def test_template_preserves_dom_hooks(self):
        html = _template("pending_candidates.html")
        for needle in (
            'id="candidates-filter-card"',
            'id="candidates-list-card"',
            'id="filter-status"',
            'onclick="clearPendingFilters()"',
            'onclick="applyPendingFilters()"',
            'onclick="cancelPendingFilterSheet()"',
            'onclick="loadPendingCandidates()"',
            'id="candidates-active-filters"',
            'id="candidates-sheet-open"',
            'id="candidates-filter-apply"',
            'id="candidates-filter-backdrop"',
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
        shared = _css("components.css")
        assert "body.app-filters-open .app-live-filter" in shared
        assert ".app-live-filter__footer" in shared
        assert ".app-live-filter__sheet-trigger" in shared
        assert ".app-live-filter__footer {\n    display: none;" in shared
        assert ".app-active-chip" in shared
        assert ".pc-filter-row" not in _css("pending-candidates.css")
        assert ".pc-filter-actions" not in _css("pending-candidates.css")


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
        marker = ".log-filters__body .app-select,\n    .app-filter-actions .btn,"
        head = "@media (max-width: 991.98px) {"
        start = css.rfind(head, 0, css.index(marker)) + len(head)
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


_NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const results = {};

function makeClassList() {
  const set = new Set();
  return {
    add: (...names) => names.forEach((n) => set.add(n)),
    remove: (...names) => names.forEach((n) => set.delete(n)),
    toggle: (name, force) => {
      if (force === undefined) {
        if (set.has(name)) set.delete(name); else set.add(name);
      } else if (force) {
        set.add(name);
      } else {
        set.delete(name);
      }
    },
    contains: (name) => set.has(name),
  };
}

function makeSelect(value, options) {
  return {
    value,
    options: options.map(([v, t]) => ({ value: v, textContent: t })),
    addEventListener: () => {},
  };
}

const sandbox = {
  console, JSON, Math, Number, String, Array, Object, Date, Map, Promise, RegExp,
  Error, isFinite, isNaN, encodeURIComponent, URLSearchParams,
  APP_TABLE_PAGE_SIZE: 20,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  document: {
    addEventListener: () => {},
    getElementById: (id) => sandbox.__els[id] || null,
    querySelector: () => null,
    querySelectorAll: () => [],
    body: { classList: makeClassList(), contains: () => false },
  },
  escapeHtml: (value) => String(value == null ? '' : value),
  clearFilters: (items) => {
    items.forEach((item) => {
      const id = typeof item === 'string' ? item : item.id;
      const value = typeof item === 'string' ? '' : (item.value || '');
      if (sandbox.__els[id]) sandbox.__els[id].value = value;
    });
  },
  showLoading: () => {},
  bindAppTableMobileRowClick: () => {},
  apiFetch: async () => ({ status: 'success', data: { records: [], total: 0 } }),
  renderAppPagination: () => {},
  replayAppTableAnimation: () => {},
  applyAppTableRowEnter: () => {},
  formatDate: (v) => String(v),
  __els: {},
};

sandbox.window = sandbox;
sandbox.__els['filter-status'] = makeSelect('pending', [
  ['', '全部状态'], ['pending', '待确认'], ['confirmed', '已确认'], ['rejected', '已忽略'],
]);
sandbox.__els['candidates-sheet-count'] = { textContent: '0', classList: makeClassList() };
sandbox.__els['candidates-sheet-open'] = { setAttribute: () => {} };
sandbox.__els['candidates-active-filters'] = { innerHTML: '', classList: makeClassList() };

const ctx = vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(process.env.JS_DIR + '/app-filter.js', 'utf8'),
  ctx,
  { filename: 'app-filter.js' },
);
vm.runInContext(
  fs.readFileSync(process.env.JS_DIR + '/pending_candidates.js', 'utf8'),
  ctx,
  { filename: 'pending_candidates.js' },
);

(async () => {
__BODY__
  console.log('__RESULT__' + JSON.stringify(results));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
"""


def _run_candidates_node(tmp_path: Path, body: str) -> dict:
    assert _NODE is not None
    script = tmp_path / "candidates_filter_harness.js"
    script.write_text(_NODE_HARNESS.replace("__BODY__", body), encoding="utf-8")
    env = os.environ.copy()
    env["JS_DIR"] = str(_REPO_ROOT / "static/js")
    proc = subprocess.run(
        [_NODE, str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    marker = "__RESULT__"
    line = next(
        (item for item in proc.stdout.splitlines() if item.startswith(marker)), None
    )
    assert line is not None, proc.stdout
    return json.loads(line[len(marker) :])


@requires_node
def test_filters_apply_immediately_on_desktop_and_wait_on_mobile(tmp_path):
    """桌面改下拉立刻带 status 重载并渲染 chips；手机只改草稿，点应用才提交。"""
    body = r"""
    const loads = [];
    sandbox.loadPendingCandidates = (page) => { loads.push(page == null ? 0 : page); };
    let mobile = false;
    sandbox.window.matchMedia = () => ({ matches: mobile, addEventListener: () => {} });

    sandbox.updatePendingFilterUI();
    results.initialChips = sandbox.__els['candidates-active-filters'].innerHTML;
    results.initialCommitted = Object.assign({}, sandbox._pendingCommitted);

    sandbox.__els['filter-status'].value = 'confirmed';
    sandbox.onPendingFilterControlChange();
    results.afterDesktop = Object.assign({}, sandbox._pendingCommitted);
    results.desktopLoads = loads.slice();
    results.chips = sandbox.__els['candidates-active-filters'].innerHTML;

    mobile = true;
    loads.length = 0;
    sandbox.__els['filter-status'].value = 'rejected';
    sandbox.onPendingFilterControlChange();
    results.mobileLoads = loads.slice();
    results.mobileCommitted = Object.assign({}, sandbox._pendingCommitted);
    sandbox.applyPendingFilters();
    results.afterApply = Object.assign({}, sandbox._pendingCommitted);
    results.applyLoads = loads.slice();

    mobile = false;
    sandbox.clearPendingFilters();
    results.afterReset = Object.assign({}, sandbox._pendingCommitted);
    results.resetSelect = sandbox.__els['filter-status'].value;
    results.resetChips = sandbox.__els['candidates-active-filters'].innerHTML;
    """
    data = _run_candidates_node(tmp_path, body)
    assert data["initialCommitted"] == {"status": "pending"}
    assert "状态：待确认" in data["initialChips"]
    assert data["afterDesktop"] == {"status": "confirmed"}
    assert data["desktopLoads"] == [1]
    assert "状态：已确认" in data["chips"]
    assert data["mobileLoads"] == []
    assert data["mobileCommitted"] == {"status": "confirmed"}
    assert data["afterApply"] == {"status": "rejected"}
    assert data["applyLoads"] == [1]
    assert data["afterReset"] == {"status": "pending"}
    assert data["resetSelect"] == "pending"
    assert "状态：待确认" in data["resetChips"]

"""待同步队列页 UI 回归：下拉只保留单个箭头、队列表格与卡片视觉统一。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_NODE = shutil.which("node")
requires_node = pytest.mark.skipif(
    _NODE is None, reason="需要 node 运行 bangumi_replay.js 行为测试"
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


class TestReplaySelectCaret:
    def test_filter_select_uses_single_app_select_caret(self):
        html = _template("bangumi_replay.html")
        assert "rp-filter-control__caret" not in html
        assert "app-inline-filter__caret" not in html
        assert 'id="filter-status"' in html
        assert '<i class="bi bi-chevron-down' not in html

        css = _css("replay.css")
        shared = _css("components.css")
        assert ".rp-filter-control__caret" not in css
        assert ".app-inline-filter__caret" not in shared
        block = _block(shared, ".app-inline-filter .app-select")
        assert "border-radius: var(--app-radius-pill);" in block
        assert "padding: 0.25rem 0.65rem 0.25rem 1.85rem;" in block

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
        shared = _css("components.css")
        assert "body.app-filters-open .app-live-filter" in shared
        assert ".app-live-filter__footer" in shared
        assert ".app-live-filter__sheet-trigger" in shared

    def test_template_preserves_queue_hooks(self):
        html = _template("bangumi_replay.html")
        for needle in (
            'id="replay-queue-card"',
            'id="replay-feedback"',
            'id="replay-queue-table-wrap"',
            'id="replay-queue-table"',
            'onclick="clearReplayFilters()"',
            'onclick="applyReplayFilters()"',
            'onclick="cancelReplayFilterSheet()"',
            'id="replay-filter-apply"',
            'id="replay-sheet-open"',
            'id="replay-active-filters"',
            'id="replay-filter-backdrop"',
        ):
            assert needle in html, needle
        assert 'onclick="loadQueue(1)"' not in html
        js = (_REPO_ROOT / "static/js/bangumi_replay.js").read_text(encoding="utf-8")
        assert "function onReplayFilterControlChange()" in js
        assert "_replayFilter.onControlChange()" in js
        assert "_replayFilter.commitDraft()" in js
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
        shared = _css("components.css")
        body = _block(shared, ".app-live-filter > .card-body")
        assert "padding-top: var(--app-space-4);" in body
        assert "padding-bottom: var(--app-space-4);" in body
        control = _block(shared, ".app-inline-filter")
        assert "display: inline-flex;" in control
        actions = _block(shared, ".app-live-filter__actions")
        assert "margin-left: auto;" in actions
        assert ".app-live-filter__footer {\n    display: none;" in shared
        assert ".app-live-filter__sheet-trigger {\n    display: none;" in shared
        assert ".app-active-chip" in shared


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
  clearFilters: (ids) => {
    ids.forEach((id) => { if (sandbox.__els[id]) sandbox.__els[id].value = ''; });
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
sandbox.__els['filter-status'] = makeSelect('', [
  ['', '全部状态'], ['pending', '待补发'], ['synced', '已同步'], ['abandoned', '已放弃'],
]);
sandbox.__els['replay-sheet-count'] = { textContent: '0', classList: makeClassList() };
sandbox.__els['replay-sheet-open'] = { setAttribute: () => {} };
sandbox.__els['replay-active-filters'] = { innerHTML: '', classList: makeClassList() };

const ctx = vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(process.env.JS_DIR + '/app-filter.js', 'utf8'),
  ctx,
  { filename: 'app-filter.js' },
);
vm.runInContext(
  fs.readFileSync(process.env.JS_DIR + '/bangumi_replay.js', 'utf8'),
  ctx,
  { filename: 'bangumi_replay.js' },
);

(async () => {
__BODY__
  console.log('__RESULT__' + JSON.stringify(results));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
"""


def _run_replay_node(tmp_path: Path, body: str) -> dict:
    assert _NODE is not None
    script = tmp_path / "replay_filter_harness.js"
    script.write_text(_NODE_HARNESS.replace("__BODY__", body), encoding="utf-8")
    env = os.environ.copy()
    env["JS_DIR"] = str(_REPO_ROOT / "static" / "js")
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
    """桌面改下拉立刻带 status 重载；手机只改草稿，点应用才提交。"""
    body = r"""
    const loads = [];
    sandbox.loadQueue = (page) => { loads.push(page == null ? 0 : page); };
    let mobile = false;
    sandbox.window.matchMedia = () => ({ matches: mobile, addEventListener: () => {} });

    sandbox.__els['filter-status'].value = 'pending';
    sandbox.onReplayFilterControlChange();
    results.afterDesktop = Object.assign({}, sandbox._replayCommitted);
    results.desktopLoads = loads.slice();
    results.chips = sandbox.__els['replay-active-filters'].innerHTML;

    mobile = true;
    loads.length = 0;
    sandbox.__els['filter-status'].value = 'synced';
    sandbox.onReplayFilterControlChange();
    results.mobileLoads = loads.slice();
    results.mobileCommitted = Object.assign({}, sandbox._replayCommitted);
    sandbox.applyReplayFilters();
    results.afterApply = Object.assign({}, sandbox._replayCommitted);
    results.applyLoads = loads.slice();

    mobile = false;
    sandbox.clearReplayFilters();
    results.afterReset = Object.assign({}, sandbox._replayCommitted);
    results.resetSelect = sandbox.__els['filter-status'].value;
    """
    data = _run_replay_node(tmp_path, body)
    assert data["afterDesktop"] == {"status": "pending"}
    assert data["desktopLoads"] == [1]
    assert "状态：待补发" in data["chips"]
    assert data["mobileLoads"] == []
    assert data["mobileCommitted"] == {"status": "pending"}
    assert data["afterApply"] == {"status": "synced"}
    assert data["applyLoads"] == [1]
    assert data["afterReset"] == {"status": ""}
    assert data["resetSelect"] == ""

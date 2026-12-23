"""运行观测页（/agent-runs）精修回归测试。

静态契约（始终运行）：模板结构、脚本依赖、样式作用域与响应式规则。
交互契约（本机有 node 时运行；缺失则跳过）：状态语义（进行中不误报失败）、
时间线默认展开首个失败步骤与展开状态恢复、展开/滚动/原始载荷持久化、复制反馈。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _REPO_ROOT / "templates" / "agent_runs.html"
_CSS = _REPO_ROOT / "static" / "css" / "agent-runs.css"
_AGENT_JS = _REPO_ROOT / "static" / "js" / "agent_runs.js"
_STEPS_JS = _REPO_ROOT / "static" / "js" / "agent-run-steps.js"
_NODE = shutil.which("node")
requires_node = pytest.mark.skipif(
    _NODE is None, reason="需要 node 运行 agent_runs.js 行为测试"
)

_NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const calls = { alerts: [], timers: [] };
const stored = {};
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

const sandbox = {
  console, JSON, Math, Number, String, Array, Object, Date, Map, Promise, RegExp,
  Error, isFinite, isNaN, encodeURIComponent, URLSearchParams,
  setTimeout: (fn) => { calls.timers.push(fn); return calls.timers.length; },
  clearTimeout: () => {},
  navigator: { clipboard: { writeText: async () => {} } },
  document: {
    addEventListener: () => {},
    getElementById: (id) => sandbox.__els[id] || null,
    querySelector: () => null,
    querySelectorAll: (sel) => sandbox.__queryAll[sel] || [],
    createElement: () => ({
      style: {}, setAttribute: () => {}, focus: () => {}, select: () => {},
    }),
    body: { appendChild: () => {}, removeChild: () => {}, classList: makeClassList(), contains: () => false },
    execCommand: () => true,
  },
  escapeHtml: (value) => String(value == null ? '' : value).replace(
    /[&<>"']/g,
    (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]),
  ),
  showAlert: (...args) => calls.alerts.push(args),
  apiFetch: async () => ({}),
  setAppTableLoading: () => {},
  replayAppTableAnimation: () => {},
  renderAppPagination: () => {},
  showModal: () => {},
  clearFilters: () => {},
  __els: {},
  __queryAll: {},
  __calls: calls,
  __stored: stored,
  __makeClassList: makeClassList,
};
sandbox.window = sandbox;
sandbox.sessionStorage = {
  getItem: (key) => (Object.prototype.hasOwnProperty.call(stored, key) ? stored[key] : null),
  setItem: (key, value) => { stored[key] = String(value); },
  removeItem: (key) => { delete stored[key]; },
};
sandbox.window.sessionStorage = sandbox.sessionStorage;

const ctx = vm.createContext(sandbox);
const load = (name) => vm.runInContext(
  fs.readFileSync(process.env.JS_DIR + '/' + name, 'utf8'),
  ctx,
  { filename: name },
);
load('app-filter.js');
load('agent_runs.js');
load('agent-run-steps.js');

(async () => {
__BODY__
  console.log('__RESULT__' + JSON.stringify({ calls, results, stored }));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
"""


def _run_node(tmp_path: Path, body: str) -> dict:
    """在最小 DOM 沙箱中加载两个页面脚本，执行断言脚本并取回结果。"""
    assert _NODE is not None
    script = tmp_path / "agent_runs_harness.js"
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


def _template() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def _css_text() -> str:
    return _CSS.read_text(encoding="utf-8")


def _shared_css() -> str:
    return (_REPO_ROOT / "static" / "css" / "components.css").read_text(
        encoding="utf-8"
    )


def _js_text() -> str:
    return _AGENT_JS.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 模板结构
# ---------------------------------------------------------------------------


def test_template_uses_page_css_and_external_defer_scripts():
    html = _template()
    assert html.startswith('{% extends "base.html" %}')
    assert "{% block page_css %}" in html
    css_block = html.split("{% block page_css %}", 1)[1].split("{% endblock %}", 1)[0]
    assert "/static/css/agent-runs.css" in css_block
    assert "| static_v" in css_block

    # 无内联脚本；三个依赖脚本各出现一次且全部 defer、顺序正确
    assert "<script>" not in html
    names = ("app-filter.js", "table-utils.js", "agent-run-steps.js", "agent_runs.js")
    positions = []
    for name in names:
        tags = re.findall(r"<script\b[^>]*" + re.escape(name) + r"[^>]*>", html)
        assert len(tags) == 1, name
        assert "defer" in tags[0], name
        positions.append(html.index(name))
    assert positions == sorted(positions)


def test_template_keeps_compatible_ids_and_layered_columns():
    html = _template()
    for marker in (
        'id="agent-runs-table"',
        'id="agent-runs-table-wrap"',
        'id="agent-runs-status"',
        'id="agentRunDetailModal"',
        'id="agent-run-detail-id"',
        'id="agent-run-detail-content"',
        'id="filter-status"',
        'id="filter-task-type"',
        'id="filter-days"',
        'id="agent-runs-filter-card"',
        'id="agent-runs-active-filters"',
        'id="agent-runs-sheet-open"',
        'id="agent-runs-filter-apply"',
        'id="agent-runs-filter-backdrop"',
    ):
        assert marker in html, marker
    # 空状态 / 分页 / loading 仍走公共宏，保持既有渲染 id
    assert "empty_state('agent-runs-empty'" in html
    assert "pagination()" in html
    assert "loading_state()" in html
    # 模板内 id 唯一
    ids = re.findall(r'id="([^"]+)"', html)
    assert len(ids) == len(set(ids))

    thead = html.split("<thead>", 1)[1].split("</thead>", 1)[0]
    headers = re.findall(r"<th[^>]*>\s*(.*?)\s*</th>", thead, re.S)
    assert headers == ["运行对象", "结果", "开始时间", "耗时", "尝试", "Tokens"]

    filter_block = html.split('id="filter-status"', 1)[0]
    status_block = html.split('id="filter-status"', 1)[1].split("</select>", 1)[0]
    assert filter_block  # 筛选卡片内
    for status in ("pending", "processing", "succeeded", "failed", "cancelled"):
        assert f'value="{status}"' in status_block, status


def test_filter_and_list_are_separate_cards():
    """筛选条件与运行列表拆成两张独立卡片：筛选控件只在筛选卡，表格/空态只在列表卡。"""
    html = _template()
    filter_start = html.index('id="agent-runs-filter-card"')
    list_start = html.index('id="agent-runs-list-card"')
    assert filter_start < list_start
    filter_block = html[filter_start:list_start]
    assert 'id="filter-status"' in filter_block
    assert 'id="filter-task-type"' in filter_block
    assert 'id="filter-days"' in filter_block
    assert 'id="agent-runs-filter-apply"' in filter_block
    assert 'id="agent-runs-table"' not in filter_block
    list_block = html[list_start:]
    assert 'id="agent-runs-table"' in list_block
    assert "empty_state('agent-runs-empty'" in list_block
    assert 'id="filter-status"' not in list_block
    assert 'id="agent-runs-active-filters"' in list_block
    # 列表卡正文不留白，表格直接铺满卡片；筛选卡与列表卡各自独立
    css = _css_text()
    body = css.split(".ar-list-card > .card-body {", 1)[1].split("}", 1)[0]
    assert "padding: 0;" in body
    assert ".ar-filter-card" in css and ".ar-list-card" in css
    assert ".app-live-filter__footer {\n    display: none;" in _shared_css()


def test_template_actions_and_detail_modal_contract():
    html = _template()
    for handler in (
        'onclick="applyAgentRunFilters()"',
        'onclick="clearAgentRunFilters()"',
        'onclick="refreshAgentRuns()"',
        'onclick="cancelAgentRunFilterSheet()"',
    ):
        assert handler in html, handler
    assert "modal-dialog modal-xl modal-dialog-scrollable" in html
    assert 'aria-labelledby="agentRunDetailModalLabel"' in html
    assert 'id="agentRunDetailModalLabel"' in html
    # 详情打开时页头刷新按钮被遮挡：弹窗头部提供同一刷新入口（保留展开/滚动）
    assert 'id="agent-run-detail-refresh"' in html
    modal_header = html.split('id="agentRunDetailModalLabel"', 1)[1].split("</div>", 1)[
        0
    ]
    assert "refreshAgentRuns()" in html.split('id="agent-run-detail-refresh"', 1)[1]
    assert modal_header  # 按钮位于弹窗标题行内
    # 桌面用内联胶囊筛选；可见标签收进 visually-hidden，应用按钮仅给手机面板
    assert html.count("form-select") >= 3
    assert html.count("visually-hidden") >= 3
    assert 'id="agent-runs-sheet-open"' in html
    js = _js_text()
    assert "function onAgentRunFilterControlChange()" in js
    assert "_agentRunsFilter.onControlChange()" in js
    assert "_agentRunsFilter.commitDraft()" in js


def test_row_order_matches_plan_and_mobile_meta_retains_details():
    js = _js_text()
    order = [
        "ar-col-object",
        "ar-col-result",
        "ar-col-start",
        "ar-col-duration",
        "ar-col-attempts",
        "ar-col-tokens",
    ]
    positions = [js.index(token) for token in order]
    assert positions == sorted(positions)
    # 移动端隐藏列后，运行对象格内仍给出开始 / 耗时 / 尝试 / Tokens
    meta = js.split("ar-row-meta", 1)[1].split("</div>", 1)[0]
    for fact in ("创建", "开始", "耗时", "尝试", "Tokens"):
        assert fact in meta, fact


def test_js_referenced_ids_exist_in_template_or_are_generated_by_js():
    html = _template()
    js = _js_text()
    template_ids = set(re.findall(r'id="([^"]+)"', html))
    dynamic_ids = set(re.findall(r'id="([^"]+)"', js))
    # 空状态 id 由公共宏按参数生成
    dynamic_ids.add("agent-runs-empty")
    referenced = set(re.findall(r"getElementById\('([^']+)'\)", js))
    missing = referenced - template_ids - dynamic_ids
    assert not missing, missing


# ---------------------------------------------------------------------------
# 样式契约
# ---------------------------------------------------------------------------


def _css_rule_selectors(css: str) -> list[str]:
    """粗略提取规则选择器（递归进入 @media 等分组 at-rule，跳过 @keyframes 帧块）。"""
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    selectors: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        brace = text.find("{", i)
        if brace == -1:
            break
        header = text[i:brace].strip()
        depth = 1
        j = brace + 1
        while j < n and depth:
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
            j += 1
        if header.startswith("@"):
            if header.startswith(("@media", "@supports", "@layer")):
                selectors.extend(_css_rule_selectors(text[brace + 1 : j - 1]))
        elif header:
            selectors.append(header)
        i = j
    return selectors


def test_css_file_is_scoped_to_agent_runs_page():
    css = _css_text()
    assert "@import" not in css
    assert "url(http" not in css
    selectors = _css_rule_selectors(css)
    assert selectors
    for header in selectors:
        for selector in header.split(","):
            sel = selector.strip()
            assert sel
            if "[aria-expanded" in sel:
                assert ".ar-" in sel, sel
                continue
            assert any(
                token in sel for token in (".ar-", "#agent-run", "#agentRunDetailModal")
            ), sel
    # 只使用现有设计 token，不硬编码主题色
    assert "var(--app-" in css
    # 状态条颜色改为设计 token（--app-red / --app-orange / --app-green），不再依赖 Bootstrap 变量
    assert "var(--app-red)" in css
    assert "var(--app-orange)" in css
    assert "var(--app-green)" in css


def test_css_responsive_and_motion_rules():
    css = _css_text()
    mobile = css.split("@media (max-width: 1199.98px)", 1)[1].split(
        "@media (max-width: 575.98px)", 1
    )[0]
    for col in (
        ".ar-col-start",
        ".ar-col-duration",
        ".ar-col-attempts",
        ".ar-col-tokens",
    ):
        assert col in mobile
    assert "display: none;" in mobile
    assert ".ar-row-meta" in mobile and "display: flex;" in mobile
    # 长文本换行、原始载荷可滚动
    assert "overflow-wrap: anywhere;" in css
    assert "white-space: pre-wrap;" in css
    assert "overflow: auto;" in css
    reduced = css.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert "transition: none;" in reduced
    shared_mobile = _shared_css().split("@media (max-width: 991.98px)", 1)[-1]
    assert "body.app-filters-open .app-live-filter" in shared_mobile
    assert ".app-live-filter__footer" in shared_mobile
    assert ".app-live-filter__sheet-trigger" in shared_mobile


# ---------------------------------------------------------------------------
# 行为契约（node 沙箱）
# ---------------------------------------------------------------------------


@requires_node
def test_status_semantics_do_not_misreport_active_runs(tmp_path):
    body = r"""
    const failed = {
      run_id: 'run-fail', task_type: 'match', status: 'failed',
      stop_reason: 'llm_error', last_error: 'boom <script>alert(1)</script>',
      created_at: '2026-01-01T00:00:00', started_at: '2026-01-01T00:00:00',
      ended_at: '2026-01-01T00:00:02.5', attempts: 2, total_attempts: 3,
      total_tokens: 120, sync_record_id: 42, business_key: 'bgm:1',
    };
    const proc = {
      run_id: 'run-proc', task_type: 'match', status: 'processing',
      last_error: '历史错误：上一次超时', created_at: '2026-01-01T00:00:00',
      started_at: '2026-01-01T00:00:01', attempts: 1, total_attempts: 2,
      total_tokens: 5,
    };
    const ok = {
      run_id: 'run-ok', task_type: 'match', status: 'succeeded',
      stop_reason: 'submit_suggestion', created_at: '2026-01-01T00:00:00',
      started_at: '2026-01-01T00:00:00', ended_at: '2026-01-01T00:00:01.5',
      attempts: 1, total_attempts: 1, total_tokens: 80,
    };
    const pending = {
      run_id: 'run-pending', status: 'pending', created_at: '2026-01-01T00:00:00',
    };
    const longErr = {
      run_id: 'run-long', status: 'failed', stop_reason: 'error',
      last_error: 'E'.repeat(260), created_at: '2026-01-01T00:00:00',
    };

    results.rowFailed = sandbox._agentRunRowHtml(failed);
    results.rowProc = sandbox._agentRunRowHtml(proc);
    results.rowOk = sandbox._agentRunRowHtml(ok);
    results.summaryFailed = sandbox._agentRunSummaryHtml(failed);
    results.summaryProc = sandbox._agentRunSummaryHtml(proc);
    results.summaryOk = sandbox._agentRunSummaryHtml(ok);
    results.summaryPending = sandbox._agentRunSummaryHtml(pending);
    results.metaFailed = sandbox.renderAgentRunMeta(failed);
    results.metaProc = sandbox.renderAgentRunMeta(proc);
    results.metaOk = sandbox.renderAgentRunMeta(ok);
    results.metaLong = sandbox.renderAgentRunMeta(longErr);
    results.statusMeta = sandbox._AGENT_RUN_STATUS_META;
    results.isActive = {
      processing: sandbox._agentRunIsActiveStatus('processing'),
      pending: sandbox._agentRunIsActiveStatus('pending'),
      failed: sandbox._agentRunIsActiveStatus('failed'),
      succeeded: sandbox._agentRunIsActiveStatus('succeeded'),
    };

    const opened = [];
    sandbox.openAgentRunDetail = (id) => opened.push(id);
    const row = { dataset: { runId: 'run-key' } };
    const fire = (key, sameTarget) => {
      const event = {
        key,
        target: sameTarget ? row : {},
        currentTarget: row,
        prevented: false,
        preventDefault() { this.prevented = true; },
      };
      sandbox.agentRunRowKeydown(event);
      return event.prevented;
    };
    fire('Enter', true);
    results.spacePrevented = fire(' ', true);
    results.otherKeyPrevented = fire('a', true);
    fire('Enter', false);
    results.openedByKeyboard = opened;
    """
    data = _run_node(tmp_path, body)
    r = data["results"]

    # 状态映射
    meta = r["statusMeta"]
    assert meta["pending"]["label"] == "待处理"
    assert meta["processing"]["label"] == "运行中"
    assert meta["processing"]["badge"] == "bg-warning"
    assert meta["processing"]["tone"] == "warning"
    assert meta["succeeded"]["badge"] == "bg-success"
    assert meta["failed"]["badge"] == "bg-danger"
    assert meta["cancelled"]["label"] == "已取消"
    assert r["isActive"] == {
        "processing": True,
        "pending": True,
        "failed": False,
        "succeeded": False,
    }

    # 进行中 + 历史 last_error：只提示，不误报失败
    row_proc = r["rowProc"]
    assert "运行中" in row_proc and "bg-warning" in row_proc
    assert "正在执行，结果尚未写入" in row_proc
    assert "历史错误" in row_proc
    assert "ar-result-note--note" in row_proc
    assert "ar-result-note--error" not in row_proc
    assert "bg-danger" not in row_proc
    assert "失败" not in row_proc

    summary_proc = r["summaryProc"]
    assert "bg-warning" in summary_proc and "运行中" in summary_proc
    assert "正在执行，结果尚未写入" in summary_proc
    assert "失败" not in summary_proc

    meta_proc = r["metaProc"]
    assert "is-note" in meta_proc and "is-error" not in meta_proc
    assert 'role="note"' in meta_proc
    assert "历史错误（当前仍在运行，仅供参考）" in meta_proc
    assert "错误详情" not in meta_proc

    # 失败：错误详情、复制、转义
    row_failed = r["rowFailed"]
    assert "失败" in row_failed and "bg-danger" in row_failed
    assert "LLM 错误" in row_failed
    assert "ar-result-note--error" in row_failed
    assert "<script>" not in row_failed
    assert "&lt;script&gt;" in row_failed
    assert 'title="boom &lt;script&gt;alert(1)&lt;/script&gt;"' in row_failed

    summary_failed = r["summaryFailed"]
    # 结论行不重复状态词（徽标已经给出「失败」），只保留原因摘要
    assert "LLM 错误：boom" in summary_failed
    assert "失败 · LLM 错误" not in summary_failed
    assert "&lt;script&gt;" in summary_failed
    assert "bg-danger" in summary_failed

    meta_failed = r["metaFailed"]
    assert "is-error" in meta_failed and 'role="alert"' in meta_failed
    assert "错误详情" in meta_failed
    assert "&lt;script&gt;" in meta_failed
    assert "agent-run-error-toggle" not in meta_failed
    # 长错误提供展开/收起，并保留复制
    assert "agent-run-error-toggle" in r["metaLong"]
    assert "展开全文" in r["metaLong"]
    assert "copyAgentRunError" in r["metaLong"]

    # 成功：原因写进结论；无错误块；不重复「成功」前缀
    assert "提交建议" in r["summaryOk"]
    assert "成功 · 提交建议" not in r["summaryOk"]
    assert "bg-success" in r["summaryOk"]
    assert "失败" not in r["rowOk"]
    assert "ar-error-block" not in r["metaOk"]
    # 待处理：保留等待说明，但不重复徽标里的「待处理」
    assert "等待执行，尚未开始" in r["summaryPending"]
    assert "待处理 · 等待执行" not in r["summaryPending"]

    # 创建时间从桌面对象列下沉到移动端 meta，详情弹窗仍完整展示
    assert "ar-row-meta-created" in row_failed
    assert "创建" in row_failed
    assert "ar-run-created" not in row_failed

    # 行键盘可达性：Enter / 空格打开；其它键与冒泡事件忽略
    assert r["spacePrevented"] is True
    assert r["otherKeyPrevented"] is False
    assert r["openedByKeyboard"] == ["run-key", "run-key"]


@requires_node
def test_timeline_defaults_restore_and_legacy_rendering(tmp_path):
    body = r"""
    const steps = [
      {
        span_id: 's1', name: 'llm_chat', status: 'ok', model: 'm1', tokens: 50,
        latency_ms: 1200, iteration: 0, sequence: 1,
        started_at: '2026-01-01T00:00:00',
        display_json: { content: 'hello', stop_reason: 'submit_suggestion' },
        thinking: 'thought-1',
      },
      {
        span_id: 's2', name: 'tool_execute', status: 'ok', tool_name: 'search',
        latency_ms: 300, iteration: 0, sequence: 2,
        display_json: { content: 'tool-result', is_error: true },
      },
      {
        span_id: 's3', name: 'tool_execute', status: 'ok', tool_name: 'fetch',
        latency_ms: 250, iteration: 1, sequence: 1,
        display_json: { content: 'ok' },
      },
      {
        span_id: 's4', name: 'llm_chat', status: 'error', error: 'timeout <x>',
        model: 'm2', tokens: 10, latency_ms: 5000, iteration: 1, sequence: 2,
        display_json: { content: 'partial' },
      },
      {
        span_id: 's5', name: 'budget', status: 'ok', iteration: 1, sequence: 3,
        display_json: { budget_message: '预算剩余 1 次' },
      },
    ];
    results.defaultHtml = sandbox.renderAgentRunTimeline(steps, 'run-1');
    results.restoredHtml = sandbox.renderAgentRunTimeline(steps, 'run-1', {
      expandedMap: { s1: true, s2: false, s4: true },
    });
    results.collapsedHtml = sandbox.renderAgentRunTimeline(steps, 'run-1', {
      expandedMap: {},
    });
    results.copyText = sandbox.getAgentRunStepCopyText('run-1', 's1');
    results.legacyHtml = sandbox.renderAgentRunSteps(steps, 'run-1');
    results.badge = sandbox.renderAgentRunBadge('processing', null);
    results.legacyAlias = sandbox.window._loadAgentRunSteps === sandbox.loadAgentRunSteps;
    results.detailLoaderExported = typeof sandbox.loadAgentRunStepDetail === 'function';
    """
    data = _run_node(tmp_path, body)
    r = data["results"]

    def open_spans(html: str) -> dict[str, bool]:
        result = {}
        for match in re.finditer(r'<details class="ar-step-panel"([^>]*)>', html):
            attrs = match.group(1)
            span = re.search(r'data-span-id="([^"]+)"', attrs)
            assert span, attrs
            result[span.group(1)] = bool(re.search(r"\bopen\b", attrs))
        return result

    default_html = r["defaultHtml"]
    assert open_spans(default_html) == {
        "s1": False,
        "s2": True,
        "s3": False,
        "s4": False,
        "s5": False,
    }
    assert default_html.count("ar-step--error") == 2
    assert default_html.count("ar-step-node--error") == 2
    assert "bg-success" not in default_html
    assert default_html.count("bg-danger") == 2
    assert "LLM 调用" in default_html
    assert "工具调用 · search" in default_html
    assert "1.2 s" in default_html and "300 ms" in default_html
    assert "5.0 s" in default_html
    assert "LLM 调用 2 轮" in default_html
    assert "工具调用 2 次" in default_html
    assert "预算消息 1 条" in default_html
    assert "合计 60 tokens" in default_html
    assert "失败 2 步" in default_html
    assert "第 1 轮" in default_html and "第 2 轮" in default_html
    assert default_html.count('class="ar-iteration"') == 2
    # 失败步骤显示错误信息并转义
    assert "timeout &lt;x&gt;" in default_html
    assert "<x>" not in default_html

    # 显式展开状态覆盖默认的「首个失败步骤」
    assert open_spans(r["restoredHtml"]) == {
        "s1": True,
        "s2": False,
        "s3": False,
        "s4": True,
        "s5": False,
    }
    assert set(open_spans(r["collapsedHtml"]).values()) == {False}

    copy_text = r["copyText"]
    assert "步骤：LLM 调用" in copy_text
    assert "Span：s1" in copy_text
    assert "内容：\nhello" in copy_text
    assert "思考：\nthought-1" in copy_text

    # pending_candidates 复用的旧渲染入口不回归
    legacy = r["legacyHtml"]
    assert "agent-run-timeline" in legacy
    assert "ar-step-panel" not in legacy
    assert "AI 评估中" in r["badge"]
    assert r["legacyAlias"] is True
    assert r["detailLoaderExported"] is True


@requires_node
def test_expanded_scroll_and_raw_state_roundtrip(tmp_path):
    body = r"""
    const panels = [
      { dataset: { stepKey: 's1', spanId: 's1' }, open: true },
      { dataset: { stepKey: 's2', spanId: 's2' }, open: false },
    ];
    sandbox.__queryAll['#agent-run-detail-steps details.ar-step-panel'] = panels;
    sandbox._agentRunDetailRunId = 'run-1';
    sandbox._agentRunSaveExpandedState('run-1');
    results.storedExpanded = sandbox.__stored['bangumi:agentRuns:expanded:run-1'];
    results.readExpanded = sandbox._agentRunReadExpandedState('run-1');
    sandbox.__stored['bangumi:agentRuns:expanded:bad'] = '{oops';
    results.badExpanded = sandbox._agentRunReadExpandedState('bad');

    const rawEl = { open: false, dataset: { runId: 'run-1' } };
    const preEl = { textContent: '展开后生成…' };
    sandbox.__els['agent-run-raw'] = rawEl;
    sandbox.__els['agent-run-raw-json'] = preEl;
    sandbox._agentRunDetailRunId = 'run-1';
    sandbox._agentRunDetailCurrent = { run_id: 'run-1', status: 'failed' };
    sandbox._agentRunDetailSteps = [{ span_id: 's1', name: 'llm_chat' }];
    sandbox._agentRunDetailErrors = { run: null, steps: new Error('steps down') };
    sandbox._agentRunDetailDone = false;
    results.rawBeforeDone = sandbox._agentRunRawText();
    sandbox._renderAgentRunRawJson();
    results.preWhenClosed = preEl.textContent;
    sandbox._agentRunDetailDone = true;
    results.rawText = sandbox._agentRunRawText();
    rawEl.open = true;
    sandbox._renderAgentRunRawJson();
    results.preWhenOpen = preEl.textContent;
    sandbox._agentRunDetailErrors = { run: null, steps: null };
    sandbox._agentRunDetailDone = false;
    sandbox._renderAgentRunRawJson();
    results.preLoading = preEl.textContent;
    sandbox._agentRunSaveRawState('run-1');
    results.rawStateStored = sandbox.__stored['bangumi:agentRuns:raw:run-1'];
    results.rawStateRead = sandbox._agentRunReadRawState('run-1');
    sandbox.__stored['bangumi:agentRuns:raw:run-1'] = '0';
    results.rawStateClosed = sandbox._agentRunReadRawState('run-1');

    const contentEl = { scrollTop: 0 };
    sandbox.__els['agent-run-detail-content'] = contentEl;
    sandbox._agentRunDetailRunId = 'run-1';
    contentEl.scrollTop = 240;
    sandbox._agentRunSaveScroll('run-1');
    results.scrollStored = sandbox.__stored['bangumi:agentRuns:scroll:run-1'];
    results.scrollRead = sandbox._agentRunScrollGet('run-1');
    contentEl.scrollTop = 0;
    sandbox._agentRunRestoreScroll('run-1');
    results.scrollRestored = contentEl.scrollTop;
    contentEl.scrollTop = 10;
    sandbox._agentRunRestoreScroll('other-run');
    results.scrollMismatchIgnored = contentEl.scrollTop;
    """
    data = _run_node(tmp_path, body)
    r = data["results"]

    assert json.loads(r["storedExpanded"]) == {"s1": True, "s2": False}
    assert r["readExpanded"] == {"s1": True, "s2": False}
    assert r["badExpanded"] is None
    assert r["rawBeforeDone"] == ""
    assert r["preWhenClosed"] == "展开后生成…"
    raw_payload = json.loads(r["rawText"])
    assert raw_payload["run"]["run_id"] == "run-1"
    assert raw_payload["steps"] == [{"span_id": "s1", "name": "llm_chat"}]
    assert raw_payload["errors"] == {"steps": "steps down"}
    assert r["preWhenOpen"] == r["rawText"]
    assert "正在加载" in r["preLoading"]
    assert r["rawStateStored"] == "1"
    assert r["rawStateRead"] is True
    assert r["rawStateClosed"] is False
    assert r["scrollStored"] == "240"
    assert r["scrollRead"] == 240
    assert r["scrollRestored"] == 240
    assert r["scrollMismatchIgnored"] == 10


@requires_node
def test_copy_feedback_success_failure_and_empty(tmp_path):
    body = r"""
    const label = { textContent: '复制' };
    const btn = {
      dataset: {},
      classList: makeClassList(),
      querySelector: (sel) => (sel === 'span' ? label : null),
    };
    results.copied = await sandbox._agentRunCopyText('hello', btn);
    results.alertAfterCopy = calls.alerts[calls.alerts.length - 1];
    results.labelAfterCopy = label.textContent;
    results.copiedClass = btn.classList.contains('is-copied');
    const timer = calls.timers.pop();
    timer();
    results.labelAfterTimer = label.textContent;
    results.copiedClassAfterTimer = btn.classList.contains('is-copied');

    sandbox.navigator.clipboard.writeText = async () => { throw new Error('denied'); };
    sandbox.document.execCommand = () => false;
    const label2 = { textContent: '复制' };
    const btn2 = {
      dataset: {},
      classList: makeClassList(),
      querySelector: (sel) => (sel === 'span' ? label2 : null),
    };
    results.copyFailed = await sandbox._agentRunCopyText('hello', btn2);
    results.alertAfterFail = calls.alerts[calls.alerts.length - 1];
    results.labelAfterFail = label2.textContent;
    results.failedClass = btn2.classList.contains('is-copy-failed');

    results.emptyCopy = await sandbox._agentRunCopyText('', btn2);
    results.alertAfterEmpty = calls.alerts[calls.alerts.length - 1];
    """
    data = _run_node(tmp_path, body)
    r = data["results"]

    assert r["copied"] is True
    assert r["alertAfterCopy"] == ["已复制到剪贴板", "success", 1800]
    assert r["labelAfterCopy"] == "已复制"
    assert r["copiedClass"] is True
    assert r["labelAfterTimer"] == "复制"
    assert r["copiedClassAfterTimer"] is False

    assert r["copyFailed"] is False
    assert r["alertAfterFail"] == ["复制失败，请手动选择文本复制", "warning", 2500]
    assert r["labelAfterFail"] == "复制失败"
    assert r["failedClass"] is True

    assert r["emptyCopy"] is False
    assert r["alertAfterEmpty"] == ["没有可复制的内容", "warning", 2500]


@requires_node
def test_filters_apply_immediately_on_desktop_and_combine(tmp_path):
    """桌面改下拉立刻按多条件重载；手机只改草稿，点应用才提交。"""
    body = r"""
    function makeSelect(value, options) {
      return {
        value,
        options: options.map(([v, t]) => ({ value: v, textContent: t })),
        addEventListener: () => {},
      };
    }
    const loads = [];
    sandbox.loadAgentRuns = (page) => { loads.push(page); };
    let mobile = false;
    sandbox.window.matchMedia = () => ({ matches: mobile, addEventListener: () => {} });
    sandbox.__els['filter-status'] = makeSelect('', [
      ['', '全部状态'], ['failed', '失败'], ['pending', '待处理'],
    ]);
    sandbox.__els['filter-task-type'] = makeSelect('', [
      ['', '全部类型'], ['match', '匹配'],
    ]);
    sandbox.__els['filter-days'] = makeSelect('30', [
      ['1', '最近 1 天'], ['7', '最近 7 天'], ['30', '最近 30 天'], ['90', '最近 90 天'],
    ]);
    sandbox.__els['agent-runs-sheet-count'] = { textContent: '0', classList: makeClassList() };
    sandbox.__els['agent-runs-sheet-open'] = { setAttribute: () => {} };
    sandbox.__els['agent-runs-active-filters'] = { innerHTML: '', classList: makeClassList() };

    sandbox.__els['filter-status'].value = 'failed';
    sandbox.onAgentRunFilterControlChange();
    results.afterStatus = Object.assign({}, sandbox._agentRunsCommitted);
    results.loadsAfterStatus = loads.slice();
    sandbox.__els['filter-task-type'].value = 'match';
    sandbox.onAgentRunFilterControlChange();
    sandbox.__els['filter-days'].value = '7';
    sandbox.onAgentRunFilterControlChange();
    results.afterCombo = Object.assign({}, sandbox._agentRunsCommitted);
    results.comboParams = sandbox._agentRunsFilterParams().toString();
    results.loadsAfterCombo = loads.slice();
    results.chips = sandbox.__els['agent-runs-active-filters'].innerHTML;

    mobile = true;
    loads.length = 0;
    sandbox.__els['filter-status'].value = 'pending';
    sandbox.onAgentRunFilterControlChange();
    results.mobileLoads = loads.slice();
    results.mobileCommitted = Object.assign({}, sandbox._agentRunsCommitted);
    sandbox.applyAgentRunFilters();
    results.afterApply = Object.assign({}, sandbox._agentRunsCommitted);
    results.applyLoads = loads.slice();

    mobile = false;
    sandbox.clearAgentRunFilters();
    results.afterReset = Object.assign({}, sandbox._agentRunsCommitted);
    results.resetDays = sandbox.__els['filter-days'].value;
    """
    data = _run_node(tmp_path, body)
    r = data["results"]
    assert r["afterStatus"] == {"status": "failed", "task_type": "", "days": "30"}
    assert r["loadsAfterStatus"] == [1]
    assert r["afterCombo"] == {"status": "failed", "task_type": "match", "days": "7"}
    assert "status=failed" in r["comboParams"]
    assert "task_type=match" in r["comboParams"]
    assert "days=7" in r["comboParams"]
    assert r["loadsAfterCombo"] == [1, 1, 1]
    assert "状态：失败" in r["chips"]
    assert "任务类型：匹配" in r["chips"]
    assert "时间窗口：最近 7 天" in r["chips"]
    assert 'data-filter-key="all"' in r["chips"]
    assert r["mobileLoads"] == []
    assert r["mobileCommitted"] == {
        "status": "failed",
        "task_type": "match",
        "days": "7",
    }
    assert r["afterApply"] == {"status": "pending", "task_type": "match", "days": "7"}
    assert r["applyLoads"] == [1]
    assert r["afterReset"] == {"status": "", "task_type": "", "days": "30"}
    assert r["resetDays"] == "30"


def test_refresh_reloads_open_detail_and_persists_state_before_reload():

    js = _js_text()
    block = js.split("async function refreshAgentRuns()", 1)[1].split(
        "function clearAgentRunFilters()", 1
    )[0]
    assert "if (detailOpen && detailRunId) _agentRunPersistScroll();" in block
    assert "jobs.push(_loadAgentRunDetail(detailRunId));" in block
    assert "loadAgentRuns(_agentRunsPage)" in block
    # 关闭弹窗、切换运行前也保存展开/滚动/原始载荷状态
    assert "modalEl.addEventListener('hidden.bs.modal'" in js
    assert "if (_agentRunDetailRunId && _agentRunDetailRunId !== runId)" in js
    assert "_agentRunPersistScroll();" in js
    assert "bangumi:agentRuns:expanded:" in js
    assert "bangumi:agentRuns:raw:" in js
    assert "bangumi:agentRuns:scroll:" in js


def test_detail_shell_ids_and_loading_states_are_wired():
    js = _js_text()
    steps_js = _STEPS_JS.read_text(encoding="utf-8")
    for marker in (
        "正在加载运行详情…",
        "正在加载执行步骤…",
        "加载运行详情失败",
        "加载执行步骤失败",
        "原始载荷",
        "复制 JSON",
    ):
        assert marker in js, marker
    # 步骤级复制按钮由时间线脚本渲染，复制逻辑在页面脚本
    assert "复制步骤内容" in steps_js
    assert "copyAgentRunStepText" in steps_js
    assert "copyAgentRunStepText" in js
    # 时间线默认展开/恢复由 expandedMap 传入
    assert (
        "renderAgentRunTimeline(_agentRunDetailSteps, runId, { expandedMap: expandedMap })"
        in js
    )
    # 原始载荷只在展开时生成
    assert "if (!raw || !pre || !raw.open) return;" in js

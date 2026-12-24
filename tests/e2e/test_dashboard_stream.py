"""仪表盘实时时间线 / 实时流 / 图表与主题切换的 E2E 测试

覆盖本轮前端性能与正确性修复：

- 时间线同 ID 字段变化（状态、标题、集数、消息）原位修正，DOM 节点与焦点不丢；
- 重复的 SSE 包（增量或完整快照）不改 DOM；
- 完整快照按服务端顺序对齐，已有节点复用，新增记录插入顶部；
- 页面隐藏时关闭流并暂停渲染；恢复时只开一条流，首包快照补齐；
- 首包失败时回退到现有读取接口；旧的兜底响应不能覆盖更新的流快照；
- 图表实例复用（数据变化 ``update('none')``，尺寸变化 ``resize()``），
  主题切换不重建整页、不重建热力图，连续切换合并到一帧；
- 无 View Transitions 时主色/明暗切换不克隆整页。

浏览器内用假 ``EventSource`` 驱动 SSE（真实服务端流会一直保持连接），
API 请求由 Playwright ``page.route`` 返回固定数据。本地 Playwright 运行需：

    NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 \
        uv run pytest tests/e2e/test_dashboard_stream.py -n 0 -q
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.e2e


# ---------------------------------------------------------------------------
# 假 EventSource + 可见性切换（页面脚本加载前注入）
# ---------------------------------------------------------------------------

FAKE_STREAM_INIT_SCRIPT = r"""
(() => {
  const stats = { created: 0, opened: 0, closed: 0, instances: [] };
  window.__streamStats = stats;

  class FakeEventSource {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.listeners = Object.create(null);
      this.onopen = null;
      this.onerror = null;
      this.onmessage = null;
      this.__openTimer = 0;
      stats.created += 1;
      stats.instances.push(this);
      this.__openTimer = window.setTimeout(() => {
        this.__openTimer = 0;
        if (this.readyState !== 0) return;
        this.readyState = 1;
        stats.opened += 1;
        this.__dispatch('open', {});
      }, 0);
    }
    addEventListener(type, listener) {
      if (typeof listener !== 'function') return;
      (this.listeners[type] || (this.listeners[type] = [])).push(listener);
    }
    removeEventListener(type, listener) {
      const list = this.listeners[type];
      if (!list) return;
      const idx = list.indexOf(listener);
      if (idx !== -1) list.splice(idx, 1);
    }
    __dispatch(type, event) {
      const payload = Object.assign({ type, target: this }, event || {});
      const list = (this.listeners[type] || []).slice();
      for (const fn of list) fn.call(this, payload);
      const handler = this['on' + type];
      if (typeof handler === 'function') handler.call(this, payload);
    }
    close() {
      if (this.__openTimer) {
        clearTimeout(this.__openTimer);
        this.__openTimer = 0;
      }
      if (this.readyState === 2) return;
      this.readyState = 2;
      stats.closed += 1;
    }
  }
  FakeEventSource.CONNECTING = 0;
  FakeEventSource.OPEN = 1;
  FakeEventSource.CLOSED = 2;
  window.EventSource = FakeEventSource;

  // 预置发行说明缓存，避免 /api/app/release-info 异步返回 github_error 时
  // 在隐藏弹窗里插入 <p>，干扰“主题切换不新增 DOM 节点”的断言。
  try {
    const releaseBody = {
      current_version: '0.0.0.dev',
      current_version_display: 'dev',
      remote_loaded: true,
      github_error: null,
      update_available: false,
      updates_behind: 0,
      newer_releases: [],
      release_history: [],
    };
    const releaseRec = JSON.stringify({ t: Date.now(), body: releaseBody });
    sessionStorage.setItem('bangumi-syncer:release-info:auth', releaseRec);
    sessionStorage.setItem('bangumi-syncer:release-info:anon', releaseRec);
  } catch (e) {
    /* sessionStorage 不可用时忽略，由接口返回兜底 */
  }

  window.__latestStream = () => stats.instances[stats.instances.length - 1];
  window.__openStreamCount = () =>
    stats.instances.filter((s) => s.readyState === 1).length;

  window.__emitDashboard = (payload) => {
    const inst = window.__latestStream();
    if (!inst || inst.readyState !== 1) return false;
    inst.__dispatch('dashboard', { data: JSON.stringify(payload) });
    return true;
  };

  window.__failOpenStream = () => {
    const inst = window.__latestStream();
    if (!inst || inst.readyState !== 1) return false;
    inst.readyState = 2;
    inst.__dispatch('error', {});
    return true;
  };

  window.__hidden = false;
  Object.defineProperty(document, 'hidden', {
    configurable: true,
    get: () => window.__hidden,
  });
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => (window.__hidden ? 'hidden' : 'visible'),
  });
  window.__setHidden = (hidden) => {
    window.__hidden = !!hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  };
})();
"""


STAT_TEXT_OBSERVER_INIT_SCRIPT = r"""
(() => {
  window.__statTexts = [];
  const start = () => {
    const el = document.getElementById('total-syncs');
    if (!el) {
      requestAnimationFrame(start);
      return;
    }
    window.__statTexts.push({
      text: el.textContent.trim(),
      at: performance.now(),
    });
    window.__statObserver = new MutationObserver(() => {
      window.__statTexts.push({
        text: el.textContent.trim(),
        at: performance.now(),
      });
    });
    window.__statObserver.observe(el, {
      childList: true,
      characterData: true,
      subtree: true,
    });
  };
  document.addEventListener('DOMContentLoaded', start);
})();
"""


# ---------------------------------------------------------------------------
# 固定/可变的后端数据
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stats(
    *,
    total: int = 10,
    success: int = 8,
    error: int = 2,
    today: int = 3,
    rate: float = 80.0,
    daily_today: int = 3,
) -> dict[str, Any]:
    day = date.today()
    daily = []
    for offset in range(6, -1, -1):
        current = day - timedelta(days=offset)
        daily.append(
            {
                "date": current.isoformat(),
                "count": daily_today if offset == 0 else offset,
            }
        )
    return {
        "total_syncs": total,
        "success_syncs": success,
        "error_syncs": error,
        "today_syncs": today,
        "success_rate": rate,
        "daily_stats": daily,
    }


def _heatmap(count: int = 2) -> list[dict[str, Any]]:
    # 热力图用 UTC 日期定位格子（toISOString 取日期）
    return [{"date": datetime.now(timezone.utc).date().isoformat(), "count": count}]


def _record(
    record_id: int,
    *,
    status: str = "success",
    title: str = "作品",
    bgm_title: str | None = None,
    episode: int = 1,
    message: str = "",
    source: str = "plex",
    subject_id: int = 0,
) -> dict[str, Any]:
    return {
        "id": record_id,
        "timestamp": _now_iso(),
        "title": title,
        "bgm_title": title if bgm_title is None else bgm_title,
        "season": 1,
        "episode": episode,
        "media_type": "tv",
        "status": status,
        "message": message,
        "source": source,
        "subject_id": subject_id,
    }


@dataclass
class DashboardState:
    stats: dict[str, Any]
    heatmap: list[dict[str, Any]]
    records: list[dict[str, Any]]
    calls: Counter = field(default_factory=Counter)


def _install_dashboard(page, state: DashboardState) -> None:
    """先注册假 EventSource，再拦截所有仪表盘 API（不访问真实 SSE）。"""
    page.add_init_script(FAKE_STREAM_INIT_SCRIPT)

    def handle(route):
        req = route.request
        path = urlparse(req.url).path
        if path == "/api/stats":
            state.calls["stats"] += 1
            body = {"status": "success", "data": state.stats}
        elif path == "/api/records":
            state.calls["records"] += 1
            body = {"status": "success", "data": {"records": state.records}}
        elif path == "/api/stats/heatmap":
            state.calls["heatmap"] += 1
            body = {"status": "success", "data": state.heatmap}
        elif path == "/api/llm/stats":
            state.calls["llm"] += 1
            body = {
                "total_calls": 0,
                "total_tokens": 0,
                "error_count": 0,
                "avg_latency_ms": 0,
                "by_model": [],
                "by_job": [],
                "daily": [],
            }
        elif path == "/api/scheduler/status":
            state.calls["scheduler"] += 1
            body = {"status": "success", "data": []}
        elif path == "/api/bgm/subjects/posters":
            state.calls["posters"] += 1
            body = {"status": "success", "posters": {}}
        elif path == "/api/app/release-info":
            body = {
                "current_version": "0.0.0.dev",
                "current_version_display": "dev",
                "remote_loaded": True,
                "github_error": None,
                "update_available": False,
                "updates_behind": 0,
                "newer_releases": [],
                "release_history": [],
            }
        else:
            route.continue_()
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(body, ensure_ascii=False),
        )

    page.route(re.compile(r"/api/"), handle)


def _goto_dashboard(page, base_url: str, *, expect_chart: bool = False) -> None:
    page.goto(f"{base_url}/dashboard")
    page.wait_for_function(
        """() => window.__streamStats
            && window.__streamStats.instances.length >= 1
            && window.__streamStats.instances[0].readyState === 1
            && document.querySelectorAll('#sync-timeline .tl-item').length > 0
            && document.querySelectorAll('#heatmap-container .heatmap-cell').length > 0
            && document.getElementById('total-syncs')
            && document.getElementById('total-syncs').textContent.trim() !== ''""",
        timeout=10000,
    )
    if expect_chart:
        page.wait_for_function(
            """() => window.Chart
                && Chart.getChart(document.getElementById('dailyChart')) !== null""",
            timeout=10000,
        )


def _emit(page, payload: dict[str, Any]) -> None:
    emitted = page.evaluate("payload => window.__emitDashboard(payload)", payload)
    assert emitted is True, "当前没有处于 OPEN 状态的假 EventSource"


def _items(page) -> list[str]:
    return page.evaluate(
        "() => Array.from(document.querySelectorAll('#sync-timeline .tl-item'))"
        ".map(el => el.getAttribute('data-record-id'))"
    )


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


def test_stat_numbers_tween_on_load_and_realtime_update(authed_page, base_url):
    """首屏与实时 SSE 更新都通过逐帧数字变化到目标值，而不是瞬间替换。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=1200, success=1000, error=200, today=30, rate=83.3),
        heatmap=_heatmap(2),
        records=[_record(101, title="数字作品")],
    )
    _install_dashboard(page, state)
    page.add_init_script(STAT_TEXT_OBSERVER_INIT_SCRIPT)
    _goto_dashboard(page, base_url)

    page.wait_for_function(
        """() => {
            const el = document.getElementById('total-syncs');
            return el && el.textContent.trim() === '1200';
        }""",
        timeout=5000,
    )
    load_samples = page.evaluate("() => window.__statTexts.slice()")
    load_values = {s["text"] for s in load_samples}
    assert len(load_values) >= 3, f"首屏数字应逐帧变化，实际仅 {load_values}"
    assert "1200" in load_values

    page.evaluate("() => { window.__statTexts = []; }")
    new_stats = _stats(total=3600, success=3000, error=600, today=90, rate=83.3)
    _emit(
        page,
        {"stats": new_stats, "heatmap": state.heatmap, "records": state.records},
    )
    page.wait_for_function(
        """() => {
            const el = document.getElementById('total-syncs');
            return el && el.textContent.trim() === '3600';
        }""",
        timeout=5000,
    )
    update_samples = page.evaluate("() => window.__statTexts.slice()")
    update_values = {s["text"] for s in update_samples}
    assert len(update_values) >= 3, f"实时更新数字应逐帧变化，实际仅 {update_values}"
    assert "3600" in update_values
    if len(update_samples) >= 2:
        assert update_samples[-1]["at"] - update_samples[0]["at"] >= 400
    assert errors == []


def test_stat_numbers_set_final_immediately_with_reduced_motion(authed_page, base_url):
    """prefers-reduced-motion: reduce 下直接落最终值，不做数字滚动。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.emulate_media(reduced_motion="reduce")

    state = DashboardState(
        stats=_stats(total=1234, success=1000, error=234, today=30, rate=83.3),
        heatmap=_heatmap(2),
        records=[_record(101, title="减少动效")],
    )
    _install_dashboard(page, state)
    page.add_init_script(STAT_TEXT_OBSERVER_INIT_SCRIPT)
    page.goto(f"{base_url}/dashboard")
    page.wait_for_function(
        """() => window.__streamStats
            && window.__streamStats.instances.length >= 1
            && window.__streamStats.instances[0].readyState === 1
            && document.getElementById('total-syncs')
            && document.getElementById('total-syncs').textContent.trim() === '1234'""",
        timeout=10000,
    )
    page.wait_for_timeout(150)
    samples = page.evaluate("() => window.__statTexts.slice()")
    values = [s["text"] for s in samples]
    assert "1234" in values
    intermediate = [v for v in values if v not in ("-", "", "1234")]
    assert intermediate == [], f"减少动效时不应逐帧滚动：{values}"

    page.evaluate("() => { window.__statTexts = []; }")
    _emit(
        page,
        {
            "stats": _stats(total=5678, success=5000, error=678, today=50, rate=83.3),
            "heatmap": state.heatmap,
            "records": state.records,
        },
    )
    page.wait_for_function(
        """() => {
            const el = document.getElementById('total-syncs');
            return el && el.textContent.trim() === '5678';
        }""",
        timeout=5000,
    )
    page.wait_for_timeout(120)
    update_samples = page.evaluate("() => window.__statTexts.slice()")
    update_values = [s["text"] for s in update_samples]
    assert "5678" in update_values
    assert [v for v in update_values if v not in ("", "5678")] == []
    assert errors == []


def test_timeline_reconciles_in_place_and_skips_duplicate_packets(
    authed_page, base_url
):
    """同 ID 字段更新原位修正并保留焦点；重复包零 DOM 变更；快照有序对齐。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(daily_today=3),
        heatmap=_heatmap(2),
        records=[
            _record(101, title="旧标题A", episode=1),
            _record(100, title="旧标题B", episode=1),
        ],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url, expect_chart=True)

    assert _items(page) == ["101", "100"]

    # 在 101 条目内部注入一个按钮并聚焦，后续更新/重排都不能丢焦点
    focused = page.evaluate(
        """() => {
            const item = document.querySelector('.tl-item[data-record-id="101"]');
            if (!item) return false;
            const btn = document.createElement('button');
            btn.id = 'focus-probe';
            btn.type = 'button';
            btn.textContent = 'probe';
            item.querySelector('.tl-body').appendChild(btn);
            window.__node101 = item;
            window.__probe = btn;
            btn.focus();
            return document.activeElement === btn;
        }"""
    )
    assert focused is True

    # 增量消息只带明确给出的字段：状态/消息/标题/集数变化
    incremental = {
        "records": [
            {
                "id": 101,
                "status": "error",
                "message": "同步失败：超时",
                "bgm_title": "新标题A",
                "episode": 2,
            }
        ]
    }
    _emit(page, incremental)

    page.wait_for_function(
        """() => {
            const item = document.querySelector('.tl-item[data-record-id="101"]');
            if (!item || item !== window.__node101) return false;
            const status = item.querySelector('.tl-status');
            const title = item.querySelector('.tl-title');
            const ep = item.querySelector('.tl-episode-text');
            const msg = item.querySelector('.tl-msg');
            return document.querySelectorAll('.tl-item').length === 2
                && status && status.textContent.includes('失败')
                && title && title.textContent === '新标题A'
                && ep && ep.textContent === 'S01E02'
                && msg && msg.textContent.includes('同步失败：超时')
                && window.__probe && window.__probe.isConnected
                && document.activeElement === window.__probe
                && item.querySelector('.tl-source').textContent.trim() === 'plex';
        }""",
        timeout=5000,
    )

    # 监听 DOM 变更后重放同一增量包：必须什么都不改
    page.evaluate(
        """() => {
            window.__tlMutations = [];
            window.__tlObs = new MutationObserver((muts) => {
                muts.forEach((m) => window.__tlMutations.push(m.type));
            });
            window.__tlObs.observe(document.getElementById('sync-timeline'), {
                subtree: true,
                childList: true,
                characterData: true,
            });
        }"""
    )
    _emit(page, incremental)
    page.wait_for_timeout(180)
    assert page.evaluate("() => window.__tlMutations.length") == 0
    assert (
        page.evaluate(
            """() => window.__node101 === document.querySelector('.tl-item[data-record-id="101"]')
            && document.activeElement === window.__probe"""
        )
        is True
    )

    # 完整快照：服务端顺序 [102(新), 100, 101]，100 的状态/标题/集数变化
    snapshot = {
        "stats": state.stats,
        "heatmap": state.heatmap,
        "records": [
            _record(
                102, status="success", title="新番C", episode=1, message="同步完成"
            ),
            _record(
                100,
                status="error",
                title="旧标题B-改",
                episode=5,
                message="同步失败：B",
            ),
            _record(
                101,
                status="error",
                title="旧标题A",
                bgm_title="新标题A",
                episode=2,
                message="同步失败：超时",
            ),
        ],
    }
    page.evaluate("() => { window.__tlMutations = []; }")
    _emit(page, snapshot)

    page.wait_for_function(
        """() => {
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            if (ids.join(',') !== '102,100,101') return false;
            const item100 = document.querySelector('.tl-item[data-record-id="100"]');
            const item101 = document.querySelector('.tl-item[data-record-id="101"]');
            return document.querySelectorAll('.tl-item').length === 3
                && item100 && item100.querySelector('.tl-title').textContent === '旧标题B-改'
                && item100.querySelector('.tl-episode-text').textContent === 'S01E05'
                && item100.querySelector('.tl-status').textContent.includes('失败')
                && item100.querySelector('.tl-msg').textContent.includes('同步失败：B')
                && item101 === window.__node101
                && window.__probe && window.__probe.isConnected
                && document.activeElement === window.__probe;
        }""",
        timeout=5000,
    )
    assert _items(page) == ["102", "100", "101"]

    # 同一份完整快照再发一次：仍然零 DOM 变更，不重建任何节点
    page.evaluate("() => { window.__tlMutations = []; }")
    _emit(page, snapshot)
    page.wait_for_timeout(180)
    assert page.evaluate("() => window.__tlMutations.length") == 0
    assert _items(page) == ["102", "100", "101"]
    assert (
        page.evaluate(
            """() => window.__node101 === document.querySelector('.tl-item[data-record-id="101"]')
            && window.__probe === document.getElementById('focus-probe')
            && document.activeElement === window.__probe
            && document.getElementById('focus-probe').closest('.tl-item') === window.__node101"""
        )
        is True
    )

    # 重复的增量包也不能再改（未变化的条目零写入）
    page.evaluate("() => { window.__tlMutations = []; }")
    _emit(page, incremental)
    page.wait_for_timeout(180)
    assert page.evaluate("() => window.__tlMutations.length") == 0

    assert errors == []


def test_stream_pauses_when_hidden_and_falls_back_after_first_packet_failure(
    authed_page, base_url
):
    """隐藏关流、恢复单流；恢复后的快照补齐；首包失败才走读取接口兜底。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=10, today=3, daily_today=3),
        heatmap=_heatmap(2),
        records=[
            _record(101, title="作品101"),
            _record(100, title="作品100"),
        ],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url, expect_chart=True)

    stream_stats = page.evaluate("() => window.__streamStats")
    assert stream_stats["created"] == 1
    assert page.evaluate("() => window.__openStreamCount()") == 1

    # 页面隐藏：唯一一条流被关闭，不再新建
    page.evaluate("() => window.__setHidden(true)")
    page.wait_for_function(
        "() => window.__streamStats.instances.every(s => s.readyState === 2)",
        timeout=3000,
    )
    page.wait_for_timeout(120)
    assert page.evaluate("() => window.__streamStats.instances.length") == 1
    assert page.evaluate("() => window.__openStreamCount()") == 0

    # 恢复可见：只开一条流
    page.evaluate("() => window.__setHidden(false)")
    page.wait_for_function(
        """() => window.__streamStats.instances.length === 2
            && window.__streamStats.instances[1].readyState === 1""",
        timeout=3000,
    )
    page.wait_for_timeout(120)
    assert page.evaluate("() => window.__streamStats.instances.length") == 2
    assert page.evaluate("() => window.__openStreamCount()") == 1
    assert (
        page.evaluate(
            "() => window.__latestStream() === window.__streamStats.instances[1]"
        )
        is True
    )

    # 恢复后的首包快照补齐（含统计、热力图、时间线）
    new_stats = _stats(
        total=999, success=900, error=99, today=88, rate=90.0, daily_today=9
    )
    new_heatmap = _heatmap(9)
    new_records = [_record(201, status="retried", title="恢复后作品", episode=7)]
    _emit(
        page,
        {"stats": new_stats, "heatmap": new_heatmap, "records": new_records},
    )
    page.wait_for_function(
        """() => {
            const total = document.getElementById('total-syncs');
            const cells = Array.from(document.querySelectorAll('.heatmap-cell'))
                .map(el => el.getAttribute('data-tip') || '');
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            return total && total.textContent === '999'
                && cells.some(tip => tip.endsWith('· 9 次同步'))
                && ids.join(',') === '201';
        }""",
        timeout=5000,
    )

    # 再次隐藏 -> 恢复，第三个流仍未收到首包就失败：此时才发读取接口兜底
    page.evaluate("() => window.__setHidden(true)")
    page.wait_for_function(
        "() => window.__streamStats.instances[1].readyState === 2",
        timeout=3000,
    )
    page.evaluate("() => window.__setHidden(false)")
    page.wait_for_function(
        """() => window.__streamStats.instances.length === 3
            && window.__streamStats.instances[2].readyState === 1""",
        timeout=3000,
    )

    state.stats = _stats(
        total=777, success=700, error=77, today=66, rate=95.5, daily_today=6
    )
    state.heatmap = _heatmap(6)
    state.records = [_record(301, status="error", title="兜底作品", message="兜底数据")]

    assert page.evaluate("() => window.__failOpenStream()") is True

    page.wait_for_function(
        """() => {
            const total = document.getElementById('total-syncs');
            const cells = Array.from(document.querySelectorAll('.heatmap-cell'))
                .map(el => el.getAttribute('data-tip') || '');
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            return total && total.textContent === '777'
                && cells.some(tip => tip.endsWith('· 6 次同步'))
                && ids.join(',') === '301';
        }""",
        timeout=5000,
    )

    page.wait_for_timeout(150)
    # 兜底只走读取接口一次，且不会立即重开 SSE（后续进入退避重试）
    assert page.evaluate("() => window.__streamStats.instances.length") == 3
    assert state.calls["stats"] == 2
    assert state.calls["records"] == 2
    assert state.calls["heatmap"] == 2
    assert state.calls["llm"] == 0
    assert (
        page.evaluate(
            "() => document.querySelectorAll('#sync-timeline .tl-item').length"
        )
        == 1
    )

    assert errors == []


def test_stream_limit_close_skips_duplicate_first_load_and_retries(
    authed_page, base_url
):
    """首屏刚加载完就因连接上限被关闭：不重复请求首屏接口，退避后自动重连。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=10, today=3, daily_today=3),
        heatmap=_heatmap(2),
        records=[_record(101, title="作品101")],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url)

    assert state.calls["stats"] == 1
    assert state.calls["records"] == 1
    assert state.calls["heatmap"] == 1
    assert page.evaluate("() => window.__streamStats.instances.length") == 1

    # 模拟第 4 个标签页：开流即被服务端以 429 关闭，未收到任何快照
    assert page.evaluate("() => window.__failOpenStream()") is True
    page.wait_for_timeout(250)

    # 首屏数据刚落地，不再重复请求三个读取接口，也不立即重建连接
    assert state.calls["stats"] == 1
    assert state.calls["records"] == 1
    assert state.calls["heatmap"] == 1
    assert page.evaluate("() => window.__streamStats.instances.length") == 1

    # 退避重试后自动建立新连接（旧标签页关闭释放名额后的恢复路径）
    page.wait_for_function(
        """() => window.__streamStats.instances.length === 2
            && window.__streamStats.instances[1].readyState === 1""",
        timeout=6000,
    )
    assert state.calls["stats"] == 1

    _emit(
        page,
        {
            "stats": _stats(total=456, daily_today=6),
            "heatmap": _heatmap(3),
            "records": [_record(202, title="重连后作品")],
        },
    )
    page.wait_for_function(
        """() => {
            const total = document.getElementById('total-syncs');
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            return total && total.textContent === '456' && ids.join(',') === '202';
        }""",
        timeout=5000,
    )

    assert errors == []


def test_stale_fallback_response_cannot_overwrite_newer_snapshot(authed_page, base_url):
    """旧兜底响应迟到时，不能覆盖已经应用的新 SSE 快照。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=10, daily_today=3),
        heatmap=_heatmap(2),
        records=[_record(101, title="初始作品")],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url, expect_chart=True)
    # 等首屏数字滚动结束，确保场景从 10 开始
    page.wait_for_function(
        "() => document.getElementById('total-syncs').textContent === '10'",
        timeout=5000,
    )

    # 隐藏/恢复，拿到一条尚未收到首包的流
    page.evaluate("() => window.__setHidden(true)")
    page.wait_for_function(
        "() => window.__streamStats.instances[0].readyState === 2", timeout=3000
    )
    page.evaluate("() => window.__setHidden(false)")
    page.wait_for_function(
        """() => window.__streamStats.instances.length === 2
            && window.__streamStats.instances[1].readyState === 1""",
        timeout=3000,
    )

    stale_stats = _stats(
        total=111, success=100, error=11, today=22, rate=50.0, daily_today=2
    )
    stale_records = [
        _record(401, status="success", title="旧兜底作品", message="旧兜底")
    ]
    stale_heatmap = _heatmap(5)

    # 兜底请求的 /api/stats 挂起，稍后再放行；records/heatmap 正常返回
    state.records = stale_records
    state.heatmap = stale_heatmap
    page.evaluate(
        """(stale) => {
            window.__origFetch = window.fetch.bind(window);
            window.__staleStats = { status: 'success', data: stale };
            window.__staleResolvers = [];
            window.__delayNextStats = true;
            window.fetch = function(input, init) {
                const url = typeof input === 'string' ? input : ((input && input.url) || '');
                if (window.__delayNextStats && /\\/api\\/stats(\\?|$)/.test(url)) {
                    window.__delayNextStats = false;
                    return new Promise((resolve) => {
                        window.__staleResolvers.push(() => {
                            resolve(new Response(JSON.stringify(window.__staleStats), {
                                status: 200,
                                headers: { 'Content-Type': 'application/json' },
                            }));
                        });
                    });
                }
                return window.__origFetch(input, init);
            };
        }""",
        stale_stats,
    )

    assert page.evaluate("() => window.__failOpenStream()") is True
    page.wait_for_function(
        """() => window.__staleResolvers.length === 1
            && document.querySelector('#sync-timeline .tl-item[data-record-id="401"]') !== null""",
        timeout=5000,
    )
    assert (
        page.evaluate("() => document.getElementById('total-syncs').textContent")
        == "10"
    )

    # 新流快照先落地：新数据 + 更大的序号
    fresh_stats = _stats(
        total=555, success=500, error=55, today=44, rate=97.0, daily_today=6
    )
    fresh_records = [
        _record(501, status="success", title="新快照作品", message="新快照")
    ]
    page.evaluate("() => window.__setHidden(true)")
    page.wait_for_function(
        "() => window.__streamStats.instances[1].readyState === 2", timeout=3000
    )
    page.evaluate("() => window.__setHidden(false)")
    page.wait_for_function(
        """() => window.__streamStats.instances.length === 3
            && window.__streamStats.instances[2].readyState === 1""",
        timeout=3000,
    )
    _emit(
        page,
        {"stats": fresh_stats, "heatmap": _heatmap(3), "records": fresh_records},
    )
    page.wait_for_function(
        """() => {
            const total = document.getElementById('total-syncs');
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            const chart = window.Chart && Chart.getChart(document.getElementById('dailyChart'));
            return total && total.textContent === '555'
                && ids.join(',') === '501'
                && chart && chart.data.datasets[0].data[6] === 6;
        }""",
        timeout=5000,
    )

    # 放行迟到的旧兜底 stats：序号已过期，必须被丢弃
    page.evaluate("() => window.__staleResolvers.forEach(fn => fn())")
    page.wait_for_timeout(250)
    assert (
        page.evaluate("() => document.getElementById('total-syncs').textContent")
        == "555"
    )
    assert (
        page.evaluate(
            """() => {
            const ids = Array.from(document.querySelectorAll('#sync-timeline .tl-item'))
                .map(el => el.getAttribute('data-record-id'));
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            return ids.join(',') === '501'
                && chart.data.datasets[0].data[6] === 6;
        }"""
        )
        is True
    )

    assert errors == []


def test_charts_are_reused_and_theme_updates_coalesce(authed_page, base_url):
    """数据/主题变化复用同一 Chart 实例，尺寸变化仅 resize，连续操作合并到一帧。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=10, daily_today=4),
        heatmap=_heatmap(2),
        records=[_record(101, title="图表作品")],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url, expect_chart=True)

    page.evaluate(
        """() => {
            const canvas = document.getElementById('dailyChart');
            const chart = Chart.getChart(canvas);
            window.__dailyChart = chart;
            window.__dailyCanvas = canvas;
            window.__chartUpdates = [];
            window.__chartResizes = 0;
            window.__heatmapCell = document.querySelector('.heatmap-cell');

            const origUpdate = chart.update.bind(chart);
            chart.update = function() {
                window.__chartUpdates.push(Array.prototype.slice.call(arguments));
                return origUpdate.apply(null, arguments);
            };
            const origResize = chart.resize.bind(chart);
            chart.resize = function() {
                window.__chartResizes += 1;
                return origResize.apply(null, arguments);
            };
        }"""
    )

    # 1) 重复同一份快照：不重建实例，也不调用 update
    duplicate = {
        "stats": state.stats,
        "heatmap": state.heatmap,
        "records": state.records,
    }
    _emit(page, duplicate)
    page.wait_for_timeout(220)
    assert page.evaluate("() => window.__chartUpdates.length") == 0
    assert (
        page.evaluate(
            """() => Chart.getChart(document.getElementById('dailyChart')) === window.__dailyChart
            && window.__heatmapCell === document.querySelector('.heatmap-cell')
            && window.__heatmapCell.isConnected"""
        )
        is True
    )

    # 2) 数据变化：同一实例，dataset 更新，update('none') 只调用一次
    new_stats = _stats(total=12, success=10, error=2, today=5, rate=83.3, daily_today=9)
    _emit(
        page, {"stats": new_stats, "heatmap": state.heatmap, "records": state.records}
    )
    page.wait_for_function(
        "() => window.__chartUpdates.length === 1 && window.__dailyChart.data.datasets[0].data[6] === 9",
        timeout=4000,
    )
    assert page.evaluate("() => window.__chartUpdates[0]") == ["none"]
    assert (
        page.evaluate(
            "() => Chart.getChart(document.getElementById('dailyChart')) === window.__dailyChart"
        )
        is True
    )
    assert (
        page.evaluate(
            "() => window.__heatmapCell === document.querySelector('.heatmap-cell')"
        )
        is True
    )

    # 3) 尺寸变化：走 Chart.resize()，同一实例，不额外 update
    before_updates = page.evaluate("() => window.__chartUpdates.length")
    page.evaluate("() => window.dispatchEvent(new Event('resize'))")
    page.wait_for_function("() => window.__chartResizes >= 1", timeout=4000)
    page.wait_for_timeout(120)
    assert page.evaluate("() => window.__chartUpdates.length") == before_updates
    assert (
        page.evaluate(
            """() => Chart.getChart(document.getElementById('dailyChart')) === window.__dailyChart
            && window.__heatmapCell === document.querySelector('.heatmap-cell')
            && window.__heatmapCell.isConnected"""
        )
        is True
    )

    # 4) 主题切换：同一实例 update('none')，热力图节点不重建，图例同步更新
    page.evaluate("() => { window.__chartUpdates = []; }")
    page.evaluate("() => window.themeManager.setColor('amber')")
    page.wait_for_function(
        """() => {
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            const legend = document.getElementById('heatmap-dynamic-colors');
            return chart && chart.data.datasets[0].borderColor.toLowerCase() === '#f78c50'
                && legend && legend.textContent.indexOf('#f78c50') !== -1;
        }""",
        timeout=4000,
    )
    assert page.evaluate("() => window.__chartUpdates.length") == 1
    assert page.evaluate("() => window.__chartUpdates[0]") == ["none"]
    assert (
        page.evaluate(
            """() => Chart.getChart(document.getElementById('dailyChart')) === window.__dailyChart
            && window.__heatmapCell === document.querySelector('.heatmap-cell')"""
        )
        is True
    )

    # 5) 同一帧内连点两次主色：合并，只 update 一次，最终用最后一次颜色
    before_updates = page.evaluate("() => window.__chartUpdates.length")
    page.evaluate(
        """() => {
            window.themeManager.setColor('violet');
            window.themeManager.setColor('tianyi');
        }"""
    )
    page.wait_for_function(
        """() => {
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            return chart && chart.data.datasets[0].borderColor.toLowerCase() === '#00a2ff';
        }""",
        timeout=4000,
    )
    page.wait_for_timeout(100)
    after_updates = page.evaluate("() => window.__chartUpdates.length")
    assert after_updates - before_updates == 1
    assert page.evaluate("(i) => window.__chartUpdates[i]", after_updates - 1) == [
        "none"
    ]
    assert (
        page.evaluate(
            """() => Chart.getChart(document.getElementById('dailyChart')) === window.__dailyChart
            && window.__heatmapCell === document.querySelector('.heatmap-cell')
            && window.__heatmapCell.isConnected"""
        )
        is True
    )

    assert errors == []


def test_theme_switch_does_not_clone_page_with_or_without_view_transitions(
    authed_page, base_url
):
    """支持 VT 时连点只保留最后一次；不支持时直接改根属性 + 短淡变，不克隆整页。"""
    page = authed_page
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    state = DashboardState(
        stats=_stats(total=10, daily_today=4),
        heatmap=_heatmap(2),
        records=[_record(101, title="主题作品")],
    )
    _install_dashboard(page, state)
    _goto_dashboard(page, base_url, expect_chart=True)

    page.wait_for_timeout(350)  # 等首屏图表/热力图入场动画收尾
    before = page.evaluate(
        """() => {
            const canvas = document.getElementById('dailyChart');
            window.__themeChart = Chart.getChart(canvas);
            window.__heatmapCell = document.querySelector('.heatmap-cell');
            window.__allCount = document.querySelectorAll('*').length;
            window.__bodyCount = document.body.getElementsByTagName('*').length;
            window.__added = [];
            window.__obs = new MutationObserver((muts) => {
                muts.forEach((m) => {
                    if (m.type !== 'childList') return;
                    m.addedNodes.forEach((n) => {
                        if (n.nodeType === 1) {
                            window.__added.push(n.tagName + (n.id ? '#' + n.id : ''));
                        }
                    });
                });
            });
            window.__obs.observe(document.body, { childList: true, subtree: true });
            window.__trigger = document.querySelector('.dashboard-grid__item') || document.body;
            window.__initialTheme = document.documentElement.getAttribute('data-theme')
                || window.themeManager.getTheme();
            return {
                hasVT: 'startViewTransition' in document,
                allCount: window.__allCount,
                bodyCount: window.__bodyCount,
                theme: window.__initialTheme,
                color: window.themeManager.getColor(),
                chart: !!window.__themeChart,
                heatmapCell: !!window.__heatmapCell,
            };
        }"""
    )
    assert before["chart"] is True
    assert before["heatmapCell"] is True
    assert before["hasVT"] is True

    # 支持 View Transitions：快速连点三次，跳掉旧过渡，最终态为最后一次选择
    page.evaluate(
        """() => {
            const t = window.__trigger;
            window.themeManager.setColorAnimated('amber', t);
            window.themeManager.setColorAnimated('violet', t);
            window.themeManager.setColorAnimated('tianyi', t);
        }"""
    )
    page.wait_for_function(
        """() => {
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            return document.documentElement.getAttribute('data-color') === 'tianyi'
                && chart && chart.data.datasets[0].borderColor.toLowerCase() === '#00a2ff';
        }""",
        timeout=5000,
    )
    page.wait_for_timeout(350)
    vt_state = page.evaluate(
        """() => ({
            color: document.documentElement.getAttribute('data-color'),
            chartSame: Chart.getChart(document.getElementById('dailyChart')) === window.__themeChart,
            chartBorder: window.__themeChart.data.datasets[0].borderColor.toLowerCase(),
            cellSame: window.__heatmapCell === document.querySelector('.heatmap-cell')
                && window.__heatmapCell.isConnected,
            added: window.__added.slice(),
            allCount: document.querySelectorAll('*').length,
            bodyCount: document.body.getElementsByTagName('*').length,
        })"""
    )
    assert vt_state["color"] == "tianyi"
    assert vt_state["chartSame"] is True
    assert vt_state["chartBorder"] == "#00a2ff"
    assert vt_state["cellSame"] is True
    assert vt_state["added"] == []
    assert vt_state["allCount"] == before["allCount"]
    assert vt_state["bodyCount"] == before["bodyCount"]

    # 移除 View Transitions API，模拟不支持的环境
    fallback_immediate = page.evaluate(
        """() => {
            delete Document.prototype.startViewTransition;
            window.__added = [];
            const t = window.__trigger;
            window.themeManager.setColorAnimated('sakuragi', t);
            window.themeManager.setColorAnimated('amber', t);
            return {
                hasVT: 'startViewTransition' in document,
                fading: document.documentElement.classList.contains('is-color-fading'),
                color: document.documentElement.getAttribute('data-color'),
            };
        }"""
    )
    assert fallback_immediate["hasVT"] is False
    assert fallback_immediate["fading"] is True
    assert fallback_immediate["color"] == "amber"

    page.wait_for_function(
        """() => {
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            const html = document.documentElement;
            return html.getAttribute('data-color') === 'amber'
                && !html.classList.contains('is-color-fading')
                && chart && chart.data.datasets[0].borderColor.toLowerCase() === '#f78c50';
        }""",
        timeout=4000,
    )
    page.wait_for_timeout(80)
    fb_state = page.evaluate(
        """() => ({
            chartSame: Chart.getChart(document.getElementById('dailyChart')) === window.__themeChart,
            cellSame: window.__heatmapCell === document.querySelector('.heatmap-cell')
                && window.__heatmapCell.isConnected,
            added: window.__added.slice(),
            allCount: document.querySelectorAll('*').length,
            bodyCount: document.body.getElementsByTagName('*').length,
            fading: document.documentElement.classList.contains('is-color-fading'),
        })"""
    )
    assert fb_state["chartSame"] is True
    assert fb_state["cellSame"] is True
    assert fb_state["added"] == []
    assert fb_state["allCount"] == before["allCount"]
    assert fb_state["bodyCount"] == before["bodyCount"]
    assert fb_state["fading"] is False

    # 明暗切换（无 View Transitions）：直接落最终态，不克隆 / 不新增整页节点
    toggled_theme = page.evaluate(
        """() => {
            window.themeManager.toggleTheme(window.__trigger);
            return {
                attr: document.documentElement.getAttribute('data-theme'),
                theme: window.themeManager.getTheme(),
            };
        }"""
    )
    expected_theme = "light" if before["theme"] == "dark" else "dark"
    assert toggled_theme["theme"] == expected_theme
    assert toggled_theme["attr"] == expected_theme

    page.wait_for_function(
        """(expected) => {
            const chart = Chart.getChart(document.getElementById('dailyChart'));
            const gridColor = chart && chart.options.scales.y.grid.color;
            return document.documentElement.getAttribute('data-theme') === expected
                && gridColor === (expected === 'dark'
                    ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.1)');
        }""",
        arg=expected_theme,
        timeout=4000,
    )
    page.wait_for_timeout(120)
    dark_state = page.evaluate(
        """() => ({
            chartSame: Chart.getChart(document.getElementById('dailyChart')) === window.__themeChart,
            cellSame: window.__heatmapCell === document.querySelector('.heatmap-cell')
                && window.__heatmapCell.isConnected,
            added: window.__added.slice(),
            allCount: document.querySelectorAll('*').length,
            bodyCount: document.body.getElementsByTagName('*').length,
            dataColor: document.documentElement.getAttribute('data-color'),
        })"""
    )
    assert dark_state["chartSame"] is True
    assert dark_state["cellSame"] is True
    assert dark_state["added"] == []
    assert dark_state["allCount"] == before["allCount"]
    assert dark_state["bodyCount"] == before["bodyCount"]
    assert dark_state["dataColor"] == "amber"

    assert errors == []

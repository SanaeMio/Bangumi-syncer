"""仪表盘卡片拖拽 / 拉伸的取消与提交语义 E2E 测试

覆盖 P0「拖拽事件」：

- ``pointercancel``、意外 ``lostpointercapture``、拖动中 Esc、跨入单列断点 → 撤销本次操作：
  停止 rAF、清理占位框与拖动类、恢复拖动前快照、不落盘（localStorage 保持拖动前）；
- 只有与当前 pointerId 匹配的 ``pointerup`` 才提交；其它指针的 ``pointerup`` 不提交也不清状态；
- 正常松手后的 ``lostpointercapture`` 不得二次撤销；
- 键盘抓取（Enter 抓起 → 方向键移动 → Esc 取消 / Enter 放下）走同一套快照 / 恢复语义。

每个用例先在 1440 宽桌面视口进入编辑态再拖。页面常驻 SSE，不能用 networkidle。
"""

from __future__ import annotations

import json
import time

import pytest

pytestmark = pytest.mark.e2e

WIDE = {"width": 1440, "height": 1000}
SINGLE_COLUMN = {"width": 760, "height": 1000}
STORAGE_KEY = "app-dashboard-cards"

# 记录真实 pointerdown 的 pointerId：pointercancel / 失配 pointerup 等合成事件都用它
INIT_SCRIPT = """
window.__dragPointerId = null;
window.addEventListener('pointerdown', (event) => {
    window.__dragPointerId = event.pointerId;
}, true);
"""

# 页面状态快照：卡片几何（--dg-* 与屏幕矩形）、拖动类、占位框、焦点、localStorage
SNAPSHOT_JS = """() => {
    const grid = document.querySelector('.dashboard-grid');
    if (!grid) return null;
    const cards = {};
    document.querySelectorAll('.dashboard-grid__item[data-dashboard-card]').forEach((el) => {
        const cs = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        cards[el.dataset.dashboardCard] = {
            geom: [
                cs.getPropertyValue('--dg-x').trim(),
                cs.getPropertyValue('--dg-y').trim(),
                cs.getPropertyValue('--dg-w').trim(),
                cs.getPropertyValue('--dg-h').trim(),
            ],
            rect: [Math.round(rect.x), Math.round(rect.y), Math.round(rect.width), Math.round(rect.height)],
            hidden: el.classList.contains('d-none'),
            dragging: el.classList.contains('is-dragging') || el.classList.contains('is-resizing'),
            dropped: el.classList.contains('is-dropped'),
        };
    });
    const active = document.activeElement;
    let activeKey = '';
    if (active) {
        const host = active.closest ? active.closest('[data-dashboard-card]') : null;
        if (host) {
            const kind = active.hasAttribute('data-card-drag')
                ? 'grip'
                : active.hasAttribute('data-card-resize')
                ? 'resize'
                : 'card';
            activeKey = kind + ':' + host.dataset.dashboardCard;
        } else if (active.id) {
            activeKey = '#' + active.id;
        } else {
            activeKey = active.tagName ? active.tagName.toLowerCase() : '';
        }
    }
    return {
        cards,
        storage: localStorage.getItem('app-dashboard-cards'),
        editing: document.body.classList.contains('is-dashboard-editing'),
        interacting: grid.classList.contains('is-interacting'),
        placeholder: !!grid.querySelector('.dashboard-grid__placeholder'),
        active: activeKey,
        pointerId: window.__dragPointerId == null ? null : window.__dragPointerId,
    };
}"""


def _snap(page):
    return page.evaluate(SNAPSHOT_JS)


def _settle(page, min_ms=800, interval=150, timeout=6000):
    """等布局稳定：连续两次快照相同且至少过去 min_ms（覆盖 240ms 过渡 / rAF 收尾）。"""
    start = time.monotonic()
    prev = _snap(page)
    stable = 0
    while True:
        page.wait_for_timeout(interval)
        cur = _snap(page)
        stable = stable + 1 if cur == prev else 0
        prev = cur
        elapsed = (time.monotonic() - start) * 1000
        if stable >= 2 and elapsed >= min_ms:
            return cur
        if elapsed >= timeout:
            return cur


def _open_dashboard(page, base_url: str):
    """打开 dashboard 并进入编辑态，返回稳定后的初始快照。"""
    page.set_viewport_size(WIDE)
    page.add_init_script(INIT_SCRIPT)
    page.goto(f"{base_url}/dashboard")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => !!window.dashboardCards && document.querySelectorAll('.dashboard-grid__item[data-dashboard-card]').length > 0"
    )
    # 卡片内容（统计数字 / 图表）来自异步接口：等首帧落定，避免拖到一半内容撑高卡片
    page.wait_for_timeout(1200)
    page.click("#dashboardCustomizeBtn")
    page.wait_for_function(
        "() => document.body.classList.contains('is-dashboard-editing')"
    )
    return _settle(page)


def _center(page, selector: str):
    box = page.locator(selector).bounding_box()
    assert box is not None, f"找不到元素: {selector}"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _grid_metrics(page):
    """与 dashboard-cards.js 的 metrics() 同公式：列宽 / gap / 步长 / 网格左边。"""
    return page.evaluate(
        """() => {
            const grid = document.querySelector('.dashboard-grid');
            const style = getComputedStyle(grid);
            const columns = parseInt(style.getPropertyValue('--dg-cols'), 10) || 12;
            const probe = document.createElement('div');
            probe.style.cssText =
                'position:absolute;left:-9999px;top:0;visibility:hidden;pointer-events:none;width:var(--dg-gap,24px)';
            grid.appendChild(probe);
            const gap = probe.getBoundingClientRect().width || 24;
            probe.remove();
            const width = grid.clientWidth;
            const colWidth = (width - (columns - 1) * gap) / columns;
            const rect = grid.getBoundingClientRect();
            return { columns, gap, colWidth, stride: colWidth + gap, left: rect.left, top: rect.top };
        }"""
    )


def _move_pointer_to_col(page, card_id: str, target_col: float):
    """按住把手，把指针拖到栅格 target_col 处（留在首行，指针 y 仍在统计卡带内）。"""
    x, y = _center(page, f'[data-dashboard-card="{card_id}"] [data-card-drag]')
    m = _grid_metrics(page)
    target_x = m["left"] + target_col * m["stride"] - m["gap"]
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(target_x, y + 24, steps=12)
    return _settle(page)


def _resize_pointer(page, card_id: str, dx: float, dy: float):
    """按住右下角把手拖 (dx, dy) 像素。"""
    x, y = _center(page, f'[data-dashboard-card="{card_id}"] [data-card-resize]')
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=12)
    return _settle(page)


def _dispatch_pointer(
    page, card_id: str, event_type: str, pointer_id: int, bubbles: bool = True
):
    page.evaluate(
        """([selector, eventType, pointerId, bubbles]) => {
            const el = document.querySelector(selector);
            if (!el) throw new Error('missing element: ' + selector);
            el.dispatchEvent(
                new PointerEvent(eventType, {
                    bubbles,
                    cancelable: true,
                    pointerId,
                    pointerType: 'mouse',
                    isPrimary: true,
                })
            );
        }""",
        [f'[data-dashboard-card="{card_id}"]', event_type, pointer_id, bubbles],
    )


def _assert_restored(before, after, check_active: bool = True):
    """取消后必须与操作前完全一致：布局、几何、localStorage、类、编辑态。"""
    assert after["storage"] == before["storage"], (
        f"取消不得落盘: storage {before['storage']!r} -> {after['storage']!r}"
    )
    assert after["cards"] == before["cards"], "取消后卡片布局/几何与操作前不一致"
    assert after["editing"] is True, "取消后应仍处于编辑态"
    assert after["interacting"] is False, "取消后 grid 不应残留 is-interacting"
    assert after["placeholder"] is False, "取消后不应残留占位框"
    if check_active and before["active"]:
        assert after["active"] == before["active"], (
            f"取消后焦点应回到操作前元素: {before['active']!r} -> {after['active']!r}"
        )


def _assert_same_layout(before, after):
    assert after["storage"] == before["storage"]
    assert after["cards"] == before["cards"]
    assert after["interacting"] is False
    assert after["placeholder"] is False


def _neighbor_geoms_changed(before, after, *card_ids) -> bool:
    return any(
        after["cards"][cid]["geom"] != before["cards"][cid]["geom"] for cid in card_ids
    )


def _cancel(page, card_id: str, kind: str):
    """按指定方式撤销当前这次（指针）拖动。"""
    if kind == "escape":
        page.keyboard.press("Escape")
    elif kind == "pointercancel":
        pointer_id = _snap(page)["pointerId"]
        assert pointer_id, "未记录到真实 pointerId"
        _dispatch_pointer(page, card_id, "pointercancel", pointer_id)
    elif kind == "lostpointercapture":
        pointer_id = _snap(page)["pointerId"]
        assert pointer_id, "未记录到真实 pointerId"
        _dispatch_pointer(
            page, card_id, "lostpointercapture", pointer_id, bubbles=False
        )
    else:  # pragma: no cover - 参数化保护
        raise AssertionError(f"未知取消方式: {kind}")


# ========== 指针移动 ==========


@pytest.mark.parametrize("cancel_kind", ["pointercancel", "escape"])
def test_move_cancel_restores_committed_layout(
    authed_page, base_url: str, cancel_kind: str
):
    """先提交 A 的移动；再拖 B 跨过相邻卡片后取消 → A 保留、B 复原、布局与拖动前一致。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    # A：把 stats-errors 拖到第一列槽位并正常松手 → 提交
    _move_pointer_to_col(page, "stats-errors", 1.0)
    page.mouse.up()
    committed = _settle(page)
    assert committed["storage"] != initial["storage"], "正常松手应落盘"
    assert committed["storage"] is not None
    assert (
        committed["cards"]["stats-errors"]["geom"]
        != initial["cards"]["stats-errors"]["geom"]
    )
    assert committed["placeholder"] is False and committed["interacting"] is False

    # B：把 stats-success 从最右拖到第一列槽位，跨过两张相邻统计卡（预览已让位）
    mid = _move_pointer_to_col(page, "stats-success", 1.0)
    assert mid["placeholder"] is True, "拖动中应显示占位框"
    assert mid["cards"]["stats-success"]["dragging"] is True
    assert mid["interacting"] is True
    assert (
        mid["cards"]["stats-success"]["rect"]
        != committed["cards"]["stats-success"]["rect"]
    )
    assert _neighbor_geoms_changed(
        committed, mid, "stats-totals", "stats-today", "stats-errors"
    ), "拖动中相邻卡片应让位（几何变化）"
    assert mid["storage"] == committed["storage"], "拖动过程中不得落盘"

    _cancel(page, "stats-success", cancel_kind)
    restored = _settle(page)
    _assert_restored(committed, restored)
    # A 已提交的移动保留：stats-errors 仍在第一列，B 回到原位
    assert (
        restored["cards"]["stats-errors"]["geom"]
        == committed["cards"]["stats-errors"]["geom"]
    )
    assert (
        restored["cards"]["stats-errors"]["geom"]
        != initial["cards"]["stats-errors"]["geom"]
    )

    # 取消后继续松手 / 抬手也不得补交
    page.mouse.up()
    after_up = _settle(page)
    _assert_restored(committed, after_up)


def test_move_commit_persists_and_trailing_lostpointercapture_is_ignored(
    authed_page, base_url: str
):
    """正常 pointerup 仍提交；松手后的 lostpointercapture 不得把已提交的结果撤销。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    mid = _move_pointer_to_col(page, "stats-errors", 1.0)
    assert mid["cards"]["stats-errors"]["dragging"] is True
    assert mid["placeholder"] is True
    assert mid["storage"] == initial["storage"]

    page.mouse.up()
    committed = _settle(page)
    assert committed["storage"] != initial["storage"], "正常松手应落盘"
    assert committed["storage"] is not None
    assert (
        committed["cards"]["stats-errors"]["geom"]
        != initial["cards"]["stats-errors"]["geom"]
    )
    assert committed["cards"]["stats-errors"]["dragging"] is False
    assert committed["placeholder"] is False
    assert committed["interacting"] is False
    assert committed["editing"] is True

    # 落盘后补发一次同 pointerId 的 lostpointercapture：dragState 已清空，必须被忽略
    pointer_id = committed["pointerId"]
    assert pointer_id
    _dispatch_pointer(
        page, "stats-errors", "lostpointercapture", pointer_id, bubbles=False
    )
    after = _settle(page)
    _assert_restored(committed, after)


def test_unexpected_lostpointercapture_cancels_drag(authed_page, base_url: str):
    """未松手却失去捕获（窗口失焦 / 捕获目标被移除等）：按取消处理，不落盘。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    mid = _move_pointer_to_col(page, "stats-success", 1.0)
    assert mid["cards"]["stats-success"]["dragging"] is True
    assert mid["placeholder"] is True

    _cancel(page, "stats-success", "lostpointercapture")
    restored = _settle(page)
    _assert_restored(initial, restored)

    page.mouse.up()
    after_up = _settle(page)
    _assert_restored(initial, after_up)


def test_pointerup_from_other_pointer_is_ignored(authed_page, base_url: str):
    """其它 pointerId 的 pointerup 既不能提交，也不能清掉当前拖动。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    mid = _move_pointer_to_col(page, "stats-success", 1.0)
    pointer_id = mid["pointerId"]
    assert pointer_id

    _dispatch_pointer(page, "stats-success", "pointerup", pointer_id + 7)
    still = _settle(page)
    assert still["cards"]["stats-success"]["dragging"] is True, (
        "异指针 pointerup 不得结束拖动"
    )
    assert still["placeholder"] is True
    assert still["interacting"] is True
    assert still["storage"] == initial["storage"], "异指针 pointerup 不得提交"

    page.keyboard.press("Escape")
    restored = _settle(page)
    _assert_restored(initial, restored)

    page.mouse.up()
    after_up = _settle(page)
    _assert_restored(initial, after_up)


# ========== 指针拉伸 ==========


@pytest.mark.parametrize("cancel_kind", ["pointercancel", "escape"])
def test_resize_cancel_restores_committed_size(
    authed_page, base_url: str, cancel_kind: str
):
    """先提交 A 的拉伸；再拉伸 B 后取消 → A 保留、B 尺寸复原、布局与拖动前一致。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    # A：stats-totals 拉伸为更窄更高并正常松手 → 提交
    _resize_pointer(page, "stats-totals", -220, 60)
    page.mouse.up()
    committed = _settle(page)
    assert committed["storage"] != initial["storage"], "正常松手应落盘"
    assert (
        committed["cards"]["stats-totals"]["geom"]
        != initial["cards"]["stats-totals"]["geom"]
    )

    # B：stats-today 拉伸（预览只改 B 的 --dg-* 与占位框）
    mid = _resize_pointer(page, "stats-today", -220, 60)
    assert mid["placeholder"] is True, "拉伸中应显示占位框"
    assert mid["cards"]["stats-today"]["dragging"] is True
    assert mid["interacting"] is True
    assert (
        mid["cards"]["stats-today"]["geom"] != committed["cards"]["stats-today"]["geom"]
    )
    assert mid["storage"] == committed["storage"], "拉伸过程中不得落盘"

    _cancel(page, "stats-today", cancel_kind)
    restored = _settle(page)
    _assert_restored(committed, restored)
    assert (
        restored["cards"]["stats-totals"]["geom"]
        == committed["cards"]["stats-totals"]["geom"]
    )
    assert (
        restored["cards"]["stats-totals"]["geom"]
        != initial["cards"]["stats-totals"]["geom"]
    )

    page.mouse.up()
    after_up = _settle(page)
    _assert_restored(committed, after_up)


def test_resize_commit_persists(authed_page, base_url: str):
    """正常松手仍提交拉伸结果。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    mid = _resize_pointer(page, "stats-totals", -220, 60)
    assert mid["cards"]["stats-totals"]["dragging"] is True
    assert mid["placeholder"] is True
    assert mid["storage"] == initial["storage"]

    page.mouse.up()
    committed = _settle(page)
    assert committed["storage"] != initial["storage"], "正常松手应落盘"
    assert (
        committed["cards"]["stats-totals"]["geom"]
        != initial["cards"]["stats-totals"]["geom"]
    )
    # 统计卡只能切到预设档位：宽度落在 2/3/4/6 列，高度固定 3 行（120px，不再自由拉高）
    geom = committed["cards"]["stats-totals"]["geom"]
    assert geom[2] in ("2", "3", "4", "6"), geom
    assert geom[3] == "120px", geom
    assert committed["cards"]["stats-totals"]["dragging"] is False
    assert committed["placeholder"] is False
    assert committed["interacting"] is False
    assert committed["editing"] is True


# ========== 单列断点 ==========


@pytest.mark.parametrize("mode", ["move", "resize"])
def test_crossing_single_column_breakpoint_cancels(
    authed_page, base_url: str, mode: str
):
    """拖动 / 拉伸中跨入单列断点：当次操作撤销，12 栏布局保留，不落盘。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    # 单列（768 断点用 760 宽）下的对照布局
    page.set_viewport_size(SINGLE_COLUMN)
    page.wait_for_timeout(700)
    control = _settle(page)
    assert control["editing"] is True

    page.set_viewport_size(WIDE)
    wide = _settle(page)
    _assert_restored(initial, wide, check_active=False)

    if mode == "move":
        mid = _move_pointer_to_col(page, "stats-success", 1.0)
        assert mid["cards"]["stats-success"]["dragging"] is True
    else:
        mid = _resize_pointer(page, "stats-totals", -220, 60)
        assert mid["cards"]["stats-totals"]["dragging"] is True
    assert mid["placeholder"] is True
    assert mid["interacting"] is True
    assert mid["storage"] == wide["storage"]

    # 拖动进行中把视口缩到单列断点以内 → 必须撤销
    page.set_viewport_size(SINGLE_COLUMN)
    page.wait_for_timeout(700)
    restored = _settle(page)
    _assert_restored(control, restored, check_active=False)
    assert (
        restored["cards"]["stats-errors"]["geom"]
        == control["cards"]["stats-errors"]["geom"]
    )
    assert (
        restored["cards"]["stats-totals"]["geom"]
        == control["cards"]["stats-totals"]["geom"]
    )

    # 此时松手不得补交
    page.mouse.up()
    after_up = _settle(page)
    _assert_restored(control, after_up, check_active=False)

    # 回到桌面视口：布局仍是拖动前的 12 栏布局，未被这次操作改写
    page.set_viewport_size(WIDE)
    wide_after = _settle(page)
    _assert_restored(wide, wide_after, check_active=False)
    assert wide_after["storage"] == initial["storage"]


# ========== 键盘拖动 ==========


def test_keyboard_grab_escape_cancels_and_restores_focus(authed_page, base_url: str):
    """键盘抓起卡片并移动后按 Esc：撤销移动、回到抓起前，并把焦点还给把手。"""
    page = authed_page
    _open_dashboard(page, base_url)

    grip_selector = '[data-dashboard-card="stats-totals"] [data-card-drag]'
    page.locator(grip_selector).focus()
    focused = _settle(page)
    assert focused["active"] == "grip:stats-totals", "抓取前焦点应在把手上"

    page.keyboard.press("Enter")
    page.wait_for_timeout(150)
    grabbed = _settle(page)
    assert grabbed["placeholder"] is True, "键盘抓取应显示占位框"
    assert grabbed["cards"]["stats-totals"]["dragging"] is True
    assert grabbed["interacting"] is True
    assert grabbed["storage"] == focused["storage"]

    # 只按一次：再按一次时目标槽位又落回同列，卡片会回到原几何（键盘排序按簇算槽位）
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(250)
    moved = _settle(page)
    assert (
        moved["cards"]["stats-totals"]["geom"]
        != focused["cards"]["stats-totals"]["geom"]
    ), "方向键应移动卡片"
    assert moved["placeholder"] is True
    assert moved["storage"] == focused["storage"], "键盘移动过程中不得落盘"

    page.keyboard.press("Escape")
    restored = _settle(page)
    _assert_restored(focused, restored)
    assert restored["editing"] is True, "Esc 取消键盘拖动后应保持编辑态"
    assert restored["active"] == "grip:stats-totals", "取消后焦点应回到被抓取的把手"


def test_keyboard_grab_enter_commits(authed_page, base_url: str):
    """键盘抓起 → 方向键移动 → Enter 放下：正常提交并落盘。"""
    page = authed_page
    _open_dashboard(page, base_url)

    page.locator('[data-dashboard-card="stats-totals"] [data-card-drag]').focus()
    focused = _settle(page)
    assert focused["active"] == "grip:stats-totals"

    page.keyboard.press("Enter")
    page.wait_for_timeout(150)
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(200)
    page.keyboard.press("Enter")
    committed = _settle(page)

    assert committed["storage"] != focused["storage"], "Enter 放下应落盘"
    assert committed["storage"] is not None
    assert (
        committed["cards"]["stats-totals"]["geom"]
        != focused["cards"]["stats-totals"]["geom"]
    )
    assert committed["cards"]["stats-totals"]["dragging"] is False
    assert committed["placeholder"] is False
    assert committed["interacting"] is False
    assert committed["editing"] is True
    assert committed["active"] == "grip:stats-totals"


# ========== 编辑态关闭卡片 ==========


def test_card_close_button_hides_card_in_edit_mode(authed_page, base_url: str):
    """编辑态点卡片右上角 ×：隐藏该卡片、落盘到 hidden，焦点回到「管理卡片」。"""
    page = authed_page
    initial = _open_dashboard(page, base_url)

    page.click('[data-dashboard-card="stats-totals"] [data-card-close]')
    closed = _settle(page)

    assert closed["cards"]["stats-totals"]["hidden"] is True
    assert closed["editing"] is True
    assert closed["active"] == "#dashboardManageCardsBtn"
    assert closed["storage"] != initial["storage"]
    stored = json.loads(closed["storage"])
    assert "stats-totals" in stored["hidden"]
    assert "stats-totals" in stored["layout"]

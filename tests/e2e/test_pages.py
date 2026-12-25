"""页面渲染 E2E 测试

登录后访问 dashboard / config 页面，验证核心 UI 元素渲染。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def test_dashboard_renders(authed_page, base_url: str):
    """仪表盘页面渲染核心元素"""
    page = authed_page
    page.goto(f"{base_url}/dashboard")
    # 首页常驻 SSE 连接（/api/stats/stream）不会进入空闲，不能用 networkidle
    page.wait_for_load_state("load")

    # 页面 body 存在且有内容
    assert page.locator("body").is_visible()
    body_text = page.locator("body").inner_text()
    assert len(body_text) > 50, f"仪表盘内容为空: {body_text[:100]}"

    # nav 元素存在（桌面端侧栏或移动端导航栏）
    assert page.locator("nav").count() > 0, "导航栏未渲染"


def test_dashboard_scheduler_status_card(authed_page, base_url: str):
    """仪表盘调度器状态卡渲染（新增）"""
    page = authed_page
    page.goto(f"{base_url}/dashboard")
    # 调度器状态卡可能正在异步加载，等待一下
    page.wait_for_timeout(2000)

    # 验证页面不崩溃且有内容
    has_content = page.evaluate(
        """() => {
            return document.body.textContent.length > 100;
        }"""
    )
    assert has_content, "仪表盘内容为空"


def test_config_page_renders(authed_page, base_url: str):
    """配置页渲染核心元素：顶行工具栏 + 全宽配置卡片，无侧栏目录。"""
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("networkidle")

    assert page.locator(".config-toolbar").is_visible(), "配置页顶行工具栏未渲染"
    assert page.locator(".config-main-col").is_visible(), "配置表单主区域未渲染"
    assert (
        page.locator(
            ".config-sidebar, .config-page-toc, #config-page-toc-links, "
            "#config-mobile-toc, #config-mobile-bar"
        ).count()
        == 0
    ), "目录 / 侧栏 UI 应已移除"

    # 配置卡片存在（至少有账号配置段）
    cards = page.locator(".card, .config-card, [data-section]")
    assert cards.count() > 0, "配置页无配置卡片"


def test_config_page_toolbar_controls(authed_page, base_url: str):
    """顶行工具栏提供唯一高级设置开关与横向还原点导出 / 导入操作。"""
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("networkidle")

    toolbar = page.locator(".config-toolbar")
    assert toolbar.is_visible()
    assert page.locator("#config-show-advanced").is_visible()
    assert page.locator("[data-config-advanced-toggle]").count() == 1
    assert page.locator('label[for="config-show-advanced"]').inner_text().strip() == (
        "显示高级设置"
    )
    assert toolbar.get_by_role("button", name="导出还原点").is_visible()
    assert toolbar.get_by_role("button", name="导入还原点").is_visible()


def test_config_page_save_button(authed_page, base_url: str):
    """配置页已改为自动保存：不渲染手动保存按钮与右下角胶囊，仅保留常驻失败提示位。"""
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => !!window.ConfigPageUI && !!window.ConfigForm",
        timeout=10000,
    )

    assert page.locator("#config-autosave-status").count() == 0, (
        "右下角自动保存胶囊应已移除"
    )
    assert page.locator("#config-save-status").count() == 0, (
        "正常加载时不应出现失败提示"
    )
    assert page.locator("#save-config").count() == 0
    assert page.locator('button[onclick="saveConfig()"]').count() == 0
    assert page.locator("[data-action='save']").count() == 0
    visible_manual_save = page.evaluate(
        """() => Array.from(document.querySelectorAll('button')).filter((el) => {
            const style = getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return style.display !== 'none' && style.visibility !== 'hidden'
                && rect.width > 0
                && (el.textContent || '').includes('保存配置');
        }).length"""
    )
    assert visible_manual_save == 0, "自动保存改造后不应再出现手动保存按钮"
    hooks = page.evaluate(
        """() => {
            const ui = window.ConfigPageUI || {};
            return ['flushAutoSave', 'pauseAutoSave', 'resumeAutoSave', 'retryAutoSave']
                .every((name) => typeof ui[name] === 'function');
        }"""
    )
    assert hooks, "自动保存控制入口未初始化"


def test_notification_rule_modal(authed_page, base_url: str):
    """通知规则编辑模态框可打开"""
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("networkidle")

    # 查找"新增规则"或类似按钮
    add_rule_btn = page.locator(
        "button:has-text('规则'), button:has-text('通知')"
    ).first
    if add_rule_btn.is_visible():
        add_rule_btn.click()
        page.wait_for_timeout(1000)

        # 这里仅验证点击不会导致页面崩溃
        assert page.locator("body").is_visible()

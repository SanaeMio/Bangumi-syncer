"""插件中心启停与配置页引导 E2E。"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def _wait_bootstrap_modal(locator, *, shown: bool) -> None:
    """等 Bootstrap 入场/离场动画结束。入场未完成时 hide() 会被忽略。"""
    locator.evaluate(
        """(el, shown) => new Promise((resolve) => {
            const inst = window.bootstrap && window.bootstrap.Modal.getInstance(el);
            const event = shown ? 'shown.bs.modal' : 'hidden.bs.modal';
            const ready = () => {
                if (!inst) return !shown;
                if (inst._isTransitioning) return false;
                return shown ? !!inst._isShown : !inst._isShown;
            };
            if (ready()) {
                resolve();
                return;
            }
            el.addEventListener(event, () => resolve(), { once: true });
            if (ready()) resolve();
        })""",
        shown,
        timeout=8000,
    )


def test_plugins_page_lists_builtin_and_toggles_feiniu(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins")
    page.wait_for_load_state("load")
    page.wait_for_selector(".plugin-card", timeout=10000)
    expect(page.locator(".plugins-section")).not_to_have_count(0)
    expect(page.locator(".plugin-icon img").first).to_be_visible()
    expect(page.get_by_text("飞牛影视", exact=True)).to_be_visible()
    card = page.locator(".plugin-card").filter(has_text="飞牛影视").first
    toggle = card.locator('[data-act="toggle"]')
    expect(toggle).to_be_visible()
    before = toggle.get_attribute("aria-checked") == "true"
    with page.expect_response(
        lambda r: (
            "/api/plugins/builtin-feiniu/enable" in r.url and r.request.method == "POST"
        ),
        timeout=8000,
    ) as resp_info:
        toggle.click()
    assert resp_info.value.ok
    expect(toggle).to_have_attribute("aria-checked", "false" if before else "true")


def test_plugin_center_settings_and_manual_install(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins")
    page.wait_for_selector(".plugin-card", timeout=10000)
    expect(page.locator("#pluginSettingsBtn")).to_be_hidden()
    page.locator('[data-tab="market"]').click()
    expect(page.locator("#pluginSettingsBtn")).to_be_visible()
    page.locator("#pluginSettingsBtn").click()
    settings = page.locator("#pluginSettingsModal")
    expect(settings).to_be_visible()
    expect(settings.get_by_text("加载社区插件")).to_be_visible()
    expect(settings.get_by_text("目录缓存（秒）")).to_be_visible()
    _wait_bootstrap_modal(settings, shown=True)
    settings.get_by_role("button", name="取消").click()
    _wait_bootstrap_modal(settings, shown=False)
    expect(settings).to_be_hidden()
    expect(page.locator("#pluginManualInstallBtn")).to_be_visible()
    page.locator("#pluginManualInstallBtn").click()
    install = page.locator("#pluginInstallModal")
    expect(install).to_be_visible()
    expect(install.locator("#pluginSource")).to_be_visible()


def test_config_page_hints_plugin_center(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("load")
    hint = page.locator("#configPluginHint")
    expect(hint).to_be_visible()
    expect(hint.get_by_role("link", name="打开插件中心")).to_be_visible()
    expect(page.get_by_text("加载总结任务失败")).to_have_count(0)


def test_plugin_cards_show_authors(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins")
    page.wait_for_selector(".plugin-card", timeout=10000)
    trakt = page.locator(".plugin-card").filter(has_text="Trakt").first
    expect(trakt.locator(".plugin-icon img")).to_be_visible()
    expect(trakt.locator(".plugin-origin")).to_have_text("内置")
    expect(trakt).to_have_class(re.compile(r"\bis-off\b"))
    expect(trakt.locator(".plugin-card__byline")).to_have_text("SanaeMio、LFlops 等2人")
    expect(trakt.locator(".plugin-card__byline")).to_have_attribute(
        "title", "SanaeMio、LFlops、wan0ge、kasuha07"
    )

    plex = page.locator(".plugin-card").filter(has_text="Plex").first
    expect(plex.locator(".plugin-card__byline")).to_have_text("SanaeMio")
    expect(plex.locator(".plugin-origin")).to_have_text("内置")

    expect(trakt.get_by_role("link", name="配置")).to_be_visible()
    trakt.get_by_role("link", name="配置").click()
    page.wait_for_url(re.compile(r".*/trakt/config/?$"), timeout=10000)
    expect(page.locator('.sidebar-nav [data-nav-id="config"]')).not_to_have_class(
        re.compile(r"\bactive\b")
    )
    expect(page.locator('.sidebar-nav [data-nav-id="trakt"]')).to_have_class(
        re.compile(r"\bactive\b")
    )

    page.goto(f"{base_url}/plugins")
    page.wait_for_selector(".plugin-card", timeout=10000)
    plex = page.locator(".plugin-card").filter(has_text="Plex").first
    expect(plex).not_to_have_class(re.compile(r"\bis-off\b"))
    expect(plex.locator(".plugin-card__cfg")).to_have_text("配置")
    plex.get_by_role("link", name="配置").click()
    page.wait_for_url(re.compile(r".*/plugins/builtin-plex/config/?$"), timeout=10000)
    expect(page.locator("#pluginConfigPage")).to_be_visible()
    expect(page.locator('.sidebar-nav [data-nav-id="plugins"]')).to_have_class(
        re.compile(r"\bactive\b")
    )

    page.goto(f"{base_url}/plugins")
    page.wait_for_selector(".plugin-card", timeout=10000)
    in_app = page.locator(".plugin-card").filter(has_text="站内信").first
    expect(in_app.get_by_role("link", name="配置")).to_have_count(0)
    expect(in_app.get_by_role("button", name="详情")).to_have_count(0)
    in_app.locator(".plugin-card__name").click()
    modal = page.locator("#pluginSheetModal")
    expect(modal).to_be_visible()
    expect(
        modal.locator("#pluginSheetFoot").get_by_role("link", name="配置")
    ).to_have_count(0)
    expect(modal.get_by_text("这个插件没有需要配置的选项")).to_have_count(0)
    expect(modal.get_by_role("button", name="说明")).to_be_visible()
    expect(modal.get_by_role("button", name="更新日志")).to_be_visible()
    docs = modal.locator("#pluginSheetDocs")
    expect(docs).to_contain_text("顶栏")
    modal.get_by_role("button", name="更新日志").click()
    expect(docs).to_contain_text("1.0.0")


def test_market_empty_does_not_duplicate_install_buttons(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins")
    page.wait_for_selector(".plugin-card", timeout=10000)
    page.locator('[data-tab="market"]').click()
    expect(page.locator("#pluginManualInstallBtn")).to_be_visible()
    expect(page.locator("#pluginSettingsBtn")).to_be_visible()
    empty = page.locator("#pluginMarketEmpty")
    expect(empty.get_by_role("button", name="手动安装")).to_have_count(0)
    expect(empty.get_by_role("button", name="高级")).to_have_count(0)
    expect(page.locator("#pluginManualInstallBtn")).to_have_count(1)


def test_notifier_query_and_channel_config_page(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins?cat=notifier")
    page.wait_for_selector(".plugin-card", timeout=10000)
    expect(page.locator(".plugin-card").filter(has_text="Webhook 通知")).to_be_visible()
    expect(page.locator(".plugin-card").filter(has_text="Plex")).to_have_count(0)
    webhook = page.locator(".plugin-card").filter(has_text="Webhook 通知").first
    expect(webhook.get_by_role("link", name="配置")).to_be_visible()
    webhook.get_by_role("link", name="配置").click()
    page.wait_for_url(
        re.compile(r".*/plugins/builtin-notify-webhook/config/?$"), timeout=10000
    )
    expect(page.locator("#pluginConfigPage")).to_have_attribute(
        "data-channel-kind", "webhook"
    )
    expect(page.locator("#channel-webhook-list")).to_be_visible()
    expect(page.get_by_role("button", name="添加配置")).to_be_visible()
    expect(page.get_by_role("link", name="通知规则")).to_be_visible()
    expect(page.get_by_text("已有渠道会原样保留")).to_be_visible()


def test_disabled_plugin_page_guides_back(authed_page, base_url: str):
    page = authed_page
    page.request.post(
        f"{base_url}/api/plugins/builtin-trakt/enable",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"enabled": False}),
    )
    page.goto(f"{base_url}/plugins/builtin-trakt/")
    page.wait_for_load_state("load")
    expect(page.get_by_text("当前未启用")).to_be_visible()
    expect(page.get_by_role("link", name="去插件中心")).to_be_visible()

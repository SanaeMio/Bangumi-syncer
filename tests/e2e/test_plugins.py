"""插件中心启停与配置页引导 E2E。"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def test_plugins_page_lists_builtin_and_toggles_feiniu(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/plugins")
    page.wait_for_load_state("load")
    page.wait_for_selector(".plugin-card", timeout=10000)
    expect(page.get_by_text("飞牛影视", exact=True)).to_be_visible()
    card = page.locator(".plugin-card").filter(has_text="飞牛影视").first
    toggle = card.locator('[data-act="toggle"]')
    expect(toggle).to_be_visible()
    with page.expect_response(
        lambda r: (
            "/api/plugins/builtin-feiniu/enable" in r.url and r.request.method == "POST"
        ),
        timeout=8000,
    ) as resp_info:
        toggle.click()
    assert resp_info.value.ok


def test_config_page_hints_plugin_center(authed_page, base_url: str):
    page = authed_page
    page.goto(f"{base_url}/config")
    page.wait_for_load_state("load")
    hint = page.locator("#configPluginHint")
    expect(hint).to_be_visible()
    expect(hint.get_by_role("link", name="打开插件中心")).to_be_visible()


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

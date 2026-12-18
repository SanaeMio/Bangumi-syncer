"""Trakt 授权成功只消费一次：同一次授权不会让配置页刷新多次。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _open_trakt_config(page, base_url: str) -> None:
    page.goto(f"{base_url}/trakt/config")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => window.traktConfigPage && typeof window.traktConfigPage.handleAuthSuccess === 'function'"
    )


def test_trakt_auth_success_consumed_once(authed_page, base_url: str):
    """旧弹窗直调 + 多次 postMessage 同时到达，只刷新一次配置。"""
    page = authed_page
    _open_trakt_config(page, base_url)
    # 等初始化时 loadConfig 的 GET 完成
    page.wait_for_timeout(800)

    config_gets: list[str] = []

    def on_request(request):
        if request.method == "GET" and request.url.split("?")[0].endswith(
            "/api/trakt/config"
        ):
            config_gets.append(request.url)

    page.on("request", on_request)

    # 模拟：旧版子窗口直接调用全局函数 + 新/旧窗口 postMessage 重复到达
    page.evaluate(
        """() => {
            window.handleTraktAuthSuccess();
            const data = { type: 'trakt_auth_success', timestamp: Date.now() };
            window.dispatchEvent(new MessageEvent('message', { data, origin: window.location.origin }));
            window.dispatchEvent(new MessageEvent('message', { data, origin: window.location.origin }));
            window.handleTraktAuthSuccess();
        }"""
    )
    # handleAuthSuccess 延迟 1000ms 才 loadConfig
    page.wait_for_timeout(1700)

    assert len(config_gets) == 1, f"授权成功应只刷新一次，实际 {len(config_gets)} 次"


def test_trakt_auth_success_template_only_posts_message(authed_page, base_url: str):
    """auth_success 页面只 postMessage，不再直接调用 opener 的全局 handler。"""
    page = authed_page
    response = page.request.get(f"{base_url}/trakt/auth/success")
    assert response.ok
    html = response.text()
    assert "postMessage" in html
    assert "trakt_auth_success" in html
    # 无 opener 时仍应静默跳过
    assert "window.opener && !window.opener.closed" in html
    # 直接调用路径已移除，避免与新页面 message 监听双重触发
    assert "handleTraktAuthSuccess" not in html

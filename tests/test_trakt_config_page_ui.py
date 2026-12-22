"""Trakt 配置页（/trakt/config）前端重构回归测试。

覆盖页面标题与介绍移除、区块顺序、同步历史卡片清理、问号 tooltip 与
凭证模式等高布局；保持表单 id/name 与脚本绑定不变。
"""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _REPO_ROOT / "templates" / "trakt" / "config.html"
_CSS = _REPO_ROOT / "static" / "css" / "trakt-config.css"
_JS = _REPO_ROOT / "static" / "js" / "trakt" / "config.js"


def _template() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def _css() -> str:
    return _CSS.read_text(encoding="utf-8")


def _js() -> str:
    return _JS.read_text(encoding="utf-8")


def test_page_title_and_intro_updated():
    html = _template()
    assert "{% block title %}Trakt 同步 - Bangumi Syncer{% endblock %}" in html
    assert "{% block page_title %}Trakt 同步{% endblock %}" in html
    assert "Trakt.tv 配置" not in html
    assert "app-page-intro" not in html
    assert "配置 Trakt.tv 数据同步到 Bangumi" not in html


def test_sections_reordered_from_connection_to_controls_to_config():
    html = _template()
    markers = (
        "<!-- 连接状态卡片 -->",
        "<!-- 同步控制卡片 -->",
        "<!-- 凭证模式卡片 -->",
        "<!-- API 配置卡片（仅 API 应用模式下显示） -->",
        "<!-- Bearer 凭证卡片（仅 Bearer 模式下显示） -->",
        "<!-- 其他配置卡片 -->",
    )
    positions = [html.index(marker) for marker in markers]
    assert positions == sorted(positions)


def test_form_contract_ids_are_preserved():
    html = _template()
    for element_id in (
        "connection-status",
        "connection-details",
        "auth-button",
        "disconnect-button",
        "sync-status",
        "sync-details",
        "manual-sync-button",
        "full-sync-button",
        "auth-mode-form",
        "auth-type-oauth",
        "auth-type-bearer",
        "auth-mode-hint",
        "api-config-card",
        "api-config-form",
        "client-id",
        "client-secret",
        "clear-client-secret-wrap",
        "clear-client-secret",
        "redirect-uri",
        "copy-redirect-uri",
        "redirect-uri-preview",
        "bearer-cred-card",
        "bearer-cred-form",
        "bearer-refresh-token",
        "bearer-status-info",
        "email-login-btn",
        "sync-config-form",
        "sync-enabled",
        "sync-interval",
        "sync-history",
        "sync-filter-enabled",
        "authModal",
        "email-login-modal",
    ):
        assert f'id="{element_id}"' in html, element_id
    for field_name in (
        'name="auth_type"',
        'name="client_id"',
        'name="client_secret"',
        'name="clear_client_secret"',
        'name="redirect_uri"',
        'name="refresh_token"',
        'name="enabled"',
        'name="sync_interval"',
        'name="sync_history"',
        'name="sync_filter_enabled"',
    ):
        assert field_name in html, field_name


def test_sync_control_card_has_no_nested_panel():
    """同步控制卡片正文直接呈现状态、指标与按钮，不再嵌套带背景/边框的面板。"""
    html = _template()
    css = _css()
    assert "trakt-sync-panel" not in html
    assert "trakt-sync-panel" not in css

    sync_card = html.split("<!-- 同步控制卡片 -->", 1)[1].split(
        "<!-- 凭证模式卡片 -->", 1
    )[0]
    for marker in (
        'id="sync-status"',
        'id="sync-details"',
        'id="manual-sync-button"',
        'id="full-sync-button"',
        "trakt-sync-card__body",
    ):
        assert marker in sync_card, marker

    body = css.split(".trakt-sync-card__body {", 1)[1].split("}", 1)[0]
    assert "display: flex;" in body
    assert "border" not in body
    assert "background" not in body
    assert "padding" not in body

    # 状态色与减少动效降级仍作用于卡片内的状态元素
    assert ".trakt-sync-card .status-connected" in css
    assert ".trakt-sync-card .status-pending" in css
    assert ".trakt-sync-card .status-connected::before" in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_three_config_groups_are_separate_cards():
    """凭证模式 / 应用参数与回调 / 其他配置三组独立成卡，字段与保存入口保留。"""
    html = _template()
    credential_at = html.index("<!-- 凭证模式卡片 -->")
    api_at = html.index("<!-- API 配置卡片（仅 API 应用模式下显示） -->")
    other_at = html.index("<!-- 其他配置卡片 -->")
    assert credential_at < api_at < other_at
    assert "</i>凭证模式" in html
    assert "</i>应用参数与回调" in html
    assert "</i>其他配置" in html
    assert "</i>同步配置" not in html

    other_card = html.split("<!-- 其他配置卡片 -->", 1)[1]
    for marker in (
        'id="sync-config-form"',
        'name="enabled"',
        'name="sync_interval"',
        'id="sync-history"',
        'name="sync_filter_enabled"',
        'id="sync-filter-enabled"',
        "保存其他配置",
    ):
        assert marker in other_card, marker


def test_sync_history_card_and_dom_removed():
    html = _template()
    for marker in (
        "同步历史",
        "refresh-history",
        "sync-history-table",
        "sync-history-body",
        "sync-history-loading",
        "syncHistoryDetailModal",
        "sync-history-detail-content",
        "table-utils.js",
    ):
        assert marker not in html, marker


def test_sync_history_js_cleaned_up():
    js = _js()
    for marker in (
        "loadSyncHistory",
        "updateSyncHistoryDisplay",
        "setSyncHistoryLoading",
        "showSyncHistoryDetail",
        "syncHistoryDetailModal",
        "refresh-history",
        "bindAppTableMobileRowClick",
        "/api/records",
    ):
        assert marker not in js, marker


def test_notes_replaced_by_accessible_tooltips():
    html = _template()
    assert "trakt-sync-panel__note" not in html
    assert "trakt-auth-mode__note" not in html
    assert "bi-info-circle" not in html

    sync_tip = "默认增量同步；需要同步授权前的历史记录时使用「全量同步」。"
    auth_tip = (
        "两种模式互斥且数据域不同："
        "API 应用需先在下方「应用参数与回调」填写后重新授权；"
        "Bearer 需在下方「Bearer 凭证」填写。"
    )
    for tip in (sync_tip, auth_tip):
        assert f'title="{tip}"' in html
        assert f'aria-label="{tip}"' in html

    # 两个 tooltip 紧跟对应卡片标题，且具备键盘聚焦与统一样式类
    assert html.index("同步控制") < html.index(sync_tip)
    assert html.index("凭证模式") < html.index(auth_tip)
    assert html.count('data-bs-toggle="tooltip"') >= 4
    assert html.count('data-bs-custom-class="trakt-help-tooltip"') >= 2
    assert html.count('tabindex="0"') >= 2

    css = _css()
    assert ".trakt-sync-panel__note" not in css
    assert ".trakt-auth-mode__note" not in css
    trigger = css.split(".trakt-tooltip-trigger {", 1)[1].split("}", 1)[0]
    assert "display: inline-flex;" in trigger
    assert ".trakt-tooltip-trigger:focus-visible" in css
    tooltip = css.split(".trakt-help-tooltip .tooltip-inner {", 1)[1].split("}", 1)[0]
    assert "white-space: normal;" in tooltip
    assert "text-align: left;" in tooltip
    assert "max-width: min(27rem, calc(100vw - 2rem));" in tooltip


def test_auth_mode_cards_equal_height_and_button_centered():
    html = _template()
    assert 'class="trakt-auth-mode__row"' in html
    assert html.index("trakt-auth-mode__row") < html.index(
        'class="trakt-auth-mode__actions"'
    )
    assert "trakt-auth-mode__main" not in html

    css = _css()
    row = css.split(".trakt-auth-mode__row {", 1)[1].split("}", 1)[0]
    assert "align-items: center;" in row
    assert "flex-wrap: wrap;" in row

    choices = css.split(".trakt-auth-mode__choices {", 1)[1].split("}", 1)[0]
    assert "display: grid;" in choices
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in choices
    assert "align-items: stretch;" in choices

    card = css.split(".trakt-auth-mode__choices .form-check {", 1)[1].split("}", 1)[0]
    assert "height: 100%;" in card

    assert "@media (max-width: 991.98px)" in css
    assert "@media (max-width: 575.98px)" in css
    mobile = css.split("@media (max-width: 575.98px)", 1)[1]
    assert "grid-template-columns: 1fr;" in mobile

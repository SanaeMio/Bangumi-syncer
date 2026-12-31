"""插件中心页面与动效契约。"""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent


def test_plugins_page_has_tabs_and_empty_market():
    html = (_REPO / "templates/plugins.html").read_text(encoding="utf-8")
    assert 'data-tab="installed"' in html
    assert 'data-tab="market"' in html
    assert "plugins.css" in html
    assert "plugins.js" in html
    assert "从 GitHub 安装" in html
    assert "https://github.com/所有者/仓库" in html
    assert 'id="pluginMarketEmpty"' in html
    assert 'id="pluginConfigModal"' in html


def test_plugins_js_and_css_exist():
    assert (_REPO / "static/js/plugins.js").is_file()
    css = (_REPO / "static/css/plugins.css").read_text(encoding="utf-8")
    js = (_REPO / "static/js/plugins.js").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css
    assert "plugin-origin" in css
    assert "plugin-card__byline" in css
    assert "plugin-card__sum" in css
    assert "plugins-hint" in css
    assert "plugins-switch" in css
    assert "plugin-icon" in css
    assert "plugins-section" in css
    html = (_REPO / "templates/plugins.html").read_text(encoding="utf-8")
    assert "plugins-market" in html
    assert "plugins-switch" in html
    assert "openPluginConfig" in js
    assert 'data-act="config"' in js
    assert "iconHtml" in js
    assert "plugins-section" in js
    assert "等" in js and "人" in js


def test_plugins_js_not_loaded_from_base_template():
    base = (_REPO / "templates/base.html").read_text(encoding="utf-8")
    assert "plugins.js" not in base


def test_plugins_page_has_permission_modal():
    html = (_REPO / "templates/plugins.html").read_text(encoding="utf-8")
    assert 'id="pluginPermModal"' in html
    assert "确认插件权限" in html


def test_plugin_disabled_guide_page():
    html = (_REPO / "templates/plugin_disabled.html").read_text(encoding="utf-8")
    assert "插件中心" in html


def test_nav_registry_includes_plugin_center():
    from app.core.navigation_registry import NAV_GROUPS, registered_nav_items

    assert "plugins" in NAV_GROUPS
    ids = {item.id for item in registered_nav_items()}
    assert "plugins" in ids

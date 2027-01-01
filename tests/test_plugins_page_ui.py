"""插件中心页面与动效契约。"""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent


def test_plugins_page_has_tabs_and_empty_market():
    html = (_REPO / "templates/plugins.html").read_text(encoding="utf-8")
    assert 'data-tab="installed"' in html
    assert 'data-tab="market"' in html
    assert "plugins.css" in html
    assert "plugins.js" in html
    assert 'id="pluginManualInstallBtn"' in html
    assert "手动安装" in html
    assert 'id="pluginInstallModal"' in html
    assert "https://github.com/所有者/仓库" in html
    assert 'id="pluginMarketEmpty"' in html
    assert 'id="pluginSheetModal"' in html
    assert 'id="pluginSheetTitle"' in html
    assert 'id="pluginSettingsBtn"' in html
    assert "社区发现设置" in html
    assert ">系统<" not in html
    assert "plugins-install" not in html
    assert "高级" in html
    assert "pluginSettingsBtn" in html
    assert "d-none" in html


def test_plugins_js_and_css_exist():
    assert (_REPO / "static/js/plugins.js").is_file()
    css = (_REPO / "static/css/plugins.css").read_text(encoding="utf-8")
    js = (_REPO / "static/js/plugins.js").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css
    assert "plugin-origin" in css
    assert "plugin-card__byline" in css
    assert "plugin-card__sum" in css
    assert "plugin-card__foot" in css
    assert "plugins-hint" in css
    assert "plugins-switch" in css
    assert "plugin-icon" in css
    assert "plugin-switch" in css
    assert "plugins-section" in css
    assert "plugins-head" in css
    assert "plugins-switch__thumb" in css
    assert "plugins-stage" in css
    assert "plugins-cats__thumb" in css
    assert "plugins-cats__track" in css
    assert "plugin-pane-in" in css
    html = (_REPO / "templates/plugins.html").read_text(encoding="utf-8")
    assert "plugins-market" in html
    assert "plugins-switch" in html
    assert "openPluginDetail" in js
    assert "openMarketSheet" in js
    assert "plugin-sheet" in css
    assert "配置" in js
    assert "fillDocs" in js
    assert "plugin-sheet__tab" in css
    assert "更新日志" in js
    assert "iconHtml" in js
    assert "apple-touch-icon.png" in js
    assert "plugin-switch" in js
    assert "plugins-section" in js
    assert "等" in js and "人" in js
    assert "pluginInstallModal" in js
    assert "bindPluginConfigPage" in js
    assert 'data-act="config"' in js
    assert "plugin-card__cfg" in js
    assert "plugin-card__cfg" in css
    assert "#pluginConfigPage.is-enter" in css
    assert "btn-outline-secondary plugin-card__cfg" in js
    assert "is-off" in js
    assert "is-off" in css
    assert "plugins-hint__acts" in css
    assert "显示高级选项" in js
    assert "打开配置管理" not in js
    assert "通知渠道请在「配置管理」里添加。" not in js
    assert "textarea' || type === 'json' || type === 'object_list'" not in js
    assert 'data-act="detail"' not in js
    assert "playCardFlip" in js
    assert "打开工作台" not in js
    assert ">详情<" not in js
    assert "正在加载插件" in html
    assert "swapPanes" in js
    assert "syncCatThumb" in js
    assert "plugins-head" in html
    assert "pluginsHead" in html
    assert "plugins-head__extra" in html
    assert "plugins-head__extra" in css
    assert 'id="pluginCats"' in html
    assert ".plugins-page.is-market .plugins-cats" in css
    assert "padding-left: 0 !important" in css
    assert "playPaneEnter" not in js
    assert "catThumbReady" in js
    assert ".form-control.plugins-search__input" in css
    assert "applyPluginQuery" in js
    assert "点「手动安装」" in js
    assert "右上角「手动安装」" not in js
    assert "marketEmptyActs" not in js
    assert "hideBsModal" in js
    assert 'id="pluginSettingsCancel"' in html


def test_plugin_config_page_template():
    html = (_REPO / "templates/plugin_config.html").read_text(encoding="utf-8")
    assert 'id="pluginConfigPage"' in html
    assert 'id="pluginConfigFields"' in html
    assert 'id="btnPluginConfigSave"' in html
    assert 'id="pluginConfigFooter"' in html
    assert "返回插件中心" in html
    assert "放弃更改" in html
    assert "立即启用" in html
    assert "plugin-config-lead" in html
    assert "data-channel-kind" in html
    assert "_channel_webhook.html" in html
    assert "notification.js" in html
    assert "plugins.js" in html
    assert "通知规则" in html
    assert "is-enter" in html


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


def test_summary_jobs_skip_when_list_missing():
    js = (_REPO / "static/js/config/summary.js").read_text(encoding="utf-8")
    assert "if (!document.getElementById('summary-jobs-list')) return" in js

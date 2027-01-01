"""侧栏当前页高亮：精确匹配，避免 /trakt/config 误亮 /config。"""

from app.core.navigation_registry import (
    NavItem,
    nav_groups,
    nav_href_is_active,
    register_nav,
    unregister_nav,
)


def test_trakt_config_does_not_activate_config_page(monkeypatch):
    monkeypatch.setattr("app.core.public_url.get_public_base_path", lambda: "")
    assert nav_href_is_active("/trakt/config", "/trakt/config")
    assert not nav_href_is_active("/trakt/config", "/config")
    assert nav_href_is_active("/config", "/config")
    assert not nav_href_is_active("/config", "/trakt/config")


def test_nav_active_strips_trailing_slash(monkeypatch):
    monkeypatch.setattr("app.core.public_url.get_public_base_path", lambda: "")
    assert nav_href_is_active("/plugins/", "/plugins")
    assert nav_href_is_active("/plugins/builtin-summary/", "/plugins/builtin-summary/")


def test_plugin_config_page_highlights_plugin_center(monkeypatch):
    monkeypatch.setattr("app.core.public_url.get_public_base_path", lambda: "")
    assert nav_href_is_active("/plugins/builtin-plex/config", "/plugins")
    assert not nav_href_is_active("/plugins/builtin-summary/", "/plugins")
    assert not nav_href_is_active("/trakt/config", "/plugins")
    assert not nav_href_is_active("/plugins/builtin-plex/config", "/config")


def test_nav_active_with_public_prefix(monkeypatch):
    monkeypatch.setattr("app.core.public_url.get_public_base_path", lambda: "/Bangumi")
    assert nav_href_is_active("/Bangumi/trakt/config", "/trakt/config")
    assert not nav_href_is_active("/Bangumi/trakt/config", "/config")
    assert nav_href_is_active("/Bangumi/config", "/config")
    assert nav_href_is_active("/Bangumi/plugins/builtin-plex/config", "/plugins")
    assert not nav_href_is_active("/Bangumi/plugins/builtin-summary", "/plugins")


def test_nav_groups_keeps_hidden_item_on_its_page():
    item = NavItem(
        id="tmp-hidden-nav",
        title="Hidden",
        href="/tmp-hidden-nav",
        icon="grid",
        group="debug",
        visible=False,
    )
    register_nav(item)
    try:
        hidden_ids = {row.id for group in nav_groups() for row in group.items}
        assert "tmp-hidden-nav" not in hidden_ids
        shown_ids = {
            row.id for group in nav_groups("/tmp-hidden-nav") for row in group.items
        }
        assert "tmp-hidden-nav" in shown_ids
        config_ids = {row.id for group in nav_groups("/config") for row in group.items}
        assert "tmp-hidden-nav" not in config_ids
    finally:
        unregister_nav("tmp-hidden-nav")


def test_base_template_uses_nav_active_helper():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "templates" / "base.html").read_text(
        encoding="utf-8"
    )
    assert "nav_href_is_active(request.url.path, item.href)" in html
    assert "request.url.path.endswith(item.href)" not in html

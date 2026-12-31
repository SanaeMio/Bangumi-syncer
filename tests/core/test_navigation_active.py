"""侧栏当前页高亮：精确匹配，避免 /trakt/config 误亮 /config。"""

from app.core.navigation_registry import nav_href_is_active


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


def test_nav_active_with_public_prefix(monkeypatch):
    monkeypatch.setattr("app.core.public_url.get_public_base_path", lambda: "/Bangumi")
    assert nav_href_is_active("/Bangumi/trakt/config", "/trakt/config")
    assert not nav_href_is_active("/Bangumi/trakt/config", "/config")
    assert nav_href_is_active("/Bangumi/config", "/config")


def test_base_template_uses_nav_active_helper():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "templates" / "base.html").read_text(
        encoding="utf-8"
    )
    assert "nav_href_is_active(request.url.path, item.href)" in html
    assert "request.url.path.endswith(item.href)" not in html

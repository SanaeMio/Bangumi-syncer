"""内置插件默认启停与清单契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.plugins.loader import discover_builtin
from app.plugins.models import PluginOrigin
from app.plugins.sdk import PLUGIN_API_VERSION
from app.plugins.versioning import satisfies_range

DEFAULT_ON = {
    "builtin-plex",
    "builtin-emby",
    "builtin-jellyfin",
    "builtin-custom",
    "builtin-bangumi-data",
    "builtin-notify-in-app",
    "builtin-bangumi-replay",
}

DEFAULT_OFF = {
    "builtin-feiniu",
    "builtin-fongmi",
    "builtin-trakt",
    "builtin-bangumi-archive",
    "builtin-llm-match",
    "builtin-notify-webhook",
    "builtin-notify-email",
    "builtin-notify-wecom",
    "builtin-notify-dingtalk",
    "builtin-summary",
    "builtin-airing-today",
}


@pytest.mark.asyncio
async def test_discover_preserves_enabled_runtime():
    from app.plugins.manager import PluginManager

    mgr = PluginManager()
    await mgr.discover()
    plugin_id = "builtin-custom"
    try:
        await mgr.enable(plugin_id, persist=False)
        assert mgr.is_enabled(plugin_id)
        instance = mgr.get_runtime(plugin_id).instance
        await mgr.discover()
        assert mgr.is_enabled(plugin_id)
        assert mgr.get_runtime(plugin_id).instance is instance
    finally:
        await mgr.disable(plugin_id, persist=False)


def test_eighteen_builtin_plugins():
    items = discover_builtin()
    ids = {manifest.id for manifest, _path in items}
    assert len(ids) == 18
    assert ids == DEFAULT_ON | DEFAULT_OFF


def test_builtin_ids_and_api_version():
    for manifest, path in discover_builtin():
        assert manifest.id.startswith("builtin-")
        assert path.name
        assert (path / "plugin.json").is_file()
        assert satisfies_range(PLUGIN_API_VERSION, manifest.api_version)
        expected = manifest.id in DEFAULT_ON
        assert manifest.default_enabled is expected, manifest.id
        assert manifest.version == "1.0.0", manifest.id


def test_builtin_packages_live_under_app_plugins():
    root = Path("app/plugins/builtin").resolve()
    for _manifest, path in discover_builtin():
        assert path.resolve().is_relative_to(root)


def test_decorate_item_origin_label():
    from app.api.plugins import _decorate_item

    assert (
        _decorate_item({"id": "builtin-x", "origin": "builtin"})["origin_label"]
        == "内置"
    )
    assert (
        _decorate_item({"id": "community-x", "origin": "community"})["origin_label"]
        == "社区"
    )


def test_trakt_schema_covers_app_credentials():
    from app.plugins.builtin.trakt.plugin import Plugin

    names = [field.name for field in Plugin.config_schema.fields]
    assert "client_id" in names
    assert "client_secret" in names
    assert "redirect_uri" in names


def test_community_cannot_use_builtin_prefix():
    from pydantic import ValidationError

    from app.plugins.models import PluginManifest

    try:
        PluginManifest(
            id="community-ok",
            name="x",
            version="1.0.0",
            category="utility",
            api_version=">=1.0,<2.0",
            permissions=[],
            config_version=1,
        )
    except ValidationError:
        raise
    assert PluginOrigin.community.value == "community"

"""SDK 公开面与权限校验。"""

from app.plugins.models import (
    PluginCategory,
    PluginManifest,
    PluginOrigin,
    PluginPermission,
)
from app.plugins.sdk import (
    PLUGIN_API_VERSION,
    PermissionDenied,
    PluginBase,
    PluginContext,
)


def _manifest(**extra) -> PluginManifest:
    data = {
        "id": "demo-plugin",
        "name": "Demo",
        "version": "1.0.0",
        "category": PluginCategory.utility,
        "api_version": ">=1.0,<2.0",
        "permissions": [PluginPermission.storage_kv],
        "config_version": 1,
    }
    data.update(extra)
    return PluginManifest(**data)


def test_sdk_all_exports():
    import app.plugins.sdk as sdk

    assert "PluginBase" in sdk.__all__
    assert "PluginContext" in sdk.__all__
    assert "format_author_label" in sdk.__all__
    assert "CATEGORY_ORDER" in sdk.__all__
    assert sdk.PLUGIN_API_VERSION == PLUGIN_API_VERSION == "1.0"


def test_context_denies_missing_permission():
    ctx = PluginContext("demo-plugin", _manifest(), origin=PluginOrigin.community)
    try:
        ctx.sync.submit_item({})
        raise AssertionError("应拒绝无权限调用")
    except PermissionDenied:
        pass


def test_closed_context_rejects():
    ctx = PluginContext("demo-plugin", _manifest(), origin=PluginOrigin.community)
    ctx.close()
    try:
        ctx.storage.get("k")
        raise AssertionError("停用后应拒绝")
    except Exception:
        pass


def test_plugin_base_lifecycle_defaults():
    plugin = PluginBase()
    ctx = PluginContext("demo-plugin", _manifest(), origin=PluginOrigin.community)
    plugin.on_load(ctx)
    plugin.on_enable(ctx)
    plugin.on_config_changed(ctx, {})
    plugin.on_disable(ctx)
    plugin.on_unload(ctx)
    assert plugin.migrate_config(1, {"a": 1}) == {"a": 1}

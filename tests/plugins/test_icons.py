"""内置插件图标文件与清单字段。"""

from app.plugins.loader import discover_builtin
from app.plugins.policy import resolve_plugin_icon


def test_every_builtin_has_icon_file():
    found = discover_builtin()
    assert found
    for manifest, path in found:
        assert manifest.icon == "icon.svg"
        icon = resolve_plugin_icon(path, manifest)
        assert icon is not None
        assert icon.is_file()
        assert icon.read_text(encoding="utf-8").lstrip().startswith("<svg")

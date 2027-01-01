"""内置插件共用辅助。"""

from __future__ import annotations

from pathlib import Path

from app.plugins.sdk import PluginBase, PluginManifest

BUILTIN_ROOT = Path(__file__).resolve().parent


def load_manifest(name: str) -> PluginManifest:
    from app.plugins.loader import parse_manifest

    return parse_manifest(BUILTIN_ROOT / name / "plugin.json")


class BuiltinPlugin(PluginBase):
    """内置插件基类。"""

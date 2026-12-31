"""Bangumi-syncer 插件系统。"""

from app.plugins.manager import plugin_manager
from app.plugins.sdk import PLUGIN_API_VERSION, PluginBase, PluginContext

__all__ = [
    "PLUGIN_API_VERSION",
    "PluginBase",
    "PluginContext",
    "plugin_manager",
]

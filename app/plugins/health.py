"""插件健康状态。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PluginHealth:
    plugin_id: str
    ok: bool = True
    message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class PluginHealthRegistry:
    def __init__(self) -> None:
        self._items: dict[str, PluginHealth] = {}

    def set(self, health: PluginHealth) -> None:
        self._items[health.plugin_id] = health

    def get(self, plugin_id: str) -> PluginHealth | None:
        return self._items.get(plugin_id)

    def clear(self, plugin_id: str) -> None:
        self._items.pop(plugin_id, None)

    def snapshot(self) -> dict[str, PluginHealth]:
        return dict(self._items)


plugin_health = PluginHealthRegistry()

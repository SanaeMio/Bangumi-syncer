"""MCP 插件工具可变注册表。挂载前登记调度器，启停只改表，不赌 add_tool 热更新。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.core.logging import logger

ToolFn = Callable[..., Any]

_TOOLS: dict[str, dict[str, Any]] = {}


def register_plugin_tool(
    plugin_id: str, name: str, fn: ToolFn, description: str = ""
) -> None:
    _TOOLS[name] = {
        "plugin_id": plugin_id,
        "name": name,
        "fn": fn,
        "description": description or name,
    }


def unregister_plugin_tools(plugin_id: str) -> None:
    for name in [n for n, item in _TOOLS.items() if item.get("plugin_id") == plugin_id]:
        _TOOLS.pop(name, None)


def list_plugin_tools() -> list[dict[str, str]]:
    return [
        {
            "name": item["name"],
            "plugin_id": item["plugin_id"],
            "description": item["description"],
        }
        for item in _TOOLS.values()
    ]


def get_plugin_tool(name: str) -> dict[str, Any] | None:
    return _TOOLS.get(name)


async def dispatch_plugin_tool(name: str, arguments: dict[str, Any] | None = None):
    item = _TOOLS.get(name)
    if item is None:
        raise KeyError(name)
    fn = item["fn"]
    payload = arguments or {}
    try:
        result = fn(**payload) if payload else fn()
        if hasattr(result, "__await__"):
            return await result
        return result
    except TypeError:
        result = fn(payload)
        if hasattr(result, "__await__"):
            return await result
        return result
    except Exception as exc:
        logger.error(f"插件 MCP 工具失败: {name} {exc}")
        raise

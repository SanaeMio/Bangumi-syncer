"""在同步或非 await 上下文中调度插件协程。"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, TypeVar

T = TypeVar("T")


def run_plugin_coro(coro: Coroutine[Any, Any, T]) -> T:
    """运行插件管理协程；若已在主事件循环内则 fire-and-forget（兼容旧配置门面）。"""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    from app.services.config_runtime import config_runtime

    main = config_runtime._loop
    if main is not None and running is main:
        asyncio.create_task(coro)
        return None  # type: ignore[return-value]
    if main is not None and main.is_running():
        return asyncio.run_coroutine_threadsafe(coro, main).result(timeout=120)
    return asyncio.run(coro)

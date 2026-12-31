"""同步 / 匹配钩子总线。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.logging import logger

HookFn = Callable[..., Any]


class PluginHookBus:
    def __init__(self) -> None:
        self._hooks: dict[str, list[tuple[str, HookFn]]] = {}
        self._match_steps: dict[str, tuple[int, Any]] = {}
        self._fail_counts: dict[str, int] = {}
        self._open_circuits: set[str] = set()
        self.timeout_seconds = 5.0
        self.fail_threshold = 5

    def register(self, event: str, plugin_id: str, fn: HookFn) -> None:
        self._hooks.setdefault(event, []).append((plugin_id, fn))

    def unregister_plugin(self, plugin_id: str) -> None:
        for event, items in list(self._hooks.items()):
            self._hooks[event] = [pair for pair in items if pair[0] != plugin_id]
        self._match_steps.pop(plugin_id, None)

    def register_match_step(self, plugin_id: str, step: Any, *, priority: int) -> None:
        self._match_steps[plugin_id] = (priority, step)

    def extra_match_steps(self) -> list[Any]:
        return [
            step
            for _pid, (_prio, step) in sorted(
                self._match_steps.items(), key=lambda item: item[1][0]
            )
        ]

    def has_event(self, event: str) -> bool:
        return bool(self._hooks.get(event))

    async def emit(self, event: str, *args: Any, **kwargs: Any) -> None:
        items = list(self._hooks.get(event) or ())
        if not items:
            return
        for plugin_id, fn in items:
            key = f"{plugin_id}:{event}"
            if key in self._open_circuits:
                continue
            started = time.monotonic()
            try:
                result = fn(*args, **kwargs)
                if isinstance(result, Awaitable):
                    await asyncio.wait_for(result, timeout=self.timeout_seconds)
                self._fail_counts[key] = 0
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                self._fail_counts[key] = self._fail_counts.get(key, 0) + 1
                logger.warning(
                    f"插件钩子失败: {plugin_id} {event} ({elapsed_ms}ms) {exc}"
                )
                if self._fail_counts[key] >= self.fail_threshold:
                    self._open_circuits.add(key)
                    logger.error(f"插件钩子已熔断: {plugin_id} {event}")

    def reset_circuit(self, plugin_id: str) -> None:
        for key in list(self._open_circuits):
            if key.startswith(plugin_id + ":"):
                self._open_circuits.discard(key)
                self._fail_counts[key] = 0


plugin_hooks = PluginHookBus()

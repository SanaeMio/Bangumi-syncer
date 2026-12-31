"""钩子总线：超时、熔断、匹配 Step 顺序。"""

from __future__ import annotations

import pytest

from app.plugins.hooks import PluginHookBus


@pytest.mark.asyncio
async def test_circuit_opens_after_five_failures():
    bus = PluginHookBus()
    bus.fail_threshold = 5
    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise RuntimeError("fail")

    bus.register("sync.after", "p1", boom)
    for _ in range(5):
        await bus.emit("sync.after")
    assert calls["n"] == 5
    await bus.emit("sync.after")
    assert calls["n"] == 5
    bus.reset_circuit("p1")
    await bus.emit("sync.after")
    assert calls["n"] == 6


def test_match_steps_sorted_by_priority():
    bus = PluginHookBus()
    bus.register_match_step("data", "data-step", priority=100)
    bus.register_match_step("arch", "arch-step", priority=200)
    bus.register_match_step("comm", "comm-step", priority=150)
    assert bus.extra_match_steps() == ["data-step", "comm-step", "arch-step"]

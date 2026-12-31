"""调度器注册引导

在应用启动前由 main.py 调用 ``register_all()`` 一次。内置调度器改由对应
插件 ``on_enable`` 登记；此处只装配 Agent 场景。
"""

from __future__ import annotations

from ..core.logging import logger
from ..core.scheduler_registry import scheduler_registry


def register_all() -> None:
    """装配场景。调度器由已启用插件在 on_enable 中登记。"""

    from .scenarios import wire_scenarios

    wire_scenarios()
    logger.debug("调度器注册完成: %s", scheduler_registry.all_scheduler_ids())

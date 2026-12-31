"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.summary.models": "app.plugins.builtin.summary.models",
    "app.services.summary.scheduler": "app.plugins.builtin.summary.scheduler",
    "app.services.summary.service": "app.plugins.builtin.summary.service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)
    from app.plugins.builtin.summary.models import SummaryJobConfig, SummaryRecord
    from app.plugins.builtin.summary.scheduler import summary_scheduler
    from app.plugins.builtin.summary.service import summary_service

    pkg = sys.modules[__name__]
    pkg.SummaryJobConfig = SummaryJobConfig
    pkg.SummaryRecord = SummaryRecord
    pkg.summary_scheduler = summary_scheduler
    pkg.summary_service = summary_service


_install()

"""兼容旧 import 路径。实现已迁至 ``app.plugins.builtin.feiniu``。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.feiniu.models": "app.plugins.builtin.feiniu.models",
    "app.services.feiniu.reader": "app.plugins.builtin.feiniu.reader",
    "app.services.feiniu.scheduler": "app.plugins.builtin.feiniu.scheduler",
    "app.services.feiniu.sync_service": "app.plugins.builtin.feiniu.sync_service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)
    from app.plugins.builtin.feiniu.sync_service import feiniu_sync_service

    sys.modules[__name__].feiniu_sync_service = feiniu_sync_service


_install()

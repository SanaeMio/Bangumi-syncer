"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.fongmi.models": "app.plugins.builtin.fongmi.models",
    "app.services.fongmi.client": "app.plugins.builtin.fongmi.client",
    "app.services.fongmi.scheduler": "app.plugins.builtin.fongmi.scheduler",
    "app.services.fongmi.sync_service": "app.plugins.builtin.fongmi.sync_service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)

    from app.plugins.builtin.fongmi.sync_service import fongmi_sync_service

    sys.modules[__name__].fongmi_sync_service = fongmi_sync_service


_install()

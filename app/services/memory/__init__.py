"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.summary.memory``。"""

from __future__ import annotations

import importlib
import sys

_IMPL = "app.plugins.builtin.summary.memory"
_ALIASES = {
    "app.services.memory.extractor": "app.plugins.builtin.summary.memory.extractor",
    "app.services.memory.retriever": "app.plugins.builtin.summary.memory.retriever",
    "app.services.memory.service": "app.plugins.builtin.summary.memory.service",
}


def _install() -> None:
    impl = importlib.import_module(_IMPL)
    sys.modules[__name__] = impl
    for old, new in _ALIASES.items():
        sys.modules[old] = importlib.import_module(new)


_install()

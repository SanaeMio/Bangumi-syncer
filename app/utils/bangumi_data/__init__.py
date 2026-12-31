"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.bangumi_data.data``。"""

from __future__ import annotations

import importlib
import sys

_IMPL = "app.plugins.builtin.bangumi_data.data"
_ALIASES = {
    "app.utils.bangumi_data._http": "app.plugins.builtin.bangumi_data.data._http",
    "app.utils.bangumi_data.cache": "app.plugins.builtin.bangumi_data.data.cache",
    "app.utils.bangumi_data.index": "app.plugins.builtin.bangumi_data.data.index",
    "app.utils.bangumi_data.matching": "app.plugins.builtin.bangumi_data.data.matching",
}


def _install() -> None:
    impl = importlib.import_module(_IMPL)
    sys.modules[__name__] = impl
    for old, new in _ALIASES.items():
        sys.modules[old] = importlib.import_module(new)


_install()

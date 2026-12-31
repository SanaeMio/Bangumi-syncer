"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.trakt.dto``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.trakt.dto as _impl

sys.modules[__name__] = _impl

"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.custom.sync_service``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.custom.sync_service as _impl

sys.modules[__name__] = _impl

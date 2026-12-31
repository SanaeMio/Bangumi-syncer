"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.fongmi.client``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.fongmi.client as _impl

sys.modules[__name__] = _impl

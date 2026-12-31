"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.plex.extractor``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.plex.extractor as _impl

sys.modules[__name__] = _impl

"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.llm_match.scheduler``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.llm_match.scheduler as _impl

sys.modules[__name__] = _impl

"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.bangumi_archive.archive._wiki_parser``。"""

from __future__ import annotations

import sys

import app.plugins.builtin.bangumi_archive.archive._wiki_parser as _impl

sys.modules[__name__] = _impl

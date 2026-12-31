"""兼容旧 import 路径，实现已迁至 ``app.plugins.builtin.bangumi_archive.archive``。"""

from __future__ import annotations

import importlib
import sys

_IMPL = "app.plugins.builtin.bangumi_archive.archive"
_ALIASES = {
    "app.utils.bangumi_archive._archive": (
        "app.plugins.builtin.bangumi_archive.archive._archive"
    ),
    "app.utils.bangumi_archive._download": (
        "app.plugins.builtin.bangumi_archive.archive._download"
    ),
    "app.utils.bangumi_archive._fts_query": (
        "app.plugins.builtin.bangumi_archive.archive._fts_query"
    ),
    "app.utils.bangumi_archive._import": (
        "app.plugins.builtin.bangumi_archive.archive._import"
    ),
    "app.utils.bangumi_archive._store": (
        "app.plugins.builtin.bangumi_archive.archive._store"
    ),
    "app.utils.bangumi_archive._title_index": (
        "app.plugins.builtin.bangumi_archive.archive._title_index"
    ),
    "app.utils.bangumi_archive._title_normalize": (
        "app.plugins.builtin.bangumi_archive.archive._title_normalize"
    ),
    "app.utils.bangumi_archive._wiki_parser": (
        "app.plugins.builtin.bangumi_archive.archive._wiki_parser"
    ),
}


def _install() -> None:
    impl = importlib.import_module(_IMPL)
    sys.modules[__name__] = impl
    for old, new in _ALIASES.items():
        sys.modules[old] = importlib.import_module(new)


_install()

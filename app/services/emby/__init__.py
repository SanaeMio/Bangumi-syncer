"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.emby.extractor": "app.plugins.builtin.emby.extractor",
    "app.services.emby.models": "app.plugins.builtin.emby.models",
    "app.services.emby.sync_service": "app.plugins.builtin.emby.sync_service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)

    from app.plugins.builtin.emby.extractor import extract_emby_data
    from app.plugins.builtin.emby.models import EmbyWebhookData
    from app.plugins.builtin.emby.sync_service import emby_sync_service

    pkg = sys.modules[__name__]
    pkg.extract_emby_data = extract_emby_data
    pkg.EmbyWebhookData = EmbyWebhookData
    pkg.emby_sync_service = emby_sync_service


_install()

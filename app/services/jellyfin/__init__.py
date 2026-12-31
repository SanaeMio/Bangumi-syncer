"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.jellyfin.extractor": "app.plugins.builtin.jellyfin.extractor",
    "app.services.jellyfin.models": "app.plugins.builtin.jellyfin.models",
    "app.services.jellyfin.sync_service": "app.plugins.builtin.jellyfin.sync_service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)

    from app.plugins.builtin.jellyfin.extractor import extract_jellyfin_data
    from app.plugins.builtin.jellyfin.models import JellyfinWebhookData
    from app.plugins.builtin.jellyfin.sync_service import jellyfin_sync_service

    pkg = sys.modules[__name__]
    pkg.extract_jellyfin_data = extract_jellyfin_data
    pkg.JellyfinWebhookData = JellyfinWebhookData
    pkg.jellyfin_sync_service = jellyfin_sync_service


_install()

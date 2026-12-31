"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.plex.extractor": "app.plugins.builtin.plex.extractor",
    "app.services.plex.models": "app.plugins.builtin.plex.models",
    "app.services.plex.sync_service": "app.plugins.builtin.plex.sync_service",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)

    from app.plugins.builtin.plex.extractor import extract_plex_data
    from app.plugins.builtin.plex.models import PlexWebhookData
    from app.plugins.builtin.plex.sync_service import plex_sync_service

    sys.modules[__name__].extract_plex_data = extract_plex_data
    sys.modules[__name__].PlexWebhookData = PlexWebhookData
    sys.modules[__name__].plex_sync_service = plex_sync_service


_install()

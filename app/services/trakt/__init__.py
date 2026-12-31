"""兼容旧 import 路径。实现已迁至对应内置插件包。"""

from __future__ import annotations

import importlib
import sys

_ALIASES = {
    "app.services.trakt.auth": "app.plugins.builtin.trakt.auth",
    "app.services.trakt.client": "app.plugins.builtin.trakt.client",
    "app.services.trakt.email_login": "app.plugins.builtin.trakt.email_login",
    "app.services.trakt.models": "app.plugins.builtin.trakt.models",
    "app.services.trakt.scheduler": "app.plugins.builtin.trakt.scheduler",
    "app.services.trakt.sync_service": "app.plugins.builtin.trakt.sync_service",
    "app.services.trakt.token_refresher": "app.plugins.builtin.trakt.token_refresher",
}


def _install() -> None:
    for old, new in _ALIASES.items():
        mod = importlib.import_module(new)
        sys.modules[old] = mod
        setattr(sys.modules[__name__], old.rsplit(".", 1)[-1], mod)

    from app.plugins.builtin.trakt.auth import trakt_auth_service
    from app.plugins.builtin.trakt.client import TraktClient, TraktClientFactory
    from app.plugins.builtin.trakt.models import (
        TraktCollectionItem,
        TraktHistoryItem,
        TraktRatingItem,
        TraktSyncResult,
    )
    from app.plugins.builtin.trakt.scheduler import trakt_scheduler
    from app.plugins.builtin.trakt.sync_service import trakt_sync_service

    pkg = sys.modules[__name__]
    pkg.trakt_auth_service = trakt_auth_service
    pkg.TraktClient = TraktClient
    pkg.TraktClientFactory = TraktClientFactory
    pkg.TraktHistoryItem = TraktHistoryItem
    pkg.TraktRatingItem = TraktRatingItem
    pkg.TraktCollectionItem = TraktCollectionItem
    pkg.TraktSyncResult = TraktSyncResult
    pkg.trakt_scheduler = trakt_scheduler
    pkg.trakt_sync_service = trakt_sync_service


_install()

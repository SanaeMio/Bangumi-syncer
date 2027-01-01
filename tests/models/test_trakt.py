"""app.plugins.builtin.trakt.dto Pydantic 模型与令牌时间逻辑。"""

from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest

from app.plugins.builtin.trakt import dto as trakt_models
from app.plugins.builtin.trakt.dto import (
    TraktApiConfigUpdateRequest,
    TraktAuthRequest,
    TraktAuthResponse,
    TraktCallbackRequest,
    TraktCallbackResponse,
    TraktConfig,
    TraktConfigResponse,
    TraktConfigUpdateRequest,
    TraktManualSyncRequest,
    TraktManualSyncResponse,
    TraktSyncHistory,
    TraktSyncStatusResponse,
)


class _MockDateTime:
    _ts = 1_700_000_000.0

    @classmethod
    def now(cls):
        m = MagicMock()
        m.timestamp = lambda: cls._ts
        return m


def test_trakt_config_from_dict_none():
    # None 属刻意覆盖的非法输入，运行期由 from_dict 内部判空处理
    assert TraktConfig.from_dict(cast(Any, None)) is None


def test_trakt_config_bearer_fields_roundtrip():
    """Bearer 凭证字段（复用 access/refresh/expires_at）to_dict / from_dict 往返一致"""
    cfg = TraktConfig(
        user_id="u1",
        access_token="access-token",
        refresh_token="refresh-token",
        expires_at=1_700_000_000,
        auth_type="bearer",
    )
    d = cfg.to_dict()
    assert d["auth_type"] == "bearer"
    assert d["access_token"] == "access-token"
    assert d["refresh_token"] == "refresh-token"
    assert d["expires_at"] == 1_700_000_000

    restored = TraktConfig.from_dict(d)
    assert restored is not None
    assert restored.auth_type == "bearer"
    assert restored.access_token == "access-token"
    assert restored.refresh_token == "refresh-token"
    assert restored.expires_at == 1_700_000_000


def test_trakt_config_auth_type_defaults_and_validation():
    """auth_type 默认值与非法的回退逻辑"""
    cfg = TraktConfig(user_id="u1")
    assert cfg.auth_type == "oauth"

    # 非法值回退 oauth
    assert TraktConfig(user_id="u1", auth_type="hack").auth_type == "oauth"
    assert TraktConfig(user_id="u1", auth_type="cookie").auth_type == "oauth"

    # from_dict 同样回退
    restored = TraktConfig.from_dict(
        {"user_id": "u1", "access_token": "t", "auth_type": "hack"}
    )
    assert restored is not None
    assert restored.auth_type == "oauth"

    # bearer 模式保留
    restored_b = TraktConfig.from_dict(
        {"user_id": "u1", "access_token": "t", "auth_type": "bearer"}
    )
    assert restored_b is not None
    assert restored_b.auth_type == "bearer"


def test_trakt_config_from_dict_enabled_variants():
    base = {
        "user_id": "u",
        "access_token": "t",
        "expires_at": 1,
    }
    cfg_enabled_1 = TraktConfig.from_dict({**base, "enabled": 1})
    cfg_enabled_0 = TraktConfig.from_dict({**base, "enabled": 0})
    cfg_default = TraktConfig.from_dict(dict(base))
    assert cfg_enabled_1 is not None
    assert cfg_enabled_0 is not None
    assert cfg_default is not None
    assert cfg_enabled_1.enabled is True
    assert cfg_enabled_0.enabled is False
    assert cfg_default.enabled is True


def test_trakt_config_to_dict_roundtrip():
    cfg = TraktConfig(
        user_id="u1",
        access_token="at",
        refresh_token="rt",
        expires_at=99,
        enabled=False,
        sync_interval="0 1 * * *",
        last_sync_time=10,
        created_at=1,
        updated_at=2,
    )
    d = cfg.to_dict()
    assert d["enabled"] == 0
    back = TraktConfig.from_dict(d)
    assert back is not None
    assert back.user_id == "u1"
    assert back.access_token == "at"
    assert back.enabled is False
    assert back.sync_interval == "0 1 * * *"


@pytest.mark.parametrize(
    ("expires_at", "now_ts", "expected_expired", "expected_refresh"),
    [
        (None, 1_700_000_000, True, True),
        (1_700_000_600, 1_700_000_000, False, False),
        (1_700_000_100, 1_700_000_000, False, True),
        (1_699_999_900, 1_700_000_000, True, True),
    ],
)
def test_trakt_config_token_expiry_and_refresh(
    expires_at, now_ts, expected_expired, expected_refresh
):
    cfg = TraktConfig(user_id="u", access_token="t", expires_at=expires_at)
    with patch.object(trakt_models, "datetime", _MockDateTime):
        _MockDateTime._ts = now_ts
        assert cfg.is_token_expired() is expected_expired
        assert cfg.refresh_if_needed() is expected_refresh


def test_trakt_sync_history_to_dict_and_from_dict():
    h = TraktSyncHistory(
        user_id="u",
        trakt_item_id="i",
        media_type="episode",
        watched_at=5,
        synced_at=6,
    )
    d = h.to_dict()
    assert d["media_type"] == "episode"
    back = TraktSyncHistory.from_dict(d)
    assert back is not None
    assert back.user_id == "u"
    assert back.synced_at == 6


def test_trakt_sync_history_from_dict_none():
    # None 属刻意覆盖的非法输入，运行期由 from_dict 内部判空处理
    assert TraktSyncHistory.from_dict(cast(Any, None)) is None


def test_trakt_sync_history_synced_at_default():
    with patch.object(trakt_models, "datetime", _MockDateTime):
        _MockDateTime._ts = 42.0
        h = TraktSyncHistory.from_dict(
            {
                "user_id": "u",
                "trakt_item_id": "i",
                "media_type": "movie",
                "watched_at": 1,
            }
        )
        assert h is not None
        assert h.synced_at == 42


def test_trakt_request_response_models_construct():
    TraktAuthRequest(user_id="x")
    TraktAuthResponse(auth_url="https://a", state="s")
    TraktCallbackRequest(code="c", state="st")
    TraktCallbackResponse(success=True, message="ok")
    TraktConfigResponse(
        user_id="u",
        enabled=True,
        sync_interval="* * * * *",
        is_connected=True,
    )
    TraktConfigUpdateRequest(enabled=False)
    TraktApiConfigUpdateRequest(client_id="id")
    TraktSyncStatusResponse(is_running=False)
    TraktManualSyncRequest(user_id="u")
    TraktManualSyncResponse(success=True, message="done", job_id=None)

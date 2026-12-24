"""BangumiApi 工厂函数测试：账号选择、OAuth 续期与降级。"""

from __future__ import annotations

from unittest.mock import patch

from app.utils.bangumi_api import factory

_SNAPSHOT = {
    "script_proxy": "http://proxy:8080",
    "ssl_verify": False,
    "bgm_api_proxy": "http://api-proxy:8080",
    "bgm_next_proxy": "",
    "ech_mode": "off",
}
_EXPECTED_HTTP_KWARGS = {
    "http_proxy": _SNAPSHOT["script_proxy"],
    "ssl_verify": _SNAPSHOT["ssl_verify"],
    "bgm_api_proxy": _SNAPSHOT["bgm_api_proxy"],
    "bgm_next_proxy": _SNAPSHOT["bgm_next_proxy"],
    "ech_mode": _SNAPSHOT["ech_mode"],
}


def test_returns_none_when_no_primary_config():
    with (
        patch.object(factory, "get_primary_bangumi_config", return_value=None),
        patch.object(factory, "get_bangumi_config_by_section") as by_section,
    ):
        assert factory.build_bangumi_api_from_primary_config() is None
        by_section.assert_not_called()


def test_returns_none_when_username_or_token_missing():
    with (
        patch.object(
            factory, "get_primary_bangumi_config", return_value={"username": "u"}
        ),
        patch.object(
            factory.config_manager, "get_dev_http_snapshot", return_value=_SNAPSHOT
        ),
        patch.object(factory, "BangumiApi") as api_cls,
    ):
        assert factory.build_bangumi_api_from_primary_config() is None
        api_cls.assert_not_called()


def test_section_config_refreshes_and_rereads_updated_token():
    old_cfg = {"username": "alice", "access_token": "old", "refresh_token": "r1"}
    new_cfg = {"username": "alice", "access_token": "new", "private": True}
    with (
        patch.object(
            factory, "get_bangumi_config_by_section", side_effect=[old_cfg, new_cfg]
        ) as by_section,
        patch.object(factory, "get_primary_bangumi_config") as primary,
        patch("app.services.bangumi.auth.bangumi_auth_service") as auth_service,
        patch.object(
            factory.config_manager, "get_dev_http_snapshot", return_value=_SNAPSHOT
        ),
        patch.object(factory, "BangumiApi") as api_cls,
    ):
        result = factory.build_bangumi_api_from_primary_config("bangumi-alice")

    auth_service.refresh_primary_token_if_needed.assert_called_once_with(
        "bangumi-alice"
    )
    assert by_section.call_count == 2
    primary.assert_not_called()
    api_cls.assert_called_once_with(
        username="alice",
        access_token="new",
        private=True,
        **_EXPECTED_HTTP_KWARGS,
    )
    assert result is api_cls.return_value


def test_refresh_failure_logs_warning_and_uses_existing_token():
    cfg = {"username": "bob", "access_token": "keep-me"}
    with (
        patch.object(factory, "get_primary_bangumi_config", side_effect=[cfg, None]),
        patch("app.services.bangumi.auth.bangumi_auth_service") as auth_service,
        patch("app.core.logging.logger") as mock_logger,
        patch.object(
            factory.config_manager, "get_dev_http_snapshot", return_value=_SNAPSHOT
        ),
        patch.object(factory, "BangumiApi") as api_cls,
    ):
        auth_service.refresh_primary_token_if_needed.side_effect = RuntimeError(
            "refresh down"
        )
        result = factory.build_bangumi_api_from_primary_config()

    assert result is api_cls.return_value
    api_cls.assert_called_once_with(
        username="bob",
        access_token="keep-me",
        private=False,
        **_EXPECTED_HTTP_KWARGS,
    )
    mock_logger.warning.assert_called_once()
    assert "refresh down" in mock_logger.warning.call_args[0][0]


def test_primary_config_reread_falls_back_to_old_when_none():
    cfg = {"username": "carol", "access_token": "tok"}
    with (
        patch.object(factory, "get_primary_bangumi_config", side_effect=[cfg, None]),
        patch("app.services.bangumi.auth.bangumi_auth_service"),
        patch.object(
            factory.config_manager, "get_dev_http_snapshot", return_value=_SNAPSHOT
        ),
        patch.object(factory, "BangumiApi") as api_cls,
    ):
        factory.build_bangumi_api_from_primary_config()

    api_cls.assert_called_once()
    assert api_cls.call_args.kwargs["access_token"] == "tok"

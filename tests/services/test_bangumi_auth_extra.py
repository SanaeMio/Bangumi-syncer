"""BangumiAuthService 凭证/令牌落地与 _fetch_me_info 补充测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.bangumi import auth as auth_mod
from app.services.bangumi.auth import BangumiAuthService


class TestCredentialHelpers:
    def test_get_app_credentials_fallback_and_trim(self):
        with patch.object(
            auth_mod.config_manager, "get", side_effect=lambda *a, **k: ""
        ):
            cid, secret = auth_mod.get_app_credentials()
        assert cid == auth_mod.DEFAULT_OAUTH_CLIENT_ID
        assert secret == auth_mod.DEFAULT_OAUTH_CLIENT_SECRET

        values = {"client_id": " id ", "client_secret": " secret "}
        with patch.object(
            auth_mod.config_manager,
            "get",
            side_effect=lambda sec, key, fallback="": values.get(key, fallback),
        ):
            assert auth_mod.get_app_credentials() == ("id", "secret")

    def test_get_redirect_uri_configured_and_fallback(self):
        with patch.object(
            auth_mod.config_manager,
            "get",
            return_value=" https://configured/cb ",
        ):
            assert auth_mod.get_redirect_uri() == "https://configured/cb"

        with (
            patch.object(auth_mod.config_manager, "get", return_value=""),
            patch.object(
                auth_mod, "get_public_base_path", return_value="https://site/"
            ),
        ):
            assert auth_mod.get_redirect_uri() == (
                "https://site/api/oauth/bangumi/callback"
            )
        with (
            patch.object(auth_mod.config_manager, "get", return_value=""),
            patch.object(auth_mod, "get_public_base_path", return_value=""),
        ):
            assert auth_mod.get_redirect_uri() == (
                "http://localhost:8000/api/oauth/bangumi/callback"
            )


class TestServiceBranches:
    def test_is_expiring_soon(self):
        assert BangumiAuthService._is_expiring_soon({"expires_at": None}) is False
        assert BangumiAuthService._is_expiring_soon({"expires_at": "bad"}) is False
        with patch.object(auth_mod.time, "time", return_value=1000.0):
            assert BangumiAuthService._is_expiring_soon({"expires_at": 2000}) is True
            assert BangumiAuthService._is_expiring_soon({"expires_at": 10000}) is False

    def test_needs_refresh_requires_oauth_and_refresh_token(self):
        with patch.object(auth_mod.time, "time", return_value=1000.0):
            assert BangumiAuthService.needs_refresh(None) is False
            assert (
                BangumiAuthService.needs_refresh(
                    {
                        "auth_method": "manual",
                        "refresh_token": "rt",
                        "expires_at": 2000,
                    }
                )
                is False
            )
            assert (
                BangumiAuthService.needs_refresh(
                    {"auth_method": "oauth", "refresh_token": "", "expires_at": 2000}
                )
                is False
            )
            assert (
                BangumiAuthService.needs_refresh(
                    {
                        "auth_method": "oauth",
                        "refresh_token": "rt",
                        "expires_at": 2000,
                    }
                )
                is True
            )
            assert (
                BangumiAuthService.needs_refresh(
                    {
                        "auth_method": "oauth",
                        "refresh_token": "rt",
                        "expires_at": 10000,
                    }
                )
                is False
            )

    def test_do_refresh_missing_token_exception_and_success(self):
        svc = BangumiAuthService()
        svc.oauth = MagicMock()
        assert svc._do_refresh("sec", {"refresh_token": ""}) is False
        svc.oauth.refresh_token.side_effect = RuntimeError("bad token")
        assert svc._do_refresh("sec", {"refresh_token": "rt"}) is False

        svc.oauth.refresh_token.side_effect = None
        svc.oauth.refresh_token.return_value = {"access_token": "AT"}
        with patch.object(svc, "_persist_token") as persist:
            assert svc._do_refresh("sec", {"refresh_token": "rt"}) is True
        persist.assert_called_once_with({"access_token": "AT"}, "sec")

    def test_refresh_primary_missing_section(self):
        svc = BangumiAuthService()
        with patch.object(
            BangumiAuthService, "_primary_section_name", return_value=None
        ):
            assert svc.refresh_primary_token() is False
            assert svc.refresh_primary_token_if_needed() is False

    def test_persist_token_with_me_info_and_avatar_dict(self):
        svc = BangumiAuthService()
        saved = []
        with (
            patch.object(
                svc,
                "_fetch_me_info",
                return_value={
                    "username": "real_user",
                    "nickname": "昵称",
                    "avatar": {"large": "", "medium": "http://img/m.png", "small": ""},
                    "id": 4242,
                },
            ),
            patch.object(auth_mod, "list_bangumi_accounts", return_value=[]),
            patch.object(auth_mod, "get_bangumi_account", return_value=None),
            patch.object(auth_mod, "save_bangumi_account", side_effect=saved.append),
            patch.object(auth_mod, "set_primary_bangumi_account") as set_primary,
        ):
            svc._persist_token(
                {
                    "access_token": "AT",
                    "refresh_token": "RT",
                    "expires_in": 3600,
                    "user_id": 4242,
                }
            )
        assert len(saved) == 1
        acc = saved[0]
        assert acc["section_name"] == "bangumi-4242"
        assert acc["username"] == "real_user"
        assert acc["nickname"] == "昵称"
        assert acc["avatar"] == "http://img/m.png"
        assert acc["bangumi_user_id"] == "4242"
        set_primary.assert_called_once_with("bangumi-4242")

    def test_persist_token_me_info_fallback_avatar_variants(self):
        svc = BangumiAuthService()
        saved = []
        # me_info 存在但 avatar 是字符串 → 走 else 保留现有头像
        with (
            patch.object(
                svc,
                "_fetch_me_info",
                return_value={
                    "username": "u2",
                    "nickname": "",
                    "avatar": "http://not-dict",
                    "id": None,
                },
            ),
            patch.object(auth_mod, "list_bangumi_accounts", return_value=[]),
            patch.object(auth_mod, "get_bangumi_account", return_value=None),
            patch.object(auth_mod, "save_bangumi_account", side_effect=saved.append),
            patch.object(auth_mod, "set_primary_bangumi_account"),
        ):
            svc._persist_token(
                {"access_token": "AT", "refresh_token": "RT", "user_id": 7}
            )
        assert saved[0]["avatar"] == ""
        assert saved[0]["username"] == "u2"

        # me_info=None（调用失败）时回退 token/已有记录字段
        saved.clear()
        with (
            patch.object(svc, "_fetch_me_info", return_value=None),
            patch.object(auth_mod, "get_bangumi_account", return_value=None),
            patch.object(auth_mod, "list_bangumi_accounts", return_value=[]),
            patch.object(auth_mod, "save_bangumi_account", side_effect=saved.append),
            patch.object(auth_mod, "set_primary_bangumi_account"),
        ):
            svc._persist_token(
                {
                    "access_token": "AT2",
                    "refresh_token": "RT2",
                    "user_id": 8,
                    "username": "token_user",
                    "avatar": {"large": "http://img/l.png"},
                }
            )
        assert saved[0]["username"] == "token_user"
        assert saved[0]["avatar"] == "http://img/l.png"

        # 无 user_id 且无 section：回退首选 section 或 bangumi
        saved.clear()
        svc._primary_section_name = MagicMock(return_value="bangumi-primary")
        with (
            patch.object(svc, "_fetch_me_info", return_value=None),
            patch.object(
                auth_mod,
                "get_bangumi_account",
                return_value={"username": "old", "media_server_usernames": ["x"]},
            ),
            patch.object(auth_mod, "save_bangumi_account", side_effect=saved.append),
            patch.object(auth_mod, "set_primary_bangumi_account"),
        ):
            svc._persist_token({"access_token": "AT3", "refresh_token": "RT3"})
        assert saved[0]["section_name"] == "bangumi-primary"
        assert saved[0]["username"] == "old"
        assert saved[0]["media_server_usernames"] == ["x"]

    def test_persist_token_me_info_failure_preserves_existing_profile(self):
        svc = BangumiAuthService()
        saved = []
        existing = {
            "section_name": "bangumi-1",
            "username": "alice",
            "nickname": "Alice",
            "avatar": "http://old.png",
            "media_server_usernames": ["PlexAlice"],
            "private": False,
            "is_primary": True,
            "enabled": True,
            "auth_method": "oauth",
        }
        with (
            patch.object(svc, "_fetch_me_info", return_value=None),
            patch.object(auth_mod, "get_bangumi_account", return_value=existing),
            patch.object(auth_mod, "save_bangumi_account", side_effect=saved.append),
        ):
            svc._persist_token(
                {
                    "access_token": "AT",
                    "refresh_token": "RT",
                    "expires_in": 3600,
                    "user_id": 4242,
                },
                section="bangumi-1",
            )
        assert len(saved) == 1
        acc = saved[0]
        assert acc["username"] == "alice"
        assert acc["nickname"] == "Alice"
        assert acc["avatar"] == "http://old.png"
        assert acc["bangumi_user_id"] == "4242"
        assert acc["media_server_usernames"] == ["PlexAlice"]

    def test_get_auth_url_requires_client_id(self):
        svc = BangumiAuthService()
        with patch.object(auth_mod, "get_app_credentials", return_value=("", "")):
            with pytest.raises(ValueError, match="client_id"):
                svc.get_auth_url()


class TestFetchMeInfo:
    def test_success_and_close(self):
        api = MagicMock()
        api.get_me.return_value = {"username": "u", "id": 1}
        args = {}
        with (
            patch(
                "app.utils.bangumi_api.BangumiApi",
                side_effect=lambda **kw: args.update(kw) or api,
            ),
            patch.object(
                auth_mod.config_manager,
                "get_dev_http_snapshot",
                return_value={
                    "script_proxy": "http://p",
                    "ssl_verify": False,
                    "bgm_api_proxy": "",
                    "bgm_next_proxy": "",
                    "ech_mode": "off",
                },
            ),
        ):
            out = BangumiAuthService._fetch_me_info("AT")
        assert out == {"username": "u", "id": 1}
        assert args["access_token"] == "AT"
        assert args["http_proxy"] == "http://p"
        api.close.assert_called_once()

    def test_failure_returns_none_and_closes(self):
        api = MagicMock()
        api.get_me.side_effect = RuntimeError("boom")
        with (
            patch("app.utils.bangumi_api.BangumiApi", return_value=api),
            patch.object(
                auth_mod.config_manager,
                "get_dev_http_snapshot",
                return_value={
                    "script_proxy": "",
                    "ssl_verify": True,
                    "bgm_api_proxy": "",
                    "bgm_next_proxy": "",
                    "ech_mode": "off",
                },
            ),
        ):
            assert BangumiAuthService._fetch_me_info("AT") is None
        api.close.assert_called_once()

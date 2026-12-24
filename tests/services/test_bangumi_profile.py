"""Bangumi 公开用户资料服务测试（全部 mock，不访问真实外网）。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.services.bangumi import profile as profile_mod
from app.services.bangumi.profile import (
    PROFILE_FAILURE_TTL_SECONDS,
    PROFILE_REQUEST_TIMEOUT_SECONDS,
    BangumiProfileService,
    extract_profile_avatar,
    extract_profile_nickname,
    resolve_profile_avatar_url,
)
from app.utils.bangumi_api import BangumiApi


@pytest.fixture(autouse=True)
def _clear_profile_service_cache():
    profile_mod.bangumi_profile_service.clear_cache()
    yield
    profile_mod.bangumi_profile_service.clear_cache()


def _new_api_with_client(response: object) -> tuple[BangumiApi, MagicMock]:
    api = object.__new__(BangumiApi)
    api.host = "https://api.bgm.tv/v0"
    client = MagicMock()
    client.get.return_value = response
    api._req_not_auth = client
    return api, client


def test_bangumi_api_get_user_public_encodes_username_and_uses_short_timeout():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "id": 1,
        "username": "alice",
        "nickname": "Alice",
        "avatar": {"large": "https://lain.bgm.tv/pic/user/l/1.png"},
    }
    api, client = _new_api_with_client(resp)

    data = api.get_user_public("a b/名字", timeout=2.5)

    assert data == resp.json.return_value
    client.get.assert_called_once_with(
        "https://api.bgm.tv/v0/users/a%20b%2F%E5%90%8D%E5%AD%97", timeout=2.5
    )


@pytest.mark.parametrize(
    ("status_code", "json_side_effect", "json_value"),
    [
        (404, None, {}),
        (200, ValueError("bad json"), None),
        (200, None, ["not", "dict"]),
    ],
)
def test_bangumi_api_get_user_public_degrades_on_bad_response(
    status_code, json_side_effect, json_value
):
    resp = MagicMock()
    resp.status_code = status_code
    if json_side_effect is not None:
        resp.json.side_effect = json_side_effect
    else:
        resp.json.return_value = json_value
    api, client = _new_api_with_client(resp)

    assert api.get_user_public("alice") is None
    client.get.assert_called_once()


def test_bangumi_api_get_user_public_degrades_on_network_error_and_empty_name():
    api, client = _new_api_with_client(MagicMock())
    client.get.side_effect = RuntimeError("timeout")
    assert api.get_user_public("alice") is None
    client.get.assert_called_once()

    client.get.reset_mock()
    assert api.get_user_public("   ") is None
    client.get.assert_not_called()


def test_profile_field_extraction_and_avatar_proxy():
    assert extract_profile_nickname({"nickname": " 昵称 ", "name": "ignored"}) == "昵称"
    assert extract_profile_nickname({"nickname": "", "name": "备用名"}) == "备用名"
    assert extract_profile_nickname({}) == ""
    assert (
        extract_profile_avatar(
            {"avatar": {"large": " L ", "medium": "M", "small": "S"}}
        )
        == "L"
    )
    assert extract_profile_avatar({"avatar": {"large": "", "medium": "M"}}) == "M"
    assert extract_profile_avatar({"avatar": "https://x/a.png"}) == "https://x/a.png"
    assert extract_profile_avatar({}) == ""


def test_resolve_profile_avatar_url_reuses_image_proxy(monkeypatch):
    monkeypatch.setattr(
        profile_mod.config_manager,
        "get",
        lambda section, key, fallback="": (
            "https://img.example.com"
            if (section, key) == ("dev", "bgm_image_proxy")
            else fallback
        ),
    )
    assert (
        resolve_profile_avatar_url("https://lain.bgm.tv/pic/user/l/1.png")
        == "https://img.example.com/pic/user/l/1.png"
    )
    assert (
        resolve_profile_avatar_url("//lain.bgm.tv/pic/user/l/2.png")
        == "https://img.example.com/pic/user/l/2.png"
    )


def test_profile_service_fetches_with_dev_proxy_config_and_closes_api(monkeypatch):
    captured: dict = {}

    class FakeApi:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        def get_user_public(self, username, *, timeout):
            captured["call"] = (username, timeout)
            return {
                "nickname": "真实昵称",
                "avatar": {"large": "https://lain.bgm.tv/pic/user/l/9.png"},
            }

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(profile_mod, "BangumiApi", FakeApi)
    monkeypatch.setattr(
        profile_mod.config_manager,
        "get_dev_http_snapshot",
        lambda: {
            "script_proxy": "http://127.0.0.1:7890",
            "ssl_verify": False,
            "bgm_api_proxy": "https://api-proxy.example",
            "bgm_next_proxy": "https://next-proxy.example",
            "ech_mode": "doh",
        },
    )
    monkeypatch.setattr(
        profile_mod.config_manager,
        "get",
        lambda section, key, fallback="": "",
    )

    service = BangumiProfileService()
    result = service.get_profile("alice")

    assert result == {
        "username": "alice",
        "nickname": "真实昵称",
        "avatar": "https://lain.bgm.tv/pic/user/l/9.png",
    }
    assert captured["kwargs"] == {
        "http_proxy": "http://127.0.0.1:7890",
        "ssl_verify": False,
        "bgm_api_proxy": "https://api-proxy.example",
        "bgm_next_proxy": "https://next-proxy.example",
        "ech_mode": "doh",
    }
    assert captured["call"] == ("alice", PROFILE_REQUEST_TIMEOUT_SECONDS)
    assert captured["closed"] is True


def test_profile_service_caches_success_and_dedupes_users(monkeypatch):
    calls: list[str] = []
    service = BangumiProfileService()

    def fake_fetch(username):
        calls.append(username)
        return {"nickname": "Alice", "avatar": {"large": "https://x/a.png"}}

    monkeypatch.setattr(service, "_fetch_remote", fake_fetch)

    first = service.get_profile("Alice")
    second = service.get_profile("alice")

    assert first == {
        "username": "Alice",
        "nickname": "Alice",
        "avatar": "https://x/a.png",
    }
    assert second == first
    assert calls == ["Alice"]


def test_profile_service_raw_avatar_cache_follows_proxy_config(monkeypatch):
    service = BangumiProfileService()
    calls: list[str] = []
    proxy = {"value": "https://img.example"}

    def fake_fetch(username):
        calls.append(username)
        return {"nickname": "Alice", "avatar": {"large": "https://lain.bgm.tv/a.png"}}

    monkeypatch.setattr(service, "_fetch_remote", fake_fetch)
    monkeypatch.setattr(
        profile_mod.config_manager,
        "get",
        lambda section, key, fallback="": (
            proxy["value"] if (section, key) == ("dev", "bgm_image_proxy") else fallback
        ),
    )

    first = service.get_profile_with_raw("alice")
    assert first == {
        "username": "alice",
        "nickname": "Alice",
        "avatar": "https://img.example/a.png",
        "raw_avatar": "https://lain.bgm.tv/a.png",
    }

    proxy["value"] = ""
    second = service.get_profile_with_raw("alice")
    assert second["avatar"] == "https://lain.bgm.tv/a.png"
    assert second["raw_avatar"] == "https://lain.bgm.tv/a.png"
    assert calls == ["alice"]


def test_profile_service_degrades_and_short_caches_failure(monkeypatch):
    clock = {"now": 100.0}
    calls: list[str] = []
    service = BangumiProfileService()

    def fake_fetch(username):
        calls.append(username)
        return None

    monkeypatch.setattr(service, "_fetch_remote", fake_fetch)
    monkeypatch.setattr(profile_mod.time, "monotonic", lambda: clock["now"])

    assert service.get_profile("ghost") == {
        "username": "ghost",
        "nickname": "",
        "avatar": "",
    }
    assert service.get_profile("ghost") == {
        "username": "ghost",
        "nickname": "",
        "avatar": "",
    }
    assert calls == ["ghost"]

    # 失败缓存到期后允许重试
    clock["now"] += PROFILE_FAILURE_TTL_SECONDS + 1
    assert service.get_profile("ghost")["nickname"] == ""
    assert calls == ["ghost", "ghost"]

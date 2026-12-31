"""Trakt 邮箱登录底层协议步骤补充测试（全 mock HTTP）。"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.plugins.builtin.trakt import email_login as el


class _Headers:
    def __init__(self, values=None):
        self.values = values or []
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def get_list(self, key):
        return list(self.values) if key == "set-cookie" else []


class _Resp:
    def __init__(
        self, status=200, json_data=None, text="", cookies=None, location=None
    ):
        self.status_code = status
        self._json = json_data
        self.text = text
        self.headers = _Headers(cookies)
        if location is not None:
            self.headers.d["location"] = location

    def json(self):
        if isinstance(self._json, Exception):
            raise self._json
        return self._json


class _Http:
    def __init__(self, response=None, exc=None):
        self.response = response
        self.exc = exc
        self.requests = []
        self.closed = False

    def prefix(self, *_a, **_k):
        return self

    def success_tpl(self, *_a, **_k):
        return self

    def failure_tpl(self, *_a, **_k):
        return self

    async def request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        if self.exc is not None:
            raise self.exc
        return self.response

    async def aclose(self):
        self.closed = True


class TestSendMagicAndSubmitOtp:
    @pytest.mark.asyncio
    async def test_send_magic_success_error_and_exception(self):
        ok_http = _Http(_Resp(200))
        with patch.object(el, "AsyncHttpClient", return_value=ok_http):
            assert await el._send_magic("a@b.com") == (True, "")
        assert ok_http.closed is True
        method, url, kwargs = ok_http.requests[0]
        assert method == "POST" and url.endswith("/auth/magic")
        assert kwargs["data"] == "email=a%40b.com"

        bad_http = _Http(_Resp(500))
        with patch.object(el, "AsyncHttpClient", return_value=bad_http):
            assert await el._send_magic("a@b.com") == (False, "HTTP 500")

        err_http = _Http(exc=RuntimeError("network"))
        with patch.object(el, "AsyncHttpClient", return_value=err_http):
            ok, err = await el._send_magic("a@b.com")
        assert ok is False and "network" in err
        assert err_http.closed is True

    @pytest.mark.asyncio
    async def test_submit_otp_success_cookie_and_error_paths(self):
        http = _Http(
            _Resp(
                200,
                cookies=[
                    "other=1",
                    f"{el.SESSION_COOKIE_NAME}=sess123; Path=/; HttpOnly",
                ],
            )
        )
        with patch.object(el, "AsyncHttpClient", return_value=http):
            ok, err, cookie = await el._submit_otp("a@b.com", "123456")
        assert (
            ok is True and err == "" and cookie == f"{el.SESSION_COOKIE_NAME}=sess123"
        )
        assert http.requests[0][2]["data"] == "email=a%40b.com&otp=123456"
        assert http.closed is True

        with patch.object(el, "AsyncHttpClient", return_value=_Http(_Resp(401))):
            ok2, err2, cookie2 = await el._submit_otp("a@b.com", "000000")
        assert ok2 is False and "无效" in err2 and cookie2 == ""

        with patch.object(el, "AsyncHttpClient", return_value=_Http(_Resp(500))):
            ok3, err3, _ = await el._submit_otp("a@b.com", "000000")
        assert ok3 is False and err3 == "HTTP 500"

        with patch.object(el, "AsyncHttpClient", return_value=_Http(_Resp(200))):
            ok4, err4, _ = await el._submit_otp("a@b.com", "000000")
        assert ok4 is False and "未收到会话 cookie" in err4

        with patch.object(
            el, "AsyncHttpClient", return_value=_Http(exc=RuntimeError("boom"))
        ):
            ok5, err5, _ = await el._submit_otp("a@b.com", "000000")
        assert ok5 is False and "boom" in err5


class TestExchangeAndAuthorize:
    @pytest.mark.asyncio
    async def test_exchange_code_success_http_error_and_exception(self):
        tokens = {"access_token": "AT", "refresh_token": "RT"}
        http = _Http(_Resp(200, json_data=tokens))
        with patch.object(el, "AsyncHttpClient", return_value=http):
            got, err = await el._exchange_code("code", "verifier")
        assert got == tokens and err == ""
        assert http.requests[0][1].endswith("/oauth/token")
        assert http.requests[0][2]["json"]["code"] == "code"
        assert http.closed is True

        with patch.object(
            el, "AsyncHttpClient", return_value=_Http(_Resp(400, text="bad request"))
        ):
            got2, err2 = await el._exchange_code("code", "v")
        assert got2 is None and "HTTP 400" in err2 and "bad request" in err2

        with patch.object(
            el, "AsyncHttpClient", return_value=_Http(exc=RuntimeError("timeout"))
        ):
            got3, err3 = await el._exchange_code("code", "v")
        assert got3 is None and "timeout" in err3

    @pytest.mark.asyncio
    async def test_oidc_authorize_exception_and_redirect_missing_code(self):
        http = _Http(exc=RuntimeError("net err"))
        with patch.object(el, "AsyncHttpClient", return_value=http):
            code, err = await el._oidc_authorize("cookie", "state", "verifier")
        assert code == "" and "异常" in err and http.closed is True

        resp = _Resp(
            302,
            location="https://app.trakt.tv/callback?state=state",
        )
        with patch.object(el, "AsyncHttpClient", return_value=_Http(resp)):
            code2, err2 = await el._oidc_authorize("cookie", "state", "verifier")
        assert code2 == "" and "未返回授权码" in err2

        # 200 + 非 JSON / 无 url 数据
        resp2 = _Resp(200, json_data=ValueError("bad json"))
        with patch.object(el, "AsyncHttpClient", return_value=_Http(resp2)):
            code3, err3 = await el._oidc_authorize("cookie", "state", "verifier")
        assert code3 == "" and "HTTP 200" in err3


class TestHelpers:
    def test_generate_pkce(self):
        a = el._generate_pkce()
        b = el._generate_pkce()
        assert len(a) >= 43 and a != b

    def test_resolve_expires_at(self):
        assert el._resolve_expires_at({"expires_at": "123"}) == 123
        with patch.object(el.time, "time", return_value=1000.0):
            assert el._resolve_expires_at({"expires_in": 60}) == 1060
            assert el._resolve_expires_at({}) == 1000 + el.DEFAULT_EXPIRES_IN

    def test_ensure_media_server_username_branches(self):
        with patch("app.core.accounts.get_primary_bangumi_account", return_value=None):
            el._ensure_media_server_username("u1")

        acc = {"section_name": "bangumi-u", "media_server_usernames": ["u1"]}
        with (
            patch("app.core.accounts.get_primary_bangumi_account", return_value=acc),
            patch("app.core.accounts.save_bangumi_account") as save,
        ):
            el._ensure_media_server_username("u1")
        save.assert_not_called()

        acc2 = {"section_name": "bangumi-u", "media_server_usernames": ["old"]}
        with (
            patch("app.core.accounts.get_primary_bangumi_account", return_value=acc2),
            patch("app.core.accounts.save_bangumi_account") as save2,
        ):
            el._ensure_media_server_username("new_user")
        save2.assert_called_once()
        assert acc2["media_server_usernames"] == ["old", "new_user"]

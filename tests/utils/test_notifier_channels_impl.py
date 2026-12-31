"""通知渠道实现（企业微信 / 钉钉 / 站内信 / 邮件与 Webhook 剩余分支）测试。"""

from __future__ import annotations

import json
import smtplib
from unittest.mock import MagicMock, patch

import pytest

from app.utils.notifier.channels import ChannelSendResult
from app.utils.notifier.channels_impl import (
    DingTalkChannel,
    EmailChannel,
    InAppChannel,
    WebhookChannel,
    WeChatWorkChannel,
    _parse_headers,
)


def _http_response(status_code: int = 200, json_value=None, json_error=False):
    resp = MagicMock()
    resp.status_code = status_code
    if json_error:
        resp.json.side_effect = ValueError("not json")
    else:
        resp.json.return_value = (
            json_value if json_value is not None else {"errcode": 0}
        )
    return resp


def _sender(mock_client_cls, response=None, side_effect=None):
    sender = mock_client_cls.return_value.prefix.return_value.success_tpl.return_value.failure_tpl.return_value
    if side_effect is not None:
        sender.post.side_effect = side_effect
    elif response is not None:
        sender.post.return_value = response
    return sender


def _payload() -> dict:
    return {
        "title": "更新提醒",
        "timestamp": "2026-12-24 00:00:00",
        "anime": "测试番剧",
        "episode": "第 3 集",
        "user": "alice",
        "user_name": "fallback-user",
        "source": "plex",
        "error": "boom",
        "error_message": "fallback-err",
    }


class TestParseHeadersExtra:
    def test_fallback_handles_multiple_colons_and_whitespace(self):
        headers = _parse_headers("X-One: a:b,  X-Two :  value  , ignored")
        assert headers["X-One"] == "a:b"
        assert headers["X-Two"] == "value"

    def test_non_string_object_uses_str(self):
        headers = _parse_headers(123)
        assert "User-Agent" in headers

    def test_json_non_dict_falls_back_to_comma_parser(self):
        headers = _parse_headers('["a"]')
        assert "User-Agent" in headers


class TestWebhookChannelExtra:
    def test_get_uses_params_and_headers(self):
        channel = WebhookChannel(
            "wh", {"url": "https://hook", "method": "get", "headers": "X-Test: 1"}
        )
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            sender = mock_cls.return_value.prefix.return_value.success_tpl.return_value.failure_tpl.return_value
            sender.get.return_value = _http_response(200)
            result = channel.send("mark_failed", {"title": "t"})
        assert result == ChannelSendResult(
            True, channel_id="wh", channel_name="Webhook"
        )
        args, kwargs = sender.get.call_args
        assert args[0] == "https://hook"
        assert kwargs["params"] == {"title": "t"}
        assert kwargs["headers"]["X-Test"] == "1"

    def test_non_success_status_includes_message(self):
        channel = WebhookChannel("wh", {"url": "https://hook"})
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            sender = mock_cls.return_value.prefix.return_value.success_tpl.return_value.failure_tpl.return_value
            sender.post.return_value = _http_response(503)
            result = channel.send("mark_failed", {})
        assert result.success is False
        assert result.message == "HTTP 503"


class TestEmailChannelExtra:
    def test_from_falls_back_to_username_and_no_login_without_password(self):
        channel = EmailChannel(
            "em",
            {
                "smtp_server": "smtp.example.com",
                "smtp_port": 25,
                "smtp_username": "sender@example.com",
                "smtp_password": "",
                "smtp_use_tls": False,
                "email_to": "dest@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl.smtplib.SMTP") as mock_smtp:
            server = mock_smtp.return_value
            result = channel.send("type-x", {"a": 1}, rendered=None)
        assert result.success is True
        assert server.starttls.call_count == 0
        assert server.login.call_count == 0
        msg = server.send_message.call_args.args[0]
        assert msg["From"] == "sender@example.com"
        assert msg["Subject"] == "[Bangumi-Syncer] type-x"
        assert (
            "plain"
            in server.send_message.call_args.args[0].get_payload()[0].get_content_type()
        )

    def test_ssl_quit_error_swallowed_and_generic_exception(self):
        channel = EmailChannel(
            "em",
            {
                "smtp_server": "smtp.example.com",
                "smtp_port": 465,
                "smtp_username": "u",
                "smtp_password": "p",
                "email_to": "dest@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl.smtplib.SMTP_SSL") as mock_ssl:
            server = mock_ssl.return_value
            server.quit.side_effect = RuntimeError("quit fail")
            result = channel.send("t", {}, {"subject": "s", "body": "b"})
        assert result.success is True

        channel_tls = EmailChannel(
            "em",
            {
                "smtp_server": "smtp.example.com",
                "smtp_port": 587,
                "smtp_username": "u",
                "smtp_password": "p",
                "email_to": "dest@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl.smtplib.SMTP") as mock_smtp:
            mock_smtp.side_effect = RuntimeError("connect fail")
            result = channel_tls.send("t", {}, {"subject": "s", "body": "b"})
        assert result.success is False
        assert "connect fail" in result.message

    def test_smtp_auth_error_message(self):
        channel = EmailChannel(
            "em",
            {
                "smtp_server": "smtp.example.com",
                "smtp_port": 587,
                "smtp_username": "u",
                "smtp_password": "p",
                "email_to": "dest@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl.smtplib.SMTP") as mock_smtp:
            mock_smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(
                535, b"bad"
            )
            result = channel.send("t", {}, {"subject": "s", "body": "b"})
        assert result.success is False
        assert result.message


class TestWeChatWorkExtra:
    def test_build_url_variants(self):
        assert WeChatWorkChannel("c", {})._build_url() == ""
        assert (
            WeChatWorkChannel("c", {"key": "abc"})._build_url()
            == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"
        )
        assert (
            WeChatWorkChannel("c", {"key": "https://custom/hook"})._build_url()
            == "https://custom/hook"
        )

    def test_content_builders_full_and_minimal(self):
        payload = _payload()
        text = WeChatWorkChannel._build_text_content(payload)
        for expected in (
            "更新提醒",
            "时间:",
            "番剧: 测试番剧 第 3 集",
            "用户: alice",
            "来源: plex",
            "错误: boom",
        ):
            assert expected in text
        minimal = WeChatWorkChannel._build_text_content(
            {"title": "T", "user_name": "u2", "error_message": "e2"}
        )
        assert "用户: u2" in minimal and "错误: e2" in minimal

        md = WeChatWorkChannel._build_markdown_content(payload)
        assert md.splitlines()[0] == "**更新提醒**"
        assert "> 番剧: 测试番剧 第 3 集" in md and "> 错误: boom" in md
        assert WeChatWorkChannel._build_markdown_content({}).startswith("**通知**")

    def test_render_template_value_recursive(self):
        value = {"a": "{x}", "b": ["{x}", 3, {"c": "{y}"}]}
        out = WeChatWorkChannel._render_template_value(value, {"x": "1", "y": "2"})
        assert out == {"a": "1", "b": ["1", 3, {"c": "2"}]}

    def test_send_missing_key(self):
        channel = WeChatWorkChannel("wecom", {})
        result = channel.send("t", {})
        assert result.success is False
        assert "key" in result.message

    @pytest.mark.parametrize(
        "msg_type,template,expected_msgtype",
        [
            ("text", "", "text"),
            ("markdown", "", "markdown"),
            (
                "text",
                json.dumps({"msgtype": "text", "text": {"content": "{title}"}}),
                "text",
            ),
            ("markdown", "not-json", "markdown"),
        ],
    )
    def test_send_success_variants(self, msg_type, template, expected_msgtype):
        cfg = {"key": "abc", "msg_type": msg_type}
        if template:
            cfg["template"] = template
        channel = WeChatWorkChannel("wecom", cfg)
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            sender = _sender(mock_cls, _http_response(200, {"errcode": 0}))
            result = channel.send("t", _payload())
        assert result.success is True
        body = sender.post.call_args.kwargs["json"]
        assert body["msgtype"] == expected_msgtype
        if template and msg_type == "text":
            assert body["text"]["content"] == "更新提醒"

    def test_send_errcode_http_and_exception(self):
        channel = WeChatWorkChannel("wecom", {"key": "abc"})
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(200, {"errcode": 40001, "errmsg": "bad"}))
            result = channel.send("t", _payload())
        assert result.success is False
        assert "errcode=40001" in result.message

        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(500))
            result = channel.send("t", _payload())
        assert result.success is False and result.message == "HTTP 500"

        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, side_effect=RuntimeError("down"))
            result = channel.send("t", _payload())
        assert result.success is False and "down" in result.message

    def test_send_non_json_success_response_treated_as_ok(self):
        channel = WeChatWorkChannel("wecom", {"key": "abc"})
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(200, json_error=True))
            result = channel.send("t", {})
        assert result.success is True


class TestDingTalkExtra:
    def test_build_url_variants(self):
        assert DingTalkChannel("d", {})._build_url() == ""
        assert (
            DingTalkChannel("d", {"access_token": "tok"})._build_url()
            == "https://oapi.dingtalk.com/robot/send?access_token=tok"
        )
        assert (
            DingTalkChannel("d", {"access_token": "https://custom?x=1"})._build_url()
            == "https://custom?x=1"
        )
        with patch("app.utils.notifier.channels_impl.time.time", return_value=1.5):
            signed = DingTalkChannel(
                "d", {"access_token": "tok", "secret": "sec"}
            )._build_url()
        assert "timestamp=1500" in signed and "&sign=" in signed
        with patch("app.utils.notifier.channels_impl.time.time", return_value=2):
            signed_raw = DingTalkChannel(
                "d", {"access_token": "https://custom?x=1", "secret": "sec"}
            )._build_url()
        assert signed_raw.startswith("https://custom?x=1&timestamp=2000&sign=")

    def test_content_builders(self):
        payload = _payload()
        text = DingTalkChannel._build_text_content(payload)
        assert "番剧: 测试番剧 第 3 集" in text and "错误: boom" in text
        minimal = DingTalkChannel._build_text_content(
            {"title": "T", "user_name": "u2", "error_message": "e2"}
        )
        assert "用户: u2" in minimal and "错误: e2" in minimal

        title, md = DingTalkChannel._build_markdown_content(payload)
        assert title == "更新提醒"
        assert "- 番剧: 测试番剧 第 3 集" in md and "- 错误: boom" in md
        default_title, default_md = DingTalkChannel._build_markdown_content({})
        assert default_title == "通知" and "- 时间:" in default_md

    def test_render_template_value_recursive(self):
        value = {"x": "{a}", "y": ["{b}", 2]}
        assert DingTalkChannel._render_template_value(value, {"a": "A", "b": "B"}) == {
            "x": "A",
            "y": ["B", 2],
        }

    def test_send_missing_token(self):
        result = DingTalkChannel("d", {}).send("t", {})
        assert result.success is False and "access_token" in result.message

    @pytest.mark.parametrize(
        "msg_type,template,expected_msgtype",
        [
            ("text", "", "text"),
            ("markdown", "", "markdown"),
            ("markdown", "not-json", "markdown"),
            (
                "text",
                json.dumps({"msgtype": "markdown", "markdown": {"title": "{title}"}}),
                "markdown",
            ),
        ],
    )
    def test_send_success_variants(self, msg_type, template, expected_msgtype):
        cfg = {"access_token": "tok", "msg_type": msg_type}
        if template:
            cfg["template"] = template
        channel = DingTalkChannel("d", cfg)
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            sender = _sender(mock_cls, _http_response(200, {"errcode": 0}))
            result = channel.send("t", _payload())
        assert result.success is True
        body = sender.post.call_args.kwargs["json"]
        assert body["msgtype"] == expected_msgtype
        if template and "{title}" in template:
            assert body["markdown"]["title"] == "更新提醒"

    def test_send_errcode_http_and_exception(self):
        channel = DingTalkChannel("d", {"access_token": "tok"})
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(200, {"errcode": 1, "errmsg": "bad"}))
            result = channel.send("t", _payload())
        assert result.success is False and "errcode=1" in result.message

        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(502))
            result = channel.send("t", _payload())
        assert result.success is False and result.message == "HTTP 502"

        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, side_effect=RuntimeError("boom"))
            result = channel.send("t", _payload())
        assert result.success is False and "boom" in result.message

    def test_send_non_json_response_success(self):
        channel = DingTalkChannel("d", {"access_token": "tok"})
        with patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_cls:
            _sender(mock_cls, _http_response(200, json_error=True))
            result = channel.send("t", {})
        assert result.success is True


class TestInAppChannel:
    def test_enabled_follows_config_and_send_returns_success(self):
        enabled = InAppChannel("in_app", {"in_app_notification": True})
        disabled = InAppChannel("in_app", {"in_app_notification": False})
        assert enabled.enabled is True
        assert disabled.enabled is False
        result = enabled.send("t", {})
        assert result == ChannelSendResult(
            True, channel_id="in_app", channel_name="站内信"
        )


class TestSmtpProxySupport:
    def test_connect_http_proxy_tunnel_success_with_basic_auth(self):
        from app.utils.notifier.channels_impl import _connect_http_proxy_tunnel

        fake_sock = MagicMock()
        fake_sock.recv.side_effect = [b"HTTP/1.1 200 Connection Established\r\n\r\n"]
        with patch(
            "app.utils.notifier.channels_impl.socket.create_connection",
            return_value=fake_sock,
        ) as mock_conn:
            sock = _connect_http_proxy_tunnel(
                "http://user:pass@127.0.0.1:7890", "smtp.gmail.com", 465, 30
            )
        assert sock is fake_sock
        mock_conn.assert_called_once_with(("127.0.0.1", 7890), 30)
        sent = fake_sock.sendall.call_args.args[0].decode("ascii")
        assert sent.startswith("CONNECT smtp.gmail.com:465 HTTP/1.1\r\n")
        assert "Proxy-Authorization: Basic dXNlcjpwYXNz\r\n" in sent

    def test_connect_http_proxy_tunnel_rejects_bad_scheme_and_non_200(self):
        from app.utils.notifier.channels_impl import _connect_http_proxy_tunnel

        with pytest.raises(ValueError):
            _connect_http_proxy_tunnel(
                "socks5://127.0.0.1:1080", "smtp.example.com", 465, 10
            )

        fake_sock = MagicMock()
        fake_sock.recv.side_effect = [b"HTTP/1.1 407 Proxy Auth Required\r\n\r\n"]
        with patch(
            "app.utils.notifier.channels_impl.socket.create_connection",
            return_value=fake_sock,
        ):
            with pytest.raises(OSError, match="407"):
                _connect_http_proxy_tunnel(
                    "http://127.0.0.1:7890", "smtp.example.com", 465, 10
                )
        fake_sock.close.assert_called_once()

    def test_resolve_smtp_proxy_auto_and_explicit(self):
        from app.utils.notifier.channels_impl import _resolve_smtp_proxy

        assert _resolve_smtp_proxy("") == ""
        assert _resolve_smtp_proxy("http://127.0.0.1:7890") == "http://127.0.0.1:7890"
        with patch(
            "app.utils.notifier.channels_impl.config_manager.get",
            return_value="http://192.168.1.2:7890",
        ):
            assert _resolve_smtp_proxy("auto") == "http://192.168.1.2:7890"

    def test_email_channel_uses_proxied_smtp_classes(self):
        channel_ssl = EmailChannel(
            "em1",
            {
                "smtp_server": "smtp.gmail.com",
                "smtp_port": 465,
                "smtp_username": "u@gmail.com",
                "smtp_password": "secret",
                "smtp_proxy": "http://127.0.0.1:7890",
                "email_to": "to@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl._ProxiedSMTPSSL") as mock_ssl:
            res = channel_ssl.send("t", {}, {"subject": "s", "body": "b"})
        assert res.success is True
        assert mock_ssl.call_args.args[:3] == (
            "http://127.0.0.1:7890",
            "smtp.gmail.com",
            465,
        )

        channel_tls = EmailChannel(
            "em2",
            {
                "smtp_server": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_username": "u@gmail.com",
                "smtp_password": "secret",
                "smtp_use_tls": True,
                "smtp_proxy": "http://127.0.0.1:7890",
                "email_to": "to@example.com",
            },
        )
        with patch("app.utils.notifier.channels_impl._ProxiedSMTP") as mock_tls:
            res2 = channel_tls.send("t", {}, {"subject": "s", "body": "b"})
        assert res2.success is True
        assert mock_tls.call_args.args[:3] == (
            "http://127.0.0.1:7890",
            "smtp.gmail.com",
            587,
        )
        mock_tls.return_value.starttls.assert_called_once()


class TestTelegramPhotoUpload:
    def test_telegram_safe_photo_url_rewrites_bgm_cover(self):
        from app.utils.notifier.channels_impl import _telegram_safe_photo_url

        assert (
            _telegram_safe_photo_url("https://lain.bgm.tv/pic/cover/l/ab/cd.jpg")
            == "https://lain.bgm.tv/r/800/pic/cover/l/ab/cd.jpg"
        )
        assert (
            _telegram_safe_photo_url(
                "https://bgmimg.example.com/r/400/pic/cover/m/1.jpg"
            )
            == "https://bgmimg.example.com/r/800/pic/cover/m/1.jpg"
        )
        assert (
            _telegram_safe_photo_url("https://example.com/other.png")
            == "https://example.com/other.png"
        )

    def test_webhook_send_photo_uploads_multipart_file(self):
        channel = WebhookChannel(
            "wh-tg",
            {
                "url": "https://api.telegram.org/botTOKEN/sendPhoto",
                "method": "POST",
                "headers": '{"Content-Type": "application/json", "X-Custom": "1"}',
                "upload_photo": True,
            },
        )
        img_resp = MagicMock(status_code=200, content=b"\x89PNG\r\n")
        img_resp.headers = {"content-type": "image/png"}
        tg_resp = _http_response(200, {"ok": True})

        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.get.return_value = img_resp
        fake_client.post.return_value = tg_resp

        with (
            patch(
                "app.utils.notifier.channels_impl.config_manager.get_dev_http_snapshot",
                return_value={
                    "script_proxy": "http://127.0.0.1:7890",
                    "ssl_verify": True,
                },
            ),
            patch(
                "app.utils.notifier.channels_impl.create_sync_client",
                return_value=fake_client,
            ),
        ):
            res = channel.send(
                "mark_success",
                {
                    "chat_id": "12345",
                    "photo": "https://lain.bgm.tv/pic/cover/l/aa/bb.jpg",
                    "caption": "已同步",
                },
            )

        assert res.success is True
        fake_client.get.assert_called_once_with(
            "https://lain.bgm.tv/r/800/pic/cover/l/aa/bb.jpg"
        )
        post_kwargs = fake_client.post.call_args.kwargs
        assert post_kwargs["data"] == {"chat_id": "12345", "caption": "已同步"}
        assert post_kwargs["files"]["photo"] == (
            "cover.png",
            b"\x89PNG\r\n",
            "image/png",
        )
        assert "Content-Type" not in post_kwargs["headers"]
        assert post_kwargs["headers"]["X-Custom"] == "1"

    def test_webhook_send_photo_falls_back_to_send_message_on_invalid_dimensions(self):
        channel = WebhookChannel(
            "wh-tg",
            {
                "url": "https://api.telegram.org/botTOKEN/sendPhoto",
                "method": "POST",
                "upload_photo": True,
            },
        )
        img_resp = MagicMock(status_code=200, content=b"imgdata")
        img_resp.headers = {"content-type": "image/jpeg"}
        bad_dim = _http_response(
            400, {"ok": False, "description": "Bad Request: PHOTO_INVALID_DIMENSIONS"}
        )
        msg_ok = _http_response(200, {"ok": True})

        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.get.return_value = img_resp
        fake_client.post.side_effect = [bad_dim, msg_ok]

        with (
            patch(
                "app.utils.notifier.channels_impl.config_manager.get_dev_http_snapshot",
                return_value={"script_proxy": "", "ssl_verify": True},
            ),
            patch(
                "app.utils.notifier.channels_impl.create_sync_client",
                return_value=fake_client,
            ),
        ):
            res = channel.send(
                "mark_success",
                {
                    "chat_id": "12345",
                    "photo": "https://example.com/tall.jpg",
                    "caption": "同步成功正文",
                },
            )

        assert res.success is True
        assert fake_client.post.call_count == 2
        fallback_args, fallback_kwargs = fake_client.post.call_args_list[1]
        assert fallback_args[0] == "https://api.telegram.org/botTOKEN/sendMessage"
        assert fallback_kwargs["data"] == {"chat_id": "12345", "text": "同步成功正文"}

    def test_webhook_send_photo_download_failure_falls_back_to_json_post(self):
        channel = WebhookChannel(
            "wh-tg",
            {
                "url": "https://api.telegram.org/botTOKEN/sendPhoto",
                "method": "POST",
                "upload_photo": True,
            },
        )
        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.get.side_effect = RuntimeError("timeout")

        with (
            patch(
                "app.utils.notifier.channels_impl.config_manager.get_dev_http_snapshot",
                return_value={"script_proxy": "", "ssl_verify": True},
            ),
            patch(
                "app.utils.notifier.channels_impl.create_sync_client",
                return_value=fake_client,
            ),
            patch("app.utils.notifier.channels_impl.SyncHttpClient") as mock_sync_cls,
        ):
            sender = _sender(mock_sync_cls, _http_response(200))
            res = channel.send(
                "mark_success",
                {"chat_id": "1", "photo": "https://example.com/a.jpg"},
            )

        assert res.success is True
        sender.post.assert_called_once()

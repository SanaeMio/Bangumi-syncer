"""Webhook / Email / In-App 三种渠道实现

每个渠道类继承 :class:`NotificationChannel`，仅关心「如何把一个已渲染好的 payload
发出去」，不再关心模板查找、冷却策略、路由等业务逻辑 —— 这些均由上层
:class:`NotificationService` 和 :class:`NotificationTemplateManager` 负责。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import smtplib
import socket
import ssl
import time
import urllib.parse
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from typing import Any

from ...core.config import config_manager
from ...core.logging import logger
from ...utils.http_base import SyncHttpClient
from ...utils.http_client import create_sync_client
from .channels import ChannelSendResult, NotificationChannel

# ─────────────────────────────────────────────────────────────────────────
# 通用工具
# ─────────────────────────────────────────────────────────────────────────


def _parse_headers(headers_str: str) -> dict[str, str]:
    """解析 webhook 自定义请求头，兼容 JSON / 逗号分隔键值对。"""
    headers: dict[str, str] = {"User-Agent": "Bangumi-Syncer-Notifier"}
    if not headers_str:
        return headers
    if not isinstance(headers_str, str):
        headers_str = str(headers_str)
    try:
        import json

        parsed = json.loads(headers_str)
        if isinstance(parsed, dict):
            headers.update({str(k): str(v) for k, v in parsed.items()})
    except Exception:
        for h in headers_str.split(","):
            if ":" in h:
                k, v = h.split(":", 1)
                headers[k.strip()] = v.strip()
    return headers


def _as_bool(value: Any, default: bool = False) -> bool:
    """将配置值归一为布尔值，兼容字符串 'true'/'false'/'1'/'0'。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    raw = str(value).strip().lower()
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off", ""):
        return False
    return default


def _connect_http_proxy_tunnel(
    proxy_url: str, host: str, port: int, timeout: float | None
) -> socket.socket:
    """通过 HTTP CONNECT 代理建立到目标 host:port 的 TCP 隧道。"""
    parsed = urllib.parse.urlsplit(proxy_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("SMTP 代理地址仅支持 http:// 或 https://")
    if not parsed.hostname:
        raise ValueError("SMTP 代理地址缺少主机名")

    proxy_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    raw = socket.create_connection((parsed.hostname, proxy_port), timeout)
    try:
        authority = f"{host}:{port}"
        lines = [
            f"CONNECT {authority} HTTP/1.1",
            f"Host: {authority}",
            "Proxy-Connection: Keep-Alive",
        ]
        if parsed.username is not None:
            credentials = (
                f"{urllib.parse.unquote(parsed.username)}:"
                f"{urllib.parse.unquote(parsed.password or '')}"
            ).encode()
            token = base64.b64encode(credentials).decode("ascii")
            lines.append(f"Proxy-Authorization: Basic {token}")
        raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))

        response = b""
        while b"\r\n\r\n" not in response:
            chunk = raw.recv(4096)
            if not chunk:
                raise OSError("SMTP 代理在返回 CONNECT 响应前关闭了连接")
            response += chunk
            if len(response) > 65536:
                raise OSError("SMTP 代理 CONNECT 响应头过大")

        status_line = response.split(b"\r\n", 1)[0]
        parts = status_line.split(b" ", 2)
        if len(parts) < 2 or parts[1] != b"200":
            safe_status = status_line.decode("ascii", "replace")[:200]
            raise OSError(f"SMTP 代理 CONNECT 握手失败: {safe_status}")
        return raw
    except Exception:
        raw.close()
        raise


class _ProxiedSMTP(smtplib.SMTP):
    """经由 HTTP CONNECT 隧道连接的 SMTP 客户端（支持 STARTTLS）。"""

    def __init__(self, proxy_url: str, *args: Any, **kwargs: Any) -> None:
        self._proxy_url = proxy_url
        super().__init__(*args, **kwargs)

    def _get_socket(self, host: str, port: int, timeout: float):
        return _connect_http_proxy_tunnel(self._proxy_url, host, port, timeout)


class _ProxiedSMTPSSL(smtplib.SMTP_SSL):
    """经由 HTTP CONNECT 隧道连接的 SMTP_SSL 客户端。"""

    def __init__(self, proxy_url: str, *args: Any, **kwargs: Any) -> None:
        self._proxy_url = proxy_url
        super().__init__(*args, **kwargs)

    def _get_socket(self, host: str, port: int, timeout: float):
        tunnel = _connect_http_proxy_tunnel(self._proxy_url, host, port, timeout)
        try:
            return self.context.wrap_socket(tunnel, server_hostname=host)
        except Exception:
            tunnel.close()
            raise


def _resolve_smtp_proxy(raw_proxy: Any) -> str:
    """解析邮件渠道代理配置：空串直连，'auto' 复用 [dev] script_proxy。"""
    value = str(raw_proxy or "").strip()
    if not value:
        return ""
    if value.lower() == "auto":
        return str(config_manager.get("dev", "script_proxy", fallback="") or "").strip()
    return value


def _telegram_safe_photo_url(photo_url: str) -> str:
    """对 Bangumi 封面地址请求 800px 规格，避免原图尺寸超限导致 Telegram 拒收。"""
    if "/pic/cover/" not in photo_url:
        return photo_url
    return re.sub(
        r"/(?:r/\d+/)?pic/cover/",
        "/r/800/pic/cover/",
        photo_url,
        count=1,
    )


# ─────────────────────────────────────────────────────────────────────────
# Webhook 渠道
# ─────────────────────────────────────────────────────────────────────────


class WebhookChannel(NotificationChannel):
    """Webhook 推送渠道

    配置字段：``url``, ``method``(GET/POST), ``headers``, ``types``,
    ``upload_photo``（Telegram ``sendPhoto`` 服务端下载后文件上传）,
    ``template``（预留自定义 JSON 模板，优先于模板目录查找）。
    """

    channel_type = "webhook"
    channel_label = "Webhook"

    def _send_telegram_photo_multipart(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> ChannelSendResult | None:
        """服务端下载图片并以 multipart/form-data 上传至 Telegram sendPhoto。

        返回 ``None`` 表示下载图片失败，调用方应回退到普通 JSON 请求路径。
        """
        photo_url = str(payload.get("photo") or "").strip()
        if not photo_url.startswith(("http://", "https://")):
            return None

        dev_snapshot = config_manager.get_dev_http_snapshot()
        proxy = str(dev_snapshot.get("script_proxy") or "").strip() or None
        ssl_verify = bool(dev_snapshot.get("ssl_verify", True))

        # 去掉手工 Content-Type，交由 httpx 自动生成 multipart boundary
        upload_headers = {
            k: v for k, v in headers.items() if k.lower() != "content-type"
        }

        with create_sync_client(
            proxy=proxy,
            verify=ssl_verify,
            timeout=20.0,
            follow_redirects=True,
        ) as client:
            try:
                download_url = _telegram_safe_photo_url(photo_url)
                img_resp = client.get(download_url)
                img_resp.raise_for_status()
                content_type = (
                    img_resp.headers.get("content-type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if not content_type.startswith("image/") or not img_resp.content:
                    raise ValueError(f"非图片响应类型: {content_type or 'unknown'}")
                image_bytes = img_resp.content
            except Exception as e:
                logger.warning(
                    f"Webhook#{self.channel_id} 服务端下载封面失败，回退为 URL 发送: {e}"
                )
                return None

            ext_map = {
                "image/png": "png",
                "image/webp": "webp",
                "image/gif": "gif",
            }
            ext = ext_map.get(content_type, "jpg")
            form_data = {
                str(k): str(v)
                for k, v in payload.items()
                if k != "photo" and v is not None
            }
            response = client.post(
                url,
                data=form_data,
                files={"photo": (f"cover.{ext}", image_bytes, content_type)},
                headers=upload_headers,
            )

            if response.status_code < 300:
                return ChannelSendResult(
                    success=True,
                    channel_id=self.channel_id,
                    channel_name=self.channel_label,
                )

            try:
                err_desc = str(response.json().get("description", ""))
            except Exception:
                err_desc = (response.text or "")[:300]

            # 图片尺寸不合法时自动降级为纯文本 sendMessage，避免丢失通知
            if "PHOTO_INVALID_DIMENSIONS" in err_desc:
                fallback_data = {k: v for k, v in form_data.items() if k != "caption"}
                fallback_data["text"] = form_data.get("caption", "Bangumi 同步通知")
                fallback_url = url.rsplit("/", 1)[0] + "/sendMessage"
                fallback_resp = client.post(
                    fallback_url,
                    data=fallback_data,
                    headers=upload_headers,
                )
                if fallback_resp.status_code < 300:
                    return ChannelSendResult(
                        success=True,
                        channel_id=self.channel_id,
                        channel_name=self.channel_label,
                    )

            logger.warning(
                f"Webhook#{self.channel_id} 服务端传图返回非成功状态码: "
                f"{response.status_code} {err_desc}"
            )
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=f"HTTP {response.status_code}",
            )

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        url = self.config.get("url", "")
        method = str(self.config.get("method", "POST")).upper()
        headers = _parse_headers(self.config.get("headers", ""))
        upload_photo = _as_bool(self.config.get("upload_photo", False))

        try:
            if (
                upload_photo
                and method == "POST"
                and str(url).rstrip("/").endswith("/sendPhoto")
                and isinstance(payload, dict)
            ):
                multipart_result = self._send_telegram_photo_multipart(
                    url, payload, headers
                )
                if multipart_result is not None:
                    return multipart_result

            client = (
                SyncHttpClient(
                    label=f"Webhook#{self.channel_id}", timeout=10.0, max_retries=0
                )
                .prefix("🔔")
                .success_tpl("通知发送成功")
                .failure_tpl("通知发送失败")
            )

            if method == "GET":
                response = client.get(url, params=payload, headers=headers)
            else:
                response = client.post(url, json=payload, headers=headers)

            if response.status_code < 300:
                return ChannelSendResult(
                    success=True,
                    channel_id=self.channel_id,
                    channel_name=self.channel_label,
                )
            logger.warning(
                f"Webhook#{self.channel_id} 返回非成功状态码: {response.status_code}"
            )
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=f"HTTP {response.status_code}",
            )
        except Exception as e:
            logger.error(f"Webhook#{self.channel_id} 发送异常: {e}")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=str(e),
            )


# ─────────────────────────────────────────────────────────────────────────
# Email 渠道
# ─────────────────────────────────────────────────────────────────────────


class EmailChannel(NotificationChannel):
    """邮件推送渠道

    配置字段：``smtp_server``, ``smtp_port``, ``smtp_username``,
    ``smtp_password``, ``smtp_use_tls``, ``smtp_proxy``, ``email_from``,
    ``email_to``, ``email_subject``, ``types``。
    """

    channel_type = "email"
    channel_label = "Email"

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        subject = (rendered or {}).get("subject") or ""
        body = (rendered or {}).get("body") or ""
        html = (rendered or {}).get("html")

        smtp_server = self.config.get("smtp_server", "")
        smtp_port = int(self.config.get("smtp_port", 587))
        smtp_username = self.config.get("smtp_username", "")
        smtp_password = self.config.get("smtp_password", "")
        smtp_use_tls = bool(self.config.get("smtp_use_tls", True))
        smtp_proxy = _resolve_smtp_proxy(self.config.get("smtp_proxy", ""))
        from_email = self.config.get("email_from") or smtp_username
        to_email = self.config.get("email_to", "")

        if not to_email:
            logger.warning(f"邮件渠道 {self.channel_id} 未配置收件人，跳过")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message="缺少收件人地址",
            )

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject or f"[Bangumi-Syncer] {notification_type}"
        msg["From"] = from_email
        msg["To"] = to_email
        msg["Date"] = formatdate(localtime=True)

        msg.attach(MIMEText(body or str(payload), "plain", "utf-8"))
        if html:
            msg.attach(MIMEText(html, "html", "utf-8"))

        try:
            if smtp_port == 465:
                context = ssl.create_default_context()
                if smtp_proxy:
                    server = _ProxiedSMTPSSL(
                        smtp_proxy,
                        smtp_server,
                        smtp_port,
                        timeout=30,
                        context=context,
                    )
                else:
                    server = smtplib.SMTP_SSL(
                        smtp_server, smtp_port, timeout=30, context=context
                    )
            else:
                if smtp_proxy:
                    server = _ProxiedSMTP(
                        smtp_proxy, smtp_server, smtp_port, timeout=30
                    )
                else:
                    server = smtplib.SMTP(smtp_server, smtp_port, timeout=30)
                if smtp_use_tls:
                    server.starttls()

            try:
                if smtp_username and smtp_password:
                    server.login(smtp_username, smtp_password)
                server.send_message(msg)
                logger.debug(f"邮件发送成功: {to_email} (channel={self.channel_id})")
                return ChannelSendResult(
                    success=True,
                    channel_id=self.channel_id,
                    channel_name=self.channel_label,
                )
            finally:
                try:
                    server.quit()
                except Exception:
                    pass
        except smtplib.SMTPAuthenticationError as e:
            logger.error(f"邮件认证失败 (channel={self.channel_id}): {e}")
            err_msg = str(e)
        except smtplib.SMTPException as e:
            logger.error(f"SMTP 错误 (channel={self.channel_id}): {e}")
            err_msg = str(e)
        except Exception as e:
            logger.error(f"邮件发送失败 (channel={self.channel_id}): {e}")
            err_msg = str(e)
        else:
            err_msg = ""

        return ChannelSendResult(
            success=False,
            channel_id=self.channel_id,
            channel_name=self.channel_label,
            message=err_msg,
        )


# ─────────────────────────────────────────────────────────────────────────
# 企业微信渠道
# ─────────────────────────────────────────────────────────────────────────


class WeChatWorkChannel(NotificationChannel):
    """企业微信群机器人渠道

    配置字段：``key``（机器人 webhook key，或完整 URL）、``msg_type``
    （``text`` / ``markdown``，默认 ``text``）、``types``。
    """

    channel_type = "wecom"
    channel_label = "企业微信"

    _API_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"

    def _build_url(self) -> str:
        """从配置中推导完整 URL：支持直接填 key 或完整 URL。"""
        raw = str(self.config.get("key", "")).strip()
        if not raw:
            return ""
        if raw.startswith("http"):
            return raw
        return f"{self._API_BASE}?key={raw}"

    @staticmethod
    def _build_text_content(payload: dict[str, Any]) -> str:
        """从 payload 构造纯文本消息内容。"""
        lines: list[str] = []
        title = payload.get("title", "")
        if title:
            lines.append(str(title))
        lines.append(f"时间: {payload.get('timestamp', '')}")
        anime = payload.get("anime") or payload.get("title", "")
        if anime:
            ep = payload.get("episode", "")
            lines.append(f"番剧: {anime} {ep}".rstrip())
        user = payload.get("user") or payload.get("user_name", "")
        if user:
            lines.append(f"用户: {user}")
        source = payload.get("source", "")
        if source:
            lines.append(f"来源: {source}")
        err = payload.get("error") or payload.get("error_message", "")
        if err:
            lines.append(f"错误: {err}")
        return "\n".join(lines)

    @staticmethod
    def _build_markdown_content(payload: dict[str, Any]) -> str:
        """从 payload 构造 Markdown 消息内容。"""
        title = payload.get("title", "通知")
        parts: list[str] = [f"**{title}**"]
        parts.append(f"> 时间: {payload.get('timestamp', '')}")
        anime = payload.get("anime") or payload.get("title", "")
        if anime:
            ep = payload.get("episode", "")
            parts.append(f"> 番剧: {anime} {ep}".rstrip())
        user = payload.get("user") or payload.get("user_name", "")
        if user:
            parts.append(f"> 用户: {user}")
        source = payload.get("source", "")
        if source:
            parts.append(f"> 来源: {source}")
        err = payload.get("error") or payload.get("error_message", "")
        if err:
            parts.append(f"> 错误: {err}")
        return "\n".join(parts)

    @staticmethod
    def _render_template_value(value: Any, data: dict[str, Any]) -> Any:
        """递归渲染模板值中的占位符"""
        if isinstance(value, dict):
            return {
                k: WeChatWorkChannel._render_template_value(v, data)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [
                WeChatWorkChannel._render_template_value(item, data) for item in value
            ]
        if isinstance(value, str):
            from ...utils.notifier.template_manager import NotificationTemplateManager

            return NotificationTemplateManager.render_string(value, data)
        return value

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        url = self._build_url()
        if not url:
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message="未配置企业微信 key",
            )

        msg_type = str(self.config.get("msg_type", "text")).strip().lower()
        custom_tpl = self.config.get("template", "").strip()
        if custom_tpl:
            try:
                body = json.loads(custom_tpl)
                body = self._render_template_value(body, payload)
            except json.JSONDecodeError:
                content = (
                    self._build_text_content(payload)
                    if msg_type != "markdown"
                    else self._build_markdown_content(payload)
                )
                body = {"msgtype": msg_type, msg_type: {"content": content}}
        else:
            if msg_type == "markdown":
                content = self._build_markdown_content(payload)
                body = {"msgtype": "markdown", "markdown": {"content": content}}
            else:
                content = self._build_text_content(payload)
                body = {"msgtype": "text", "text": {"content": content}}

        try:
            client = (
                SyncHttpClient(
                    label=f"WeCom#{self.channel_id}", timeout=10.0, max_retries=0
                )
                .prefix("💬")
                .success_tpl("企业微信通知发送成功")
                .failure_tpl("企业微信通知发送失败")
            )
            response = client.post(url, json=body)

            if response.status_code < 300:
                # 企业微信返回 200 但 body 中 errcode != 0 也算失败
                try:
                    resp_data = response.json()
                except Exception:
                    resp_data = {}
                errcode = resp_data.get("errcode", 0)
                if errcode == 0:
                    return ChannelSendResult(
                        success=True,
                        channel_id=self.channel_id,
                        channel_name=self.channel_label,
                    )
                errmsg = resp_data.get("errmsg", "unknown")
                logger.warning(
                    f"企业微信#{self.channel_id} 返回错误: errcode={errcode} errmsg={errmsg}"
                )
                return ChannelSendResult(
                    success=False,
                    channel_id=self.channel_id,
                    channel_name=self.channel_label,
                    message=f"errcode={errcode} {errmsg}",
                )
            logger.warning(f"企业微信#{self.channel_id} HTTP {response.status_code}")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=f"HTTP {response.status_code}",
            )
        except Exception as e:
            logger.error(f"企业微信#{self.channel_id} 发送异常: {e}")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=str(e),
            )


# ─────────────────────────────────────────────────────────────────────────
# 钉钉渠道
# ─────────────────────────────────────────────────────────────────────────


class DingTalkChannel(NotificationChannel):
    """钉钉群机器人渠道

    配置字段：``access_token``（机器人 webhook 的 access_token，或完整 URL）、
    ``secret``（加签密钥，可选）、``msg_type``（``text`` / ``markdown``，
    默认 ``text``）、``types``。

    钉钉安全设置支持「加签」方式，若配置了 ``secret`` 则自动计算签名并附加到 URL。
    """

    channel_type = "dingtalk"
    channel_label = "钉钉"

    _API_BASE = "https://oapi.dingtalk.com/robot/send"

    def _build_url(self) -> str:
        """从配置中推导完整 URL，若配置了 secret 则附加加签参数。"""
        raw = str(self.config.get("access_token", "")).strip()
        if raw.startswith("http"):
            base_url = raw
        elif raw:
            base_url = f"{self._API_BASE}?access_token={raw}"
        else:
            return ""

        secret = str(self.config.get("secret", "")).strip()
        if not secret:
            return base_url

        # 钉钉加签算法：timestamp + "\n" + secret 做 HMAC-SHA256，再 base64 编码
        timestamp = str(round(time.time() * 1000))
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(
            secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        separator = "&" if "?" in base_url else "?"
        return f"{base_url}{separator}timestamp={timestamp}&sign={sign}"

    @staticmethod
    def _build_text_content(payload: dict[str, Any]) -> str:
        """从 payload 构造纯文本消息内容。"""
        lines: list[str] = []
        title = payload.get("title", "")
        if title:
            lines.append(str(title))
        lines.append(f"时间: {payload.get('timestamp', '')}")
        anime = payload.get("anime") or payload.get("title", "")
        if anime:
            ep = payload.get("episode", "")
            lines.append(f"番剧: {anime} {ep}".rstrip())
        user = payload.get("user") or payload.get("user_name", "")
        if user:
            lines.append(f"用户: {user}")
        source = payload.get("source", "")
        if source:
            lines.append(f"来源: {source}")
        err = payload.get("error") or payload.get("error_message", "")
        if err:
            lines.append(f"错误: {err}")
        return "\n".join(lines)

    @staticmethod
    def _build_markdown_content(payload: dict[str, Any]) -> tuple[str, str]:
        """从 payload 构造 Markdown 消息，返回 (title, text)。"""
        title = str(payload.get("title", "通知"))
        parts: list[str] = []
        parts.append(f"- 时间: {payload.get('timestamp', '')}")
        anime = payload.get("anime") or payload.get("title", "")
        if anime:
            ep = payload.get("episode", "")
            parts.append(f"- 番剧: {anime} {ep}".rstrip())
        user = payload.get("user") or payload.get("user_name", "")
        if user:
            parts.append(f"- 用户: {user}")
        source = payload.get("source", "")
        if source:
            parts.append(f"- 来源: {source}")
        err = payload.get("error") or payload.get("error_message", "")
        if err:
            parts.append(f"- 错误: {err}")
        return title, "\n".join(parts)

    @staticmethod
    def _render_template_value(value: Any, data: dict[str, Any]) -> Any:
        """递归渲染模板值中的占位符"""
        if isinstance(value, dict):
            return {
                k: DingTalkChannel._render_template_value(v, data)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [
                DingTalkChannel._render_template_value(item, data) for item in value
            ]
        if isinstance(value, str):
            from ...utils.notifier.template_manager import NotificationTemplateManager

            return NotificationTemplateManager.render_string(value, data)
        return value

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        url = self._build_url()
        if not url:
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message="未配置钉钉 access_token",
            )

        msg_type = str(self.config.get("msg_type", "text")).strip().lower()
        custom_tpl = self.config.get("template", "").strip()

        def _build_default_body() -> dict[str, Any]:
            """按 msg_type 构造钉钉消息体（与无 custom_tpl 时一致）"""
            if msg_type == "markdown":
                title, text = self._build_markdown_content(payload)
                return {
                    "msgtype": "markdown",
                    "markdown": {"title": title, "text": text},
                }
            content = self._build_text_content(payload)
            return {"msgtype": "text", "text": {"content": content}}

        if custom_tpl:
            try:
                body = json.loads(custom_tpl)
                body = self._render_template_value(body, payload)
            except json.JSONDecodeError:
                # custom_tpl 非法时回退到默认消息体（避免 markdown 分支字段错误）
                body = _build_default_body()
        else:
            body = _build_default_body()

        try:
            client = (
                SyncHttpClient(
                    label=f"DingTalk#{self.channel_id}", timeout=10.0, max_retries=0
                )
                .prefix("📌")
                .success_tpl("钉钉通知发送成功")
                .failure_tpl("钉钉通知发送失败")
            )
            response = client.post(url, json=body)

            if response.status_code < 300:
                try:
                    resp_data = response.json()
                except Exception:
                    resp_data = {}
                errcode = resp_data.get("errcode", 0)
                if errcode == 0:
                    return ChannelSendResult(
                        success=True,
                        channel_id=self.channel_id,
                        channel_name=self.channel_label,
                    )
                errmsg = resp_data.get("errmsg", "unknown")
                logger.warning(
                    f"钉钉#{self.channel_id} 返回错误: errcode={errcode} errmsg={errmsg}"
                )
                return ChannelSendResult(
                    success=False,
                    channel_id=self.channel_id,
                    channel_name=self.channel_label,
                    message=f"errcode={errcode} {errmsg}",
                )
            logger.warning(f"钉钉#{self.channel_id} HTTP {response.status_code}")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=f"HTTP {response.status_code}",
            )
        except Exception as e:
            logger.error(f"钉钉#{self.channel_id} 发送异常: {e}")
            return ChannelSendResult(
                success=False,
                channel_id=self.channel_id,
                channel_name=self.channel_label,
                message=str(e),
            )


# ─────────────────────────────────────────────────────────────────────────
# 站内信渠道（由 NotificationService 直接调用 db，这里仅做结构占位）
# ─────────────────────────────────────────────────────────────────────────


class InAppChannel(NotificationChannel):
    """站内信渠道

    与其他渠道不同，站内信的数据落库由上层 ``NotificationService`` 完成，
    本类主要用于在 :class:`ChannelRegistry` 中保持一致的接口形态，便于
    未来替换为真正的异步通道。
    """

    channel_type = "in_app"
    channel_label = "站内信"

    def __init__(self, channel_id: str, config: dict[str, Any]) -> None:
        super().__init__(channel_id, config)
        # 站内信的启用开关由配置 ``in_app_notification`` 决定；默认 True
        self.enabled = bool(config.get("in_app_notification", True))

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        # 站内信的实际写入由 NotificationService._write_in_app_notification 完成；
        # 此处不再重复实现，仅返回占位结果以便于统计。
        return ChannelSendResult(
            success=True, channel_id=self.channel_id, channel_name=self.channel_label
        )

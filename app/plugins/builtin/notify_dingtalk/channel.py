"""钉钉通知渠道。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
from typing import Any

from app.core.logging import logger
from app.utils.http_base import SyncHttpClient
from app.utils.notifier.channels import ChannelSendResult, NotificationChannel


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
            from app.utils.notifier.template_manager import NotificationTemplateManager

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

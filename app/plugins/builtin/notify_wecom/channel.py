"""企业微信通知渠道。"""

from __future__ import annotations

import json
from typing import Any

from app.core.logging import logger
from app.utils.http_base import SyncHttpClient
from app.utils.notifier.channels import ChannelSendResult, NotificationChannel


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

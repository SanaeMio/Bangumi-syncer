"""Webhook 通知渠道。"""

from __future__ import annotations

from typing import Any

from app.core.logging import logger
from app.utils.http_base import SyncHttpClient
from app.utils.notifier.channels import ChannelSendResult, NotificationChannel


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


# ─────────────────────────────────────────────────────────────────────────
# Webhook 渠道
# ─────────────────────────────────────────────────────────────────────────


class WebhookChannel(NotificationChannel):
    """Webhook 推送渠道

    配置字段：``url``, ``method``(GET/POST), ``headers``, ``types``,
    ``template``（预留自定义 JSON 模板，优先于模板目录查找）。
    """

    channel_type = "webhook"
    channel_label = "Webhook"

    def send(
        self,
        notification_type: str,
        payload: dict[str, Any],
        rendered: dict[str, Any] | None = None,
    ) -> ChannelSendResult:
        url = self.config.get("url", "")
        method = str(self.config.get("method", "POST")).upper()
        headers = _parse_headers(self.config.get("headers", ""))

        try:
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

"""兼容旧 import 路径。渠道实现已迁至各 ``notify_*`` 插件包。"""

from __future__ import annotations

from app.plugins.builtin.notify_dingtalk.channel import DingTalkChannel
from app.plugins.builtin.notify_email.channel import EmailChannel
from app.plugins.builtin.notify_in_app.channel import InAppChannel
from app.plugins.builtin.notify_webhook.channel import WebhookChannel, _parse_headers
from app.plugins.builtin.notify_wecom.channel import WeChatWorkChannel

__all__ = [
    "DingTalkChannel",
    "EmailChannel",
    "InAppChannel",
    "WebhookChannel",
    "WeChatWorkChannel",
    "_parse_headers",
]

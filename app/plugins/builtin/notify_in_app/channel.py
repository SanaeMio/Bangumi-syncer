"""站内信通知渠道。"""

from __future__ import annotations

from typing import Any

from app.utils.notifier.channels import ChannelSendResult, NotificationChannel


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

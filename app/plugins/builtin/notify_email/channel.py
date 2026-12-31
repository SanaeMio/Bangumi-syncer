"""邮件通知渠道。"""

from __future__ import annotations

import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from typing import Any

from app.core.logging import logger
from app.utils.notifier.channels import ChannelSendResult, NotificationChannel


class EmailChannel(NotificationChannel):
    """邮件推送渠道

    配置字段：``smtp_server``, ``smtp_port``, ``smtp_username``,
    ``smtp_password``, ``smtp_use_tls``, ``email_from``, ``email_to``,
    ``email_subject``, ``types``。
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
                server = smtplib.SMTP_SSL(
                    smtp_server, smtp_port, timeout=30, context=context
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

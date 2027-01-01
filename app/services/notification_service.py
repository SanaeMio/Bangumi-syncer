"""通知统一服务（NotificationService）

解耦后的通知入口：

``事件（notification_type + data）→ 模板渲染 → 渠道路由 → 发送``

核心职责：
1. 构造统一的数据 payload
2. 通过 :class:`NotificationTemplateManager` 为每个渠道渲染模板
3. 依据通知规则（``notify-rule`` 段）选定目标渠道；无规则时停发外部渠道
4. 执行冷却检查（委托给 :class:`CooldownPolicy`）
5. 分发到各渠道发送，收集结果
6. 按站内信映射写入数据库

注意：规则是发布闸门——未配置任何 ``notify-rule`` 时只写站内信，
渠道配置仅作为连接参数，不参与路由。

调用方只需：
``notification_service.notify(type, item, source, **kwargs)``
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass
from typing import Any

from app.plugins.builtin.notify_dingtalk.channel import DingTalkChannel
from app.plugins.builtin.notify_email.channel import EmailChannel
from app.plugins.builtin.notify_in_app.channel import InAppChannel
from app.plugins.builtin.notify_webhook.channel import WebhookChannel
from app.plugins.builtin.notify_wecom.channel import WeChatWorkChannel

from ..core.container import Injectable
from ..core.logging import logger
from ..core.notification_registry import (
    get_type_meta,
    resolve_in_app_type,
)
from ..utils.notifier.channels import ChannelRegistry, NotificationChannel
from ..utils.notifier.template_manager import (
    NotificationTemplateManager,
    template_manager,
)


def _notifier_plugin_enabled(plugin_id: str) -> bool:
    try:
        from app.plugins.manager import plugin_manager

        if plugin_manager.get_runtime(plugin_id) is None:
            return True
        return plugin_manager.is_enabled(plugin_id)
    except Exception:
        return True


def _channels_from_plugin(plugin_id: str) -> list[dict[str, Any]]:
    try:
        from app.plugins.store import plugin_store

        record = plugin_store.get_record(plugin_id)
        if not record:
            return []
        channels = record.config.get("channels") or []
        return [item for item in channels if isinstance(item, dict)]
    except Exception:
        return []


class _SafeFormatDict(dict):
    """format_map 用的安全字典：缺失键返回空字符串而非抛 KeyError

    用于站内信标题模板渲染，避免 data 中缺少某个占位符字段时
    中断整个通知流程。
    """

    def __missing__(self, key: str) -> str:  # type: ignore[override]
        return ""


# ─────────────────────────────────────────────────────────────────────────
# 冷却策略
# ─────────────────────────────────────────────────────────────────────────


@dataclass
class CooldownPolicy:
    """冷却策略：防止通知轰炸

    - 「条目级」类型（mark_failed / mark_success / ...）按 ``channel_id + type + title + season + episode`` 冷却；携带 ``bgm_username`` 时再按账号区分，使多账号场景下各账号的通知互不拦截
    - 「系统级」类型按 ``channel_id + type`` 冷却
    """

    cooldown_seconds: int = 60

    def __post_init__(self) -> None:
        self._last_sent: dict[str, float] = {}

    def _key(
        self, channel_id: str, notification_type: str, data: dict[str, Any]
    ) -> str:
        key = f"{channel_id}::{notification_type}"
        meta = get_type_meta(notification_type)
        if meta and meta.is_item_level:
            # 季/集号可能为 None（条目级通知理论上总有值，这里只做兜底格式化，
            # 避免 None 拼进 key 变成 "SNoneENone" 影响冷却分桶）。
            _s = data.get("season")
            _e = data.get("episode")
            item_key = (
                f"{data.get('title', '')}::S{0 if _s is None else _s}"
                f"E{0 if _e is None else _e}"
            )
            # bgm_username 区分多账号：同一条目被多个 Bangumi 账号标记时，
            # 各账号的通知使用各自的 key，避免非首选账号被首选账号的冷却拦截。
            account_key = data.get("bgm_username", "") or ""
            key = f"{key}::{item_key}::{account_key}"
        return key

    def allow(
        self,
        channel_id: str,
        notification_type: str,
        data: dict[str, Any],
        skip: bool = False,
    ) -> bool:
        if skip:
            return True
        now = time.time()
        key = self._key(channel_id, notification_type, data)
        last = self._last_sent.get(key, 0.0)
        if now - last < self.cooldown_seconds:
            logger.debug(
                f"通知冷却中，跳过 channel={channel_id} type={notification_type}"
            )
            return False
        self._last_sent[key] = now
        return True

    def reset(self) -> None:
        self._last_sent.clear()


# ─────────────────────────────────────────────────────────────────────────
# 服务主类
# ─────────────────────────────────────────────────────────────────────────


class NotificationService:
    """通知统一服务（单例）

    依赖注入：
        - ``channel_registry``：可替换的渠道注册表（默认使用全局单例）
        - ``template_mgr``：可替换的模板管理器（默认使用全局单例）
    """

    def __init__(
        self,
        channel_registry: ChannelRegistry | None = None,
        template_mgr: NotificationTemplateManager | None = None,
    ) -> None:
        self.channel_registry = channel_registry or ChannelRegistry()
        self.template_mgr = template_mgr or template_manager
        self.cooldown = CooldownPolicy()
        self._db_manager: Any = None  # 延迟初始化
        self._in_app_channel: InAppChannel | None = None

    # ── 延迟初始化依赖 ──────────────────────────────────────────────────

    def _get_db_manager(self) -> Any:
        if self._db_manager is None:
            from ..core.database import database_manager

            self._db_manager = database_manager
        return self._db_manager

    # ── 渠道装配 ────────────────────────────────────────────────────────

    def load_channels_from_config(self, config_manager: Any) -> int:
        """从 INI 配置中加载所有 webhook/email/wecom/dingtalk 渠道

        约定：
        - ``notify-webhook-N`` 段 → :class:`WebhookChannel`
        - ``notify-email-N`` 段 → :class:`EmailChannel`
        - ``notify-wecom-N`` 段 → :class:`WeChatWorkChannel`
        - ``notify-dingtalk-N`` 段 → :class:`DingTalkChannel`
        同时注册一个 :class:`InAppChannel`（由 ``in_app_notification`` 配置开关决定）。

        Returns:
            本次注册的渠道数
        """
        self.channel_registry.clear()
        count = 0

        webhook_on = _notifier_plugin_enabled("builtin-notify-webhook")
        email_on = _notifier_plugin_enabled("builtin-notify-email")
        wecom_on = _notifier_plugin_enabled("builtin-notify-wecom")
        dingtalk_on = _notifier_plugin_enabled("builtin-notify-dingtalk")
        in_app_on = _notifier_plugin_enabled("builtin-notify-in-app")

        try:
            parser = config_manager.get_config_parser()
        except Exception as e:
            logger.warning(f"加载通知配置失败: {e}")
            parser = None

        if parser is not None:
            for section in parser.sections():
                if section.startswith("notify-webhook-") and webhook_on:
                    cfg = config_manager.get_section(section)
                    if not cfg.get("url"):
                        continue
                    ch = WebhookChannel(channel_id=section, config=cfg)
                    self.channel_registry.register(ch)
                    count += 1
                elif section.startswith("notify-email-") and email_on:
                    cfg = config_manager.get_section(section)
                    if not cfg.get("smtp_server"):
                        continue
                    ch = EmailChannel(channel_id=section, config=cfg)
                    self.channel_registry.register(ch)
                    count += 1
                elif section.startswith("notify-wecom-") and wecom_on:
                    cfg = config_manager.get_section(section)
                    if not cfg.get("key"):
                        continue
                    ch = WeChatWorkChannel(channel_id=section, config=cfg)
                    self.channel_registry.register(ch)
                    count += 1
                elif section.startswith("notify-dingtalk-") and dingtalk_on:
                    cfg = config_manager.get_section(section)
                    if not cfg.get("access_token"):
                        continue
                    ch = DingTalkChannel(channel_id=section, config=cfg)
                    self.channel_registry.register(ch)
                    count += 1

        for plugin_id, enabled, factory, required in (
            ("builtin-notify-webhook", webhook_on, WebhookChannel, "url"),
            ("builtin-notify-email", email_on, EmailChannel, "smtp_server"),
            ("builtin-notify-wecom", wecom_on, WeChatWorkChannel, "key"),
            ("builtin-notify-dingtalk", dingtalk_on, DingTalkChannel, "access_token"),
        ):
            if not enabled:
                continue
            for cfg in _channels_from_plugin(plugin_id):
                channel_id = str(cfg.get("_channel_id") or "")
                if not channel_id or not cfg.get(required):
                    continue
                if self.channel_registry.get(channel_id):
                    continue
                self.channel_registry.register(
                    factory(channel_id=channel_id, config=cfg)
                )
                count += 1

        # 站内信：插件关闭则停写；否则读取 INI/插件配置开关。
        in_app_cfg: dict[str, Any] = {"in_app_notification": True}
        if parser is not None:
            try:
                loaded = config_manager.get_section("notify-in-app") or {}
                if loaded:
                    in_app_cfg = loaded
            except Exception:
                pass
        if not in_app_on:
            in_app_cfg = {**in_app_cfg, "in_app_notification": False}
        in_app = InAppChannel(channel_id="in_app", config=in_app_cfg)
        self._in_app_channel = in_app
        self.channel_registry.register(in_app)

        logger.info(
            f"已加载 {count} 个外部通知渠道"
            + (" + 1 个站内信渠道" if in_app_on else "")
        )
        return count

    # ── 对外主入口 ──────────────────────────────────────────────────────

    def notify(
        self,
        notification_type: str,
        item: Any = None,
        source: str | None = None,
        *,
        skip_cooldown: bool = False,
        write_in_app: bool = True,
        in_app_title: str | None = None,
        in_app_body: str | None = None,
        in_app_ref_id: int | None = None,
        in_app_type: str | None = None,
        **kwargs: Any,
    ) -> bool:
        """统一通知入口

        Args:
            notification_type: 通知类型标识
            item: CustomItem 对象或 None
            source: 来源（覆盖 item.source）
            skip_cooldown: 跳过冷却检查
            write_in_app: 是否写站内信
            in_app_title: 自定义站内信标题
            in_app_body: 自定义站内信正文
            in_app_ref_id: 站内信 ref_id
            in_app_type: 自定义站内信 type
            **kwargs: 额外数据字段
        """
        try:
            data = self._build_data(item, source, **kwargs)

            # 扩展：若注册表为空，尝试从 config_manager 延迟加载
            if not self.channel_registry.all():
                self._lazy_load_channels()

            # 1. 判断是否存在通知规则配置
            from ..core.config import config_manager as _cfg_mgr

            has_rules = self._has_rules(_cfg_mgr)

            if has_rules:
                # 规则模式：按 notify-rule 中配置的 channels 路由
                self._dispatch_by_rules(
                    notification_type, data, skip_cooldown, _cfg_mgr
                )
            else:
                # 无规则 = 停发外部渠道：渠道只是连接配置，规则才是发布闸门
                logger.debug(f"无通知规则，跳过 {notification_type} 外部渠道通知")

            # 2. 写站内信
            if write_in_app and _notifier_plugin_enabled("builtin-notify-in-app"):
                self._write_in_app_notification(
                    notification_type,
                    data,
                    in_app_title,
                    in_app_body,
                    in_app_ref_id,
                    in_app_type,
                )

            return True
        except Exception as e:
            logger.error(f"发送 {notification_type} 通知失败: {e}")
            return False

    def _lazy_load_channels(self) -> None:
        """当首次调用时注册表为空，尝试从 config_manager 加载"""
        try:
            from ..core.config import config_manager

            self.load_channels_from_config(config_manager)
        except Exception as e:
            logger.debug(f"延迟加载通知渠道失败（可忽略）: {e}")

    def _has_rules(self, config_manager: Any) -> bool:
        """检查是否存在 notify-rule 配置"""
        try:
            parser = config_manager.get_config_parser()
            for section in parser.sections():
                if section.startswith("notify-rule-"):
                    return True
        except Exception:
            pass
        return False

    def _get_enabled_rules(
        self, config_manager: Any, notification_type: str
    ) -> list[dict[str, Any]]:
        """获取所有启用且匹配指定通知类型的规则"""
        rules: list[dict[str, Any]] = []
        try:
            parser = config_manager.get_config_parser()
            for section in parser.sections():
                if not section.startswith("notify-rule-"):
                    continue
                cfg = config_manager.get_section(section)
                if not cfg.get("enabled", False):
                    continue
                types_str = str(cfg.get("types", "all")).strip()
                # 空字符串或 "all" 表示订阅全部事件（与渠道 supports 行为一致）
                if types_str and types_str != "all":
                    if notification_type not in {
                        t.strip() for t in types_str.split(",") if t.strip()
                    }:
                        continue
                rules.append(dict(cfg))
        except Exception as e:
            logger.debug(f"获取通知规则失败: {e}")
        return rules

    # ── 构建 payload ────────────────────────────────────────────────────

    def _build_data(
        self,
        item: Any,
        source: str | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """从 item + kwargs 构建通知数据"""
        data: dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "user_name": "unknown",
            "title": "unknown",
            "ori_title": "",
            # 季/集号默认 None（而非 0）：追番总结、API 错误等类型本就没有集数，
            # 这里是「无此信息」而非「第 0 季第 0 集」，供 {ep_label} 判空省略。
            "season": None,
            "episode": None,
            "source": "",
        }
        if item is not None:
            data["user_name"] = getattr(item, "user_name", "unknown")
            data["title"] = getattr(item, "title", "unknown")
            data["ori_title"] = getattr(item, "ori_title", "") or ""
            data["season"] = getattr(item, "season", 0)
            data["episode"] = getattr(item, "episode", 0)
            data["source"] = getattr(item, "source", "")
        if source is not None:
            data["source"] = source
        data.update(kwargs)
        # 补充字段别名，保持与 webhook/default.json 模板占位符一致
        data.setdefault("user", data.get("user_name", ""))
        data.setdefault("anime", data.get("title", ""))
        data.setdefault("error", data.get("error_message", ""))
        return data

    # ── 渠道分发 ──────────────────────────────────────────────────────

    def _dispatch_by_rules(
        self,
        notification_type: str,
        data: dict[str, Any],
        skip_cooldown: bool,
        config_manager: Any,
    ) -> None:
        """按 notify-rule 配置将事件分发到指定渠道"""
        rules = self._get_enabled_rules(config_manager, notification_type)
        if not rules:
            logger.debug(f"无匹配规则，跳过 {notification_type} 通知")
            return

        for rule in rules:
            channels_str = str(rule.get("channels", "")).strip()
            if not channels_str:
                continue

            channel_ids = {c.strip() for c in channels_str.split(",") if c.strip()}
            for channel_id in channel_ids:
                channel = self.channel_registry.get(channel_id)
                if channel is None:
                    logger.warning(f"规则引用的渠道未找到: {channel_id}")
                    continue
                if not channel.enabled:
                    continue
                if channel.channel_type == "in_app":
                    continue

                if not self.cooldown.allow(
                    channel.channel_id, notification_type, data, skip_cooldown
                ):
                    continue

                try:
                    rendered = self._render_for_channel(
                        channel,
                        notification_type,
                        data,
                        rule_template=rule.get("template", ""),
                    )
                    result = channel.send(
                        notification_type, rendered["payload"], rendered
                    )
                    if not result.success:
                        logger.warning(
                            f"渠道 {channel.channel_id} 发送失败: {result.message}"
                        )
                except Exception as e:
                    logger.error(f"渠道 {channel.channel_id} 发送异常: {e}")

    def _render_for_channel(
        self,
        channel: NotificationChannel,
        notification_type: str,
        data: dict[str, Any],
        rule_template: str = "",
    ) -> dict[str, Any]:
        """针对不同渠道类型渲染模板，返回统一的 ``{"payload": ..., ...}`` 结构

        ``rule_template`` 为通知规则级模板，优先于渠道自身配置的 template。
        """
        # 扩展 data，注入 meta 中的显示名称等
        meta = get_type_meta(notification_type)
        type_data = dict(data)
        type_data.setdefault("notification_type", notification_type)
        # 集数标签（如 "S01E02" / "剧场版"）：标题模板、webhook 与邮件正文共用，
        # 需在渲染 payload_title 之前就位。无集数信息的类型（追番总结、API 错误、
        # 磁盘告警等）为空串，配合模板的「无值省略」，避免出现无意义的 S00E00。
        if not type_data.get("ep_label"):
            type_data["ep_label"] = self.template_mgr.derive_ep_label(type_data)
        if meta:
            type_data.setdefault("type_display_name", meta.display_name)
            type_data.setdefault("type_icon", meta.icon)
            # 类型标题模板（如 "追番总结 - {job_name}"）；供模板里的 {title}
            # 以及邮件主题使用，缺失字段降级为空串。
            rendered_title = self.template_mgr.render_string(
                meta.default_title(), _SafeFormatDict(type_data)
            )
            # 占位符为空（如无集数时的 {ep_label}）会在标题里留下多余空格，
            # 归一化空白，避免出现 "同步失败 - 番剧名 " 这种尾随空格。
            rendered_title = " ".join(rendered_title.split())
            type_data.setdefault("payload_title", rendered_title)
        else:
            type_data.setdefault("payload_title", type_data.get("title", ""))

        channel_type = channel.channel_type
        if channel_type == "webhook":
            # 规则级模板优先于渠道级
            inline_tpl = (rule_template or channel.config.get("template", "")).strip()
            if inline_tpl:
                import json

                try:
                    obj = json.loads(inline_tpl)
                except (ValueError, TypeError) as e:
                    # 只降级「JSON 解析失败」这一种情况：模板语法错误时用内置
                    # 模板兜底，避免整条通知发不出去。
                    logger.warning(
                        f"渠道 {channel.channel_id} 的消息模板不是合法 JSON（{e}），"
                        "已回退内置模板"
                    )
                    payload = self.template_mgr.render_webhook_payload(
                        type_data, fallback=type_data
                    )
                else:
                    payload = self.template_mgr.render_value(obj, type_data)
                    # 用户模板是「完全替换」：只有他显式写了 extra 哨兵才注入
                    # 类型特有字段，否则原样发送（严格 schema 的接收端不该被
                    # 塞入没写过的键）。
                    payload = self.template_mgr.merge_type_fields(
                        payload, type_data, inject_default=False
                    )
            else:
                payload = self.template_mgr.render_webhook_payload(
                    type_data, fallback=type_data
                )
            return {"payload": payload}

        if channel_type == "email":
            # 规则级模板优先于渠道级
            email_tpl_name = (
                rule_template or channel.config.get("template", "")
            ).strip()
            if email_tpl_name:
                # template 字段存储模板名（如 "default"），通过模板名查找并渲染
                rendered = self.template_mgr.render_email(
                    type_data, template_name=email_tpl_name
                )
            else:
                rendered = self.template_mgr.render_email(type_data)
            # 如果配置了自定义 subject 则覆盖
            subject = rendered["subject"]
            custom_subject = channel.config.get("email_subject", "").strip()
            if custom_subject:
                subject = self.template_mgr.render_string(custom_subject, type_data)
            # payload 直接承载原始 data（含 meta 注入），body/html 来自模板渲染
            return {
                "subject": subject,
                "body": rendered["body"],
                "html": rendered["html"],
                "payload": type_data,
            }

        # 默认回退：直接把 data 当 payload
        return {"payload": type_data}

    # ── 站内信写入 ──────────────────────────────────────────────────────

    def _write_in_app_notification(
        self,
        notification_type: str,
        data: dict[str, Any],
        custom_title: str | None,
        custom_body: str | None,
        ref_id: int | None,
        custom_in_app_type: str | None = None,
    ) -> None:
        """写站内信"""
        # 检查站内信总开关（[notify-in-app] in_app_notification）
        if self._in_app_channel is not None and not self._in_app_channel.enabled:
            return

        in_app_type = custom_in_app_type or resolve_in_app_type(notification_type)
        if in_app_type is None:
            return

        # 站内信模板渲染
        in_app_data = dict(data)
        in_app_data["notification_type"] = notification_type

        rendered = self.template_mgr.render_in_app(notification_type, in_app_data)

        # 若没有模板，使用旧的默认规则
        meta = get_type_meta(notification_type)
        if custom_title:
            title = custom_title
        elif rendered.get("title"):
            title = rendered["title"] or ""
        elif meta and meta.in_app_title_template:
            # 渲染站内信标题模板：支持 data 中任意字段作占位符
            # 缺失字段降级为空字符串，避免 KeyError 中断通知流程
            media_type = data.get("media_type", "episode")
            ep_label = (
                f"S{data.get('season', 0)}E{data.get('episode', 0)}"
                if media_type == "episode"
                else "剧场版"
            )
            fmt_data = _SafeFormatDict(data)
            # 标题强制 HTML 转义，防止 XSS / 模板注入
            # 注意：data 中已含 title，必须用赋值覆盖而非 setdefault
            fmt_data["title"] = html.escape(str(data.get("title", "unknown")))
            fmt_data.setdefault("ep_label", ep_label)
            try:
                title = meta.in_app_title_template.format_map(fmt_data)
            except Exception:
                title = html.escape(str(data.get("title", "unknown")))
        else:
            title = html.escape(str(data.get("title", "unknown")))

        body = (
            custom_body
            or rendered.get("body")
            or data.get("error_message", "")
            or data.get("message", "")
        )

        # Agent 标识：LLM 建议场景，站内信正文前缀 [AI 建议] 并透传原因
        # llm_reason 强制 HTML 转义，防止 XSS / 模板注入（与标题一致）
        if data.get("is_llm_suggestion"):
            ai_prefix = "[AI 建议] "
            llm_reason = html.escape(str(data.get("llm_reason", "") or ""))
            body = f"{ai_prefix}{llm_reason}"

        try:
            self._get_db_manager().insert_notification(in_app_type, title, body, ref_id)
        except Exception as e:
            logger.debug(f"写站内信失败: {e}")


# 模块级单例（惰性：首次访问时才创建，可经 set_notification_service 注入替换）
_injectable = Injectable(NotificationService)


def get_notification_service() -> NotificationService:
    """获取通知服务单例（惰性创建）。"""
    return _injectable.get()


def set_notification_service(instance: NotificationService) -> None:
    """替换通知服务实例（测试/DI 注入）。"""
    _injectable.set(instance)


def reset_notification_service() -> None:
    """复位通知服务单例，下次访问时按工厂重建。"""
    _injectable.reset()


def __getattr__(name: str) -> Any:
    """向后兼容：``from ...notification_service import notification_service`` 仍可访问。"""
    if name == "notification_service":
        return _injectable.get()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def notify(
    notification_type: str,
    item: Any = None,
    source: str | None = None,
    **kwargs: Any,
) -> bool:
    """便捷函数：通过 NotificationService 发送通知"""
    return get_notification_service().notify(notification_type, item, source, **kwargs)

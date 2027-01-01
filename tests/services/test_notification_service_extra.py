"""NotificationService 路由、渲染、冷却与站内信分支补充测试。"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from app.plugins.builtin.notify_in_app.channel import InAppChannel
from app.plugins.builtin.notify_webhook.channel import WebhookChannel
from app.services.notification_service import (
    CooldownPolicy,
    NotificationService,
    get_notification_service,
    notify,
    reset_notification_service,
    set_notification_service,
)
from app.utils.notifier.channels import (
    ChannelRegistry,
    ChannelSendResult,
    NotificationChannel,
)
from app.utils.notifier.template_manager import NotificationTemplateManager


class _Channel(NotificationChannel):
    channel_type = "webhook"
    channel_label = "Test"

    def __init__(self, channel_id="ch", *, enabled=True, result=None, raises=False):
        super().__init__(channel_id, {"enabled": enabled, "url": "https://x"})
        self.result = result or ChannelSendResult(True, channel_id, "Test")
        self.raises = raises
        self.calls = []

    def send(self, notification_type, payload, rendered=None):
        self.calls.append((notification_type, payload, rendered))
        if self.raises:
            raise RuntimeError("send boom")
        return self.result


class _CustomChannel(NotificationChannel):
    channel_type = "custom"
    channel_label = "Custom"

    def __init__(self):
        super().__init__("custom", {"enabled": True})

    def send(self, notification_type, payload, rendered=None):
        return ChannelSendResult(True)


class TestCooldownPolicy:
    def test_item_key_none_season_and_account(self):
        policy = CooldownPolicy(cooldown_seconds=10)
        key = policy._key(
            "ch",
            "mark_failed",
            {"title": "番", "season": None, "episode": None, "bgm_username": "u1"},
        )
        assert key == "ch::mark_failed::番::S0E0::u1"
        sys_key = policy._key("ch", "airing_today", {"title": "番", "season": 1})
        assert sys_key == "ch::airing_today"

    def test_allow_skip_cooldown_and_reset(self):
        policy = CooldownPolicy(cooldown_seconds=60)
        data = {"title": "番", "season": 1, "episode": 2}
        assert policy.allow("ch", "mark_failed", data, skip=True) is True
        with patch("app.services.notification_service.time.time", return_value=100.0):
            assert policy.allow("ch", "mark_failed", data) is True
            assert policy.allow("ch", "mark_failed", data) is False
            # 不同账号分开冷却
            assert (
                policy.allow("ch", "mark_failed", {**data, "bgm_username": "u2"})
                is True
            )
        policy.reset()
        with patch("app.services.notification_service.time.time", return_value=100.0):
            assert policy.allow("ch", "mark_failed", data) is True


class TestChannelLoading:
    def test_load_channels_from_config_mixed_sections(self):
        svc = NotificationService(channel_registry=ChannelRegistry())
        parser = MagicMock()
        parser.sections.return_value = [
            "other",
            "notify-webhook-1",
            "notify-webhook-no-url",
            "notify-email-1",
            "notify-email-no-server",
            "notify-wecom-1",
            "notify-wecom-no-key",
            "notify-dingtalk-1",
            "notify-dingtalk-no-token",
        ]
        sections = {
            "notify-webhook-1": {"url": "https://hook"},
            "notify-webhook-no-url": {},
            "notify-email-1": {"smtp_server": "smtp"},
            "notify-email-no-server": {},
            "notify-wecom-1": {"key": "k"},
            "notify-wecom-no-key": {},
            "notify-dingtalk-1": {"access_token": "t"},
            "notify-dingtalk-no-token": {},
            "notify-in-app": {"in_app_notification": False},
        }
        cfg = MagicMock()
        cfg.get_config_parser.return_value = parser
        cfg.get_section.side_effect = lambda s: sections.get(s, {})

        with patch(
            "app.services.notification_service._notifier_plugin_enabled",
            return_value=True,
        ):
            count = svc.load_channels_from_config(cfg)
        assert count == 4
        assert {ch.channel_id for ch in svc.channel_registry.all()} == {
            "notify-webhook-1",
            "notify-email-1",
            "notify-wecom-1",
            "notify-dingtalk-1",
            "in_app",
        }
        assert svc._in_app_channel is not None and svc._in_app_channel.enabled is False

    def test_load_channels_parser_error_returns_zero(self):
        svc = NotificationService()
        cfg = MagicMock()
        cfg.get_config_parser.side_effect = RuntimeError("bad parser")
        assert svc.load_channels_from_config(cfg) == 0

    def test_load_channels_in_app_section_error_falls_back(self):
        svc = NotificationService()
        parser = MagicMock()
        parser.sections.return_value = ["notify-webhook-1"]
        cfg = MagicMock()
        cfg.get_config_parser.return_value = parser

        def get_section(name):
            if name == "notify-webhook-1":
                return {"url": "https://hook"}
            raise RuntimeError("no in-app section")

        cfg.get_section.side_effect = get_section
        with patch(
            "app.services.notification_service._notifier_plugin_enabled",
            return_value=True,
        ):
            assert svc.load_channels_from_config(cfg) == 1
        assert svc._in_app_channel is not None
        assert svc._in_app_channel.enabled is True

    def test_lazy_load_channels_and_error_swallowed(self):
        svc = NotificationService()
        with patch.object(svc, "load_channels_from_config") as load:
            svc._lazy_load_channels()
        load.assert_called_once()
        with (
            patch("app.core.config.config_manager", new=MagicMock()),
            patch.object(
                svc, "load_channels_from_config", side_effect=RuntimeError("boom")
            ),
        ):
            svc._lazy_load_channels()  # 不应抛出


class TestRulesAndData:
    def test_has_rules_true_false_and_exception(self):
        svc = NotificationService()
        cfg = MagicMock()
        cfg.get_config_parser.return_value.sections.return_value = [
            "a",
            "notify-rule-1",
        ]
        assert svc._has_rules(cfg) is True
        cfg.get_config_parser.return_value.sections.return_value = ["a"]
        assert svc._has_rules(cfg) is False
        cfg.get_config_parser.side_effect = RuntimeError("x")
        assert svc._has_rules(cfg) is False

    def test_get_enabled_rules_filters(self):
        svc = NotificationService()
        parser = MagicMock()
        parser.sections.return_value = [
            "other",
            "notify-rule-disabled",
            "notify-rule-mismatch",
            "notify-rule-all",
            "notify-rule-csv",
            "notify-rule-empty",
        ]
        sections = {
            "notify-rule-disabled": {"enabled": False, "types": "all"},
            "notify-rule-mismatch": {"enabled": True, "types": "other_type"},
            "notify-rule-all": {"enabled": True, "types": "all", "channels": "c1"},
            "notify-rule-csv": {
                "enabled": True,
                "types": "a, mark_failed ",
                "channels": "c2",
            },
            "notify-rule-empty": {"enabled": True, "types": "", "channels": "c3"},
        }
        cfg = MagicMock()
        cfg.get_config_parser.return_value = parser
        cfg.get_section.side_effect = lambda s: sections.get(s, {})
        rules = svc._get_enabled_rules(cfg, "mark_failed")
        assert [r["channels"] for r in rules] == ["c1", "c2", "c3"]

        cfg.get_config_parser.side_effect = RuntimeError("x")
        assert svc._get_enabled_rules(cfg, "mark_failed") == []

    def test_build_data_from_item_none_and_kwargs(self):
        svc = NotificationService()

        class _Item:
            user_name = "u"
            title = "番"
            ori_title = ""
            season = 1
            episode = 2
            source = "plex"

        data = svc._build_data(_Item(), None)
        assert data["user_name"] == "u"
        assert data["title"] == "番"
        assert data["source"] == "plex"
        assert data["user"] == "u"
        assert data["anime"] == "番"
        assert data["error"] == ""

        data2 = svc._build_data(None, "override", error_message="err")
        assert data2["user_name"] == "unknown"
        assert data2["source"] == "override"
        assert data2["error"] == "err"
        assert data2["title"] == "unknown"


class TestDispatchAndRender:
    def test_notify_no_channels_no_rules_still_writes_in_app(self):
        svc = NotificationService()
        cfg = MagicMock()
        cfg.get_config_parser.return_value.sections.return_value = []
        with (
            patch("app.core.config.config_manager", cfg),
            patch.object(svc, "_lazy_load_channels") as lazy,
            patch.object(svc, "_write_in_app_notification") as write,
        ):
            assert svc.notify("mark_failed", source="s") is True
        lazy.assert_called_once()
        write.assert_called_once()

    def test_notify_with_rules_and_exception_returns_false(self):
        svc = NotificationService()
        cfg = MagicMock()
        cfg.get_config_parser.return_value.sections.return_value = ["notify-rule-1"]
        with (
            patch("app.core.config.config_manager", cfg),
            patch.object(svc, "_lazy_load_channels"),
            patch.object(svc, "_dispatch_by_rules") as dispatch,
            patch.object(
                svc, "_write_in_app_notification", side_effect=RuntimeError("db boom")
            ),
        ):
            assert svc.notify("mark_failed") is False
        dispatch.assert_called_once()

    def test_dispatch_by_rules_various_branches(self):
        svc = NotificationService(channel_registry=ChannelRegistry())
        ok = _Channel("ok", result=ChannelSendResult(True))
        failed = _Channel("failed", result=ChannelSendResult(False, message="bad"))
        bad = _Channel("bad", raises=True)
        disabled = _Channel("disabled", enabled=False)
        in_app = InAppChannel("in_app", {"enabled": True})
        for ch in (ok, failed, bad, disabled, in_app):
            svc.channel_registry.register(ch)
        cfg = MagicMock()
        parser = MagicMock()
        parser.sections.return_value = ["notify-rule-1"]
        cfg.get_config_parser.return_value = parser
        cfg.get_section.return_value = {
            "enabled": True,
            "types": "all",
            "channels": "missing, disabled, in_app, ok, failed, bad",
        }
        with patch.object(
            svc, "_render_for_channel", return_value={"payload": {"x": 1}}
        ) as render:
            svc._dispatch_by_rules("mark_failed", {"title": "t"}, False, cfg)
        assert ok.calls and failed.calls and bad.calls
        assert disabled.calls == []
        assert in_app.channel_id not in [c for c, _, _ in ok.calls]
        render.assert_called()

        # 无匹配规则 / 空 channels 直接返回
        with patch.object(svc, "_get_enabled_rules", return_value=[]):
            svc._dispatch_by_rules("mark_failed", {}, False, cfg)
        with patch.object(svc, "_get_enabled_rules", return_value=[{"channels": ""}]):
            svc._dispatch_by_rules("mark_failed", {}, False, cfg)

    def test_dispatch_cooldown_denied_skips_send(self):
        svc = NotificationService(channel_registry=ChannelRegistry())
        ch = _Channel("ok")
        svc.channel_registry.register(ch)
        svc.cooldown.allow = MagicMock(return_value=False)
        cfg = MagicMock()
        with patch.object(
            svc,
            "_get_enabled_rules",
            return_value=[{"channels": "ok", "template": ""}],
        ):
            svc._dispatch_by_rules("mark_failed", {}, False, cfg)
        assert ch.calls == []

    def test_render_for_channel_webhook_variants(self):
        svc = NotificationService(template_mgr=NotificationTemplateManager())
        svc.template_mgr = MagicMock(spec=NotificationTemplateManager)
        svc.template_mgr.derive_ep_label.return_value = "S01E02"
        svc.template_mgr.render_string.side_effect = lambda tpl, data: "标题"
        svc.template_mgr.render_value.side_effect = lambda obj, data: {
            "s": str(data["subject_id"]),
            "tf": "__type_fields__",
        }
        svc.template_mgr.merge_type_fields.side_effect = (
            lambda payload, data, inject_default=True: {
                **{k: v for k, v in payload.items() if v != "__type_fields__"},
                **(
                    {"subject_id": data["subject_id"]}
                    if "__type_fields__" in payload.values()
                    else {}
                ),
            }
        )
        webhook = WebhookChannel("wh", {"url": "https://hook", "enabled": True})

        # inline valid JSON with sentinel -> 只注入显式声明字段
        tpl = json.dumps({"s": "{subject_id}", "tf": "__type_fields__"})
        rendered = svc._render_for_channel(
            webhook,
            "bangumi_id_found",
            {"title": "番", "subject_id": 9},
            rule_template=tpl,
        )
        assert rendered["payload"] == {"s": "9", "subject_id": 9}

        # inline invalid JSON -> 回退 render_webhook_payload
        svc.template_mgr.render_webhook_payload.return_value = {"fallback": True}
        rendered2 = svc._render_for_channel(
            webhook, "mark_failed", {"title": "番"}, rule_template="{bad"
        )
        assert rendered2["payload"] == {"fallback": True}

        # 无内联/渠道模板 -> 默认 webhook 渲染
        svc.template_mgr.render_webhook_payload.return_value = {"default": True}
        rendered3 = svc._render_for_channel(webhook, "mark_failed", {"title": "番"})
        assert rendered3["payload"] == {"default": True}
        assert (
            svc.template_mgr.render_webhook_payload.call_args.args[0]["ep_label"]
            == "S01E02"
        )

    def test_render_for_channel_email_variants_and_unknown(self):
        svc = NotificationService()
        svc.template_mgr = MagicMock(spec=NotificationTemplateManager)
        svc.template_mgr.derive_ep_label.return_value = ""
        svc.template_mgr.render_string.side_effect = lambda tpl, data: "T"
        svc.template_mgr.render_email.return_value = {
            "subject": "模板主题",
            "body": "正文",
            "html": "<p>正文</p>",
        }
        email = MagicMock()
        email.channel_type = "email"
        email.channel_id = "mail"
        email.config = {"email_subject": "自定义 {title}", "template": "custom_tpl"}
        rendered = svc._render_for_channel(
            email, "mark_failed", {"title": "番", "notification_type": "mark_failed"}
        )
        assert rendered["subject"] == "T"
        assert rendered["body"] == "正文"
        assert rendered["html"] == "<p>正文</p>"
        assert "payload" in rendered
        assert (
            svc.template_mgr.render_email.call_args.kwargs["template_name"]
            == "custom_tpl"
        )

        # 无自定义 subject 且无模板名，使用 render_email 返回主题
        email.config = {}
        rendered2 = svc._render_for_channel(
            email, "mark_failed", {"title": "番", "notification_type": "mark_failed"}
        )
        assert rendered2["subject"] == "模板主题"
        assert "template_name" not in svc.template_mgr.render_email.call_args.kwargs

        custom = _CustomChannel()
        rendered3 = svc._render_for_channel(
            custom, "unknown-type-xyz", {"title": "原文"}
        )
        assert rendered3["payload"]["title"] == "原文"
        assert rendered3["payload"]["payload_title"] == "原文"


class TestInAppWriting:
    def test_disabled_in_app_and_unmapped_type_returns(self):
        svc = NotificationService()
        svc._in_app_channel = InAppChannel("in_app", {"in_app_notification": False})
        svc._db_manager = MagicMock()
        svc._write_in_app_notification("mark_failed", {"title": "x"}, None, None, None)
        svc._db_manager.insert_notification.assert_not_called()

        svc._in_app_channel = InAppChannel("in_app", {"in_app_notification": True})
        with patch(
            "app.services.notification_service.resolve_in_app_type", return_value=None
        ):
            svc._write_in_app_notification(
                "mark_failed", {"title": "x"}, None, None, None
            )
        svc._db_manager.insert_notification.assert_not_called()

    def test_custom_title_body_and_llm_prefix_and_errors_swallowed(self):
        svc = NotificationService()
        svc._db_manager = MagicMock()
        svc.template_mgr = MagicMock(spec=NotificationTemplateManager)
        svc.template_mgr.render_in_app.return_value = {"title": "RT", "body": "RB"}
        svc._write_in_app_notification(
            "mark_failed",
            {
                "title": "番",
                "is_llm_suggestion": True,
                "llm_reason": "<script>",
            },
            "自定义标题",
            None,
            123,
            "sync_failed",
        )
        call = svc._db_manager.insert_notification.call_args
        assert call.args[0] == "sync_failed"
        assert call.args[1] == "自定义标题"
        assert call.args[2] == "[AI 建议] &lt;script&gt;"
        assert call.args[3] == 123

        svc._db_manager.insert_notification.side_effect = RuntimeError("db fail")
        svc._write_in_app_notification(
            "mark_failed", {"title": "番"}, None, "自定义正文", None, None
        )
        assert svc._db_manager.insert_notification.call_args.args[2] == "自定义正文"

    def test_rendered_title_and_meta_template_paths(self):
        svc = NotificationService()
        svc._db_manager = MagicMock()
        svc.template_mgr = MagicMock(spec=NotificationTemplateManager)
        svc.template_mgr.render_in_app.return_value = {
            "title": "渲染标题",
            "body": "渲染正文",
        }
        svc._write_in_app_notification(
            "mark_failed", {"title": "番"}, None, None, None, "sync_failed"
        )
        assert svc._db_manager.insert_notification.call_args.args[1] == "渲染标题"
        assert svc._db_manager.insert_notification.call_args.args[2] == "渲染正文"

        # 无渲染标题时回退 meta.in_app_title_template（含 HTML 转义）
        svc.template_mgr.render_in_app.return_value = {"title": None, "body": None}
        svc._write_in_app_notification(
            "airing_today",
            {"title": "<番>", "total": 3, "airdate": "2026-01-01"},
            None,
            None,
            None,
            None,
        )
        args = svc._db_manager.insert_notification.call_args.args
        assert args[1] == "今日放送 3 集（2026-01-01）"
        assert args[2] == ""

        # 无渲染/无 meta 模板 -> 使用转义标题；body 取 error_message/message
        svc._write_in_app_notification(
            "ip_locked",
            {"title": "<x>", "message": "m"},
            None,
            None,
            None,
            "custom_type",
        )
        args2 = svc._db_manager.insert_notification.call_args.args
        assert args2[1] == "&lt;x&gt;"
        assert args2[2] == "m"


class TestServiceAccessors:
    def test_lazy_db_manager_and_singleton_helpers(self):
        svc = NotificationService()
        assert svc._get_db_manager() is not None
        original = get_notification_service()
        try:
            custom = NotificationService()
            set_notification_service(custom)
            assert get_notification_service() is custom
            with patch(
                "app.services.notification_service.get_notification_service"
            ) as get_svc:
                get_svc.return_value.notify.return_value = True
                assert notify("mark_failed", source="x") is True
                get_svc.return_value.notify.assert_called_once_with(
                    "mark_failed", None, "x"
                )
        finally:
            set_notification_service(original)
        reset_notification_service()
        with patch("app.services.notification_service.notify") as n:
            n.return_value = True
            assert n("x") is True

    def test_module_getattr_compat(self):
        import app.services.notification_service as ns

        assert ns.__getattr__("notification_service") is not None
        with pytest.raises(AttributeError):
            ns.__getattr__("not_a_real_name")

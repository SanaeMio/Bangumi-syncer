"""通知 API 补充：模板端点、企业微信/钉钉 CRUD、ChannelHandler 与测试工厂。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps, notification as api
from app.api.notification import (
    ChannelHandler,
    WeComConfigCreate,
    WeComConfigUpdate,
    _build_test_payload,
    _make_channel_test_fn,
)
from app.utils.notifier.channels import ChannelSendResult
from app.utils.notifier.template_manager import NotificationTemplateManager


@pytest.fixture
def app_auth():
    app = FastAPI()
    app.include_router(api.router)

    async def mock_user():
        return {"username": "u", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class TestTemplateEndpoints:
    @pytest.mark.asyncio
    async def test_list_templates_channels(self, app_auth):
        with patch.object(
            NotificationTemplateManager,
            "list_templates",
            return_value=[{"name": "default", "source": "default"}],
        ) as list_templates:
            async with _client(app_auth) as ac:
                r_email = await ac.get("/api/notification/templates/email/list")
                r_webhook = await ac.get("/api/notification/templates/webhook/list")
                r_wecom = await ac.get("/api/notification/templates/wecom/list")
                r_ding = await ac.get("/api/notification/templates/dingtalk/list")
                r_other = await ac.get("/api/notification/templates/unknown/list")
        assert r_email.json()["data"] == [{"name": "default", "source": "default"}]
        assert r_webhook.json()["data"] == r_email.json()["data"]
        assert r_wecom.json()["data"] == r_email.json()["data"]
        assert r_ding.json()["data"] == r_email.json()["data"]
        assert r_other.json()["data"] == []
        assert list_templates.call_args_list[0].args == ("email", "html")
        assert list_templates.call_args_list[1].args == ("webhook", "json")

    @pytest.mark.asyncio
    async def test_get_default_template_channels(self, app_auth):
        with patch.object(
            NotificationTemplateManager,
            "get_template_content",
            return_value="CONTENT",
        ) as get_content:
            async with _client(app_auth) as ac:
                r_email = await ac.get(
                    "/api/notification/templates/email", params={"name": "x"}
                )
                r_hook = await ac.get("/api/notification/templates/webhook")
                r_other = await ac.get("/api/notification/templates/other")
        assert r_email.json()["data"].get("content") == "CONTENT"
        assert r_email.json()["data"]["channel"] == "email"
        assert r_email.json()["data"]["name"] == "x"
        assert r_hook.json()["data"]["content"] == "CONTENT"
        assert r_other.json()["data"]["content"] == ""
        get_content.assert_any_call("email", "x", "html")
        get_content.assert_any_call("webhook", "default", "json")


class TestWeComDingTalkRoutes:
    @pytest.mark.asyncio
    async def test_wecom_crud_routes(self, app_auth):
        handler = MagicMock()
        handler.list_all = AsyncMock(return_value={"status": "success", "data": []})
        handler.create = AsyncMock(
            return_value={"status": "success", "data": {"id": 1}}
        )
        handler.update = AsyncMock(
            return_value={"status": "success", "data": {"id": 1}}
        )
        handler.delete = AsyncMock(return_value={"status": "success"})
        handler.test = AsyncMock(return_value={"status": "success", "message": "ok"})
        with patch.dict(api._CHANNEL_HANDLERS, {"wecom": handler}):
            async with _client(app_auth) as ac:
                r_list = await ac.get("/api/notification/wecoms")
                r_create = await ac.post(
                    "/api/notification/wecoms", json={"key": "k1", "enabled": True}
                )
                r_update = await ac.put(
                    "/api/notification/wecoms/1", json={"msg_type": "markdown"}
                )
                r_delete = await ac.delete("/api/notification/wecoms/1")
                r_test = await ac.post("/api/notification/wecoms/1/test")
        assert r_list.status_code == r_create.status_code == 200
        assert r_update.json()["status"] == "success"
        assert r_delete.json()["status"] == "success"
        assert r_test.json()["message"] == "ok"
        handler.create.assert_awaited_once()
        assert handler.create.call_args.args[0].key == "k1"
        handler.update.assert_awaited_once()
        assert handler.update.call_args.args[0] == 1
        assert handler.update.call_args.args[1].msg_type == "markdown"
        handler.delete.assert_awaited_once_with(1)
        handler.test.assert_awaited_once_with(1)

    @pytest.mark.asyncio
    async def test_dingtalk_crud_routes(self, app_auth):
        handler = MagicMock()
        handler.list_all = AsyncMock(return_value={"status": "success", "data": []})
        handler.create = AsyncMock(
            return_value={"status": "success", "data": {"id": 2}}
        )
        handler.update = AsyncMock(
            return_value={"status": "success", "data": {"id": 2}}
        )
        handler.delete = AsyncMock(return_value={"status": "success"})
        handler.test = AsyncMock(return_value={"status": "success", "message": "ok"})
        with patch.dict(api._CHANNEL_HANDLERS, {"dingtalk": handler}):
            async with _client(app_auth) as ac:
                r_list = await ac.get("/api/notification/dingtalks")
                r_create = await ac.post(
                    "/api/notification/dingtalks",
                    json={"access_token": "tok", "secret": "sec"},
                )
                r_update = await ac.put(
                    "/api/notification/dingtalks/2", json={"enabled": False}
                )
                r_delete = await ac.delete("/api/notification/dingtalks/2")
                r_test = await ac.post("/api/notification/dingtalks/2/test")
        assert r_list.status_code == r_create.status_code == 200
        assert r_update.json()["status"] == "success"
        assert r_delete.json()["status"] == "success"
        assert r_test.json()["message"] == "ok"
        assert handler.create.call_args.args[0].access_token == "tok"
        assert handler.update.call_args.args[0] == 2
        handler.delete.assert_awaited_once_with(2)
        handler.test.assert_awaited_once_with(2)


class TestChannelHandlerBranches:
    @pytest.mark.asyncio
    async def test_create_computes_max_id_and_skips_bad_ids(self):
        handler = api._CHANNEL_HANDLERS["wecom"]
        parser = MagicMock()
        parser.sections.return_value = [
            "notify-wecom-1",
            "notify-wecom-bad",
            "notify-other",
        ]
        parser.has_section.return_value = False
        cfg_mgr = MagicMock()
        cfg_mgr.get_config_parser.return_value = parser
        cfg_mgr.get_section.side_effect = lambda s: (
            {"id": "1"} if s == "notify-wecom-1" else {"id": "bad"}
        )
        data = WeComConfigCreate(enabled=True, key="secret-key", msg_type="text")
        with (
            patch.object(api, "config_manager", cfg_mgr),
            patch.object(api, "encrypt_if_sensitive", return_value="ENC"),
            patch.object(api, "_reload_notification_channels"),
        ):
            result = await handler.create(data)
        assert result["status"] == "success"
        assert result["data"]["id"] == 2
        assert result["data"]["key"] == "******"
        parser.add_section.assert_called_once_with("notify-wecom-2")
        # 敏感字段加密后写入
        parser.set.assert_any_call("notify-wecom-2", "key", "ENC")
        cfg_mgr._save_config.assert_called_once_with(parser)

    @pytest.mark.asyncio
    async def test_create_exception_returns_error(self):
        handler = api._CHANNEL_HANDLERS["wecom"]
        cfg_mgr = MagicMock()
        cfg_mgr.get_config_parser.side_effect = RuntimeError("boom")
        with patch.object(api, "config_manager", cfg_mgr):
            result = await handler.create(WeComConfigCreate(key="k"))
        assert result["status"] == "error"
        assert "创建企业微信配置失败" in result["message"]

    @pytest.mark.asyncio
    async def test_rule_handler_test_unsupported_and_test_fn_exception(self):
        rule_handler = api._CHANNEL_HANDLERS["rule"]
        out = await rule_handler.test(1)
        assert out["status"] == "error"
        assert "不支持测试" in out["message"]

        async def boom(_id):
            raise RuntimeError("test boom")

        handler = ChannelHandler(
            section_prefix="notify-x-",
            display_name="X",
            fields=[],
            create_model=MagicMock(),
            update_model=MagicMock(),
            test_fn=boom,
        )
        out2 = await handler.test(1)
        assert out2["status"] == "error"
        assert "测试X失败: test boom" in out2["message"]

    @pytest.mark.asyncio
    async def test_update_missing_section_and_sensitive_mask(self):
        handler = api._CHANNEL_HANDLERS["wecom"]
        parser = MagicMock()
        cfg_mgr = MagicMock()
        cfg_mgr.get_config_parser.return_value = parser
        parser.has_section.return_value = False
        with patch.object(api, "config_manager", cfg_mgr):
            out = await handler.update(9, WeComConfigUpdate(enabled=True))
        assert out["status"] == "error"
        assert "配置不存在" in out["message"]

        parser.has_section.return_value = True
        cfg_mgr.get_section.return_value = {
            "id": "9",
            "enabled": True,
            "key": "ENC",
            "msg_type": "markdown",
            "template": "",
            "types": "all",
        }
        with (
            patch.object(api, "config_manager", cfg_mgr),
            patch.object(api, "_reload_notification_channels"),
        ):
            out2 = await handler.update(
                9, WeComConfigUpdate(key="******", enabled=True)
            )
        assert out2["status"] == "success"
        assert out2["data"]["key"] == "******"
        assert parser.set.call_count >= 1

    @pytest.mark.asyncio
    async def test_build_test_payload_and_test_factory(self):
        payload = _build_test_payload("mark_success")
        assert payload["notification_type"] == "mark_success"
        assert payload["title"] == "测试番剧"
        assert payload["episode"] == 1

        test_fn = _make_channel_test_fn("WebhookChannel", "notify-webhook-", "webhook")
        parser = MagicMock()
        parser.has_section.return_value = False
        cfg_mgr = MagicMock()
        cfg_mgr.get_config_parser.return_value = parser
        with patch.object(api, "config_manager", cfg_mgr):
            missing = await test_fn(1)
        assert missing["status"] == "error"
        assert "配置不存在" in missing["message"]

        parser.has_section.return_value = True
        cfg_mgr.get_section.return_value = {"url": "https://hook", "enabled": True}
        service = MagicMock()
        service._render_for_channel.return_value = {"payload": {"x": 1}}
        fake_channel = MagicMock()
        fake_channel.send.return_value = ChannelSendResult(True, message="")
        with (
            patch.object(api, "config_manager", cfg_mgr),
            patch(
                "app.services.notification_service.get_notification_service",
                return_value=service,
            ),
            patch(
                "app.plugins.builtin.notify_webhook.channel.WebhookChannel",
                return_value=fake_channel,
            ),
        ):
            ok = await test_fn(1)
        assert ok == {"status": "success", "message": "测试成功"}
        assert fake_channel.send.call_args.args[0] == "mark_success"

        fake_channel.send.return_value = ChannelSendResult(False, message="send bad")
        with (
            patch.object(api, "config_manager", cfg_mgr),
            patch(
                "app.services.notification_service.get_notification_service",
                return_value=service,
            ),
            patch(
                "app.plugins.builtin.notify_webhook.channel.WebhookChannel",
                return_value=fake_channel,
            ),
        ):
            bad = await test_fn(1)
        assert bad == {"status": "error", "message": "send bad"}


class TestNotificationChannelsEndpoint:
    @pytest.mark.asyncio
    async def test_channels_list_and_error(self, app_auth):
        parser = MagicMock()
        parser.sections.return_value = ["notify-webhook-1", "notify-email-2", "other"]
        cfg_mgr = MagicMock()
        cfg_mgr.get_config_parser.return_value = parser
        cfg_mgr.get_section.side_effect = lambda s: {
            "id": s.rsplit("-", 1)[-1],
            "enabled": True,
        }
        with patch.object(api, "config_manager", cfg_mgr):
            async with _client(app_auth) as ac:
                r = await ac.get("/api/notification/channels")
        assert r.status_code == 200
        data = r.json()["data"]
        assert {c["type"] for c in data} == {"webhook", "email"}
        assert all(c["enabled"] is True for c in data)

        cfg_mgr.get_config_parser.side_effect = RuntimeError("parser boom")
        with patch.object(api, "config_manager", cfg_mgr):
            async with _client(app_auth) as ac:
                r2 = await ac.get("/api/notification/channels")
        assert r2.json()["status"] == "error"
        assert "parser boom" in r2.json()["message"]

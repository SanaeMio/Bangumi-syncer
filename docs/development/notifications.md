---
title: 🔔 通知系统
order: 7
---

# 🔔 通知系统

通知系统采用「事件 → 规则 → 渠道 → 模板」解耦架构：渠道只负责投递已渲染 payload，不感知规则、路由与冷却。

## NotificationService 与注册表

`app/services/notification_service.py` 编排通知流程：

```text
notification_service.notify(event_type, item, source, **kwargs)
  ├─ 构造 payload → 查 NotificationRegistry 取类型元数据
  ├─ 查通知规则 → 按命中规则的 channel_ids 选渠道（无匹配规则则不发外部渠道）
  ├─ NotificationTemplateManager 渲染（默认 / 自定义文件 / 内联 JSON）
  └─ 冷却分桶（item 级别 60 秒去重）→ 逐渠道 send()
```

`app/core/notification_registry.py` 集中维护 `NotificationTypeMeta`：

| 字段 | 作用 |
| --- | --- |
| `payload_fields` | 附加到 webhook payload 的专属字段 `(占位符, data 键名)`，由 `default_payload_fields()` 展开并丢弃空值 |
| `title_template` | 标题模板（留空回退 `display_name`），最终渲染为 `"{icon} {title_template}"` |
| `is_item_level` | 是否按 `(title, season, episode)` 维度冷却 |
| `in_app_type` / `in_app_title_template` | 站内信类型与标题模板 |
| `visible_in_ui` / `category` | 配置页展示与归类 |

默认模板 `templates/notifications/webhook/default.json` 中的 `"extra": "__type_fields__"` 为哨兵值：渲染时移除 `extra` 键，并由 `merge_type_fields` 把专属字段平铺到 JSON 顶层。

::: info 文档示例守卫
修改通知标题模板或 `docs/` 中通知标题示例时，注意 `tests/utils/test_notification_titles.py::TestDocsExampleMatchesRealOutput` 会核对文档示例与真实渲染输出是否一致。
:::

## 内置渠道

`app/utils/notifier/channels.py` 定义抽象基类 `NotificationChannel`。内置 5 种实现放在对应插件包，`channels_impl.py` 再导出以兼容旧 import：

| `channel_type` | 类名 | 说明 |
| --- | --- | --- |
| `webhook` | `WebhookChannel` | 通用 HTTP POST/GET |
| `email` | `EmailChannel` | SMTP + HTML 模板 |
| `wecom` | `WeChatWorkChannel` | 企业微信群机器人 |
| `dingtalk` | `DingTalkChannel` | 钉钉群机器人（支持加签） |
| `in_app` | `InAppChannel` | 站内信（写 `in_app_notifications` 表） |

## 如何新增通知渠道

以接入 `TelegramChannel` 为例，共 4 步：

### 1. 实现渠道类

社区渠道做成独立插件，在插件包内继承 `NotificationChannel`，实现 `send()` 并返回 `ChannelSendResult`。内置渠道对应 `app/plugins/builtin/notify_<name>/channel.py`。注：`SyncHttpClient` 的日志文案须遵守 [日志分级约定](./logging)（勿在日志前缀使用表情符号）：

```python
class TelegramChannel(NotificationChannel):
    channel_type = "telegram"
    channel_label = "Telegram"

    def send(self, notification_type, payload, rendered=None):
        bot_token = self.config.get("bot_token", "")
        chat_id = self.config.get("chat_id", "")
        text = (rendered or {}).get("text") or payload.get("message", "")
        try:
            client = (
                SyncHttpClient(label=f"Telegram#{self.channel_id}", timeout=10.0)
                .failure_tpl("Telegram 推送失败")
            )
            with client:
                resp = client.post(
                    f"https://api.telegram.org/bot{bot_token}/sendMessage",
                    json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
                )
            if resp.status_code < 300:
                return ChannelSendResult(True, self.channel_id, self.channel_label)
            return ChannelSendResult(
                False, self.channel_id, self.channel_label, f"HTTP {resp.status_code}"
            )
        except Exception as e:
            return ChannelSendResult(False, self.channel_id, self.channel_label, str(e))
```

基类已提供 `config["types"]` 订阅过滤（`supports()`）、`config["enabled"]` 开关读取与 `channel_id`（如 `notify-telegram-1`）。

### 2. 注册 `SectionMeta`（补齐三件套）

在 `app/core/config_schema.py` 的 `SECTIONS` 登记：

```python
"notify-telegram": SectionMeta(
    name="notify-telegram",
    display_name="Telegram 通知",
    order=525,
    is_multi_instance=True,
    sensitive_fields=frozenset({"bot_token"}),
    visible_in_ui=False,
    hidden_reason="在配置页「通知渠道」弹窗管理",
),
```

同时**必须**完成三件套（详见根目录 `AGENTS.md`「新增配置项」与 `TestConfigCoverage`）：在 `config.example.ini` 补充段键注释、在 `docs/config/notification-configuration.md` 补充说明。

### 3. 装配渠道

在 `app/services/notification_service.py::load_channels_from_config` 中仿照 `notify-webhook-` 分支注册新渠道实例。

### 4. 暴露 CRUD 与测试 API

在 `app/api/notification.py` 仿照 `/api/notification/webhooks` 增加列表 / 创建 / 更新 / 删除 / 测试发送端点。保存后由 `config_runtime.py` 自动触发渠道热加载。

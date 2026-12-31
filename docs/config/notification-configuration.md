---
title: 🔔 通知配置
order: 25
---

# 🔔 通知配置

Bangumi-syncer 可以在同步成功、同步失败、出现待确认候选、追番总结完成等时刻主动发送通知。全部配置都在 **「配置管理 → 通知配置」** 中完成，**无需手写配置文件**。

::: tip 推荐配置
建议至少把 **「同步失败」** 订阅到一个常用渠道（钉钉 / 企业微信 / Webhook），出问题时能第一时间收到提醒。
:::

## 工作方式

通知流程分三步：

```
发生事件  →  匹配「通知规则」  →  发送到对应渠道
```

- **先配渠道**：点卡片右上角 **「渠道配置」**，添加 Webhook、邮件、企业微信或钉钉（每类都可添加多个实例）。
- **再建规则**：点卡片右上角 **「新建配置」**，勾选「哪些事件」发到「哪些渠道」。
- **内置「站内信」**：系统默认开启站内信，事件会直接记录在 Web 界面顶部消息收件箱中，也可在通知规则的渠道列表里看到。

::: warning 未建规则时外部渠道不会发消息
外部通知渠道必须被某条启用的「通知规则」选中才会发送。如果你想暂时静默所有外部推送，关闭或删除规则即可，不必删渠道。同类通知默认有 **60 秒冷却时间**，避免短时间内刷屏。
:::

## 通知渠道

在 **「渠道配置」** 弹窗里有 4 个标签页，点击「添加配置」即可编辑，保存后立即生效，也支持一键发测试消息：

### Webhook（最通用）

适合接入 Bark、Telegram Bot、飞书、Discord、Home Assistant 或任意自定义 HTTP 接口。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 启用 | 是 | 关闭后不参与推送 |
| Webhook URL | 是 | 完整 HTTP(S) 地址 |
| 请求方法 | 否 | `POST`（默认，发 JSON）或 `GET`（作为查询参数） |
| 自定义请求头 | 否 | JSON 格式，如 `{"Authorization": "Bearer xxx"}` |
| 消息模板 | 否 | **建议留空**（自动使用默认模板）；需要自定义结构时填入**内联 JSON**，也可点 **「填入内置模板作为起点」** |

### 邮件（适合长文与总结）

适合接收追番总结、今日放送早报等需要排版留存的内容，支持 QQ 邮箱、Gmail、Outlook、自建 SMTP 等。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 启用 | 是 | 关闭后不参与推送 |
| SMTP 服务器 / 端口 | 是 | SSL 通常 `465`，STARTTLS 通常 `587` |
| SMTP 用户名 | 是 | 完整邮箱地址 |
| SMTP 密码/授权码 | 新建必填 | 编辑时留空表示不修改；QQ 邮箱等需填写**授权码** |
| 发件人地址 | 否 | 留空默认使用 SMTP 用户名 |
| 收件人地址 | 是 | 多个收件人可用逗号或分号分隔 |
| 使用 TLS 加密 | 是 | 端口 `465` 时请保持开启 |
| 邮件标题模板 | 否 | 留空则使用默认标题 |
| 邮件模板 | 否 | 从下拉框选择模板，下方会**实时预览效果**（默认使用内置 `default`；追番周报/月报可选内置海报墙模板 `summary-posters`） |

### 企业微信

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 启用 | 是 | 关闭后不参与推送 |
| Webhook Key | 是 | 群机器人地址里的 `key` 参数值，或直接粘贴完整 URL |
| 消息类型 | 否 | `文本`（默认）或 `Markdown` |
| 请求内容模板 | 否 | 建议留空使用默认格式；自定义时填完整内联 JSON |

### 钉钉

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 启用 | 是 | 关闭后不参与推送 |
| Access Token | 是 | 群机器人地址里的 `access_token` 值，或直接粘贴完整 URL |
| Secret | 否 | 机器人安全设置开启「加签」时填写的密钥 |
| 消息类型 | 否 | `文本`（默认）或 `Markdown` |
| 请求内容模板 | 否 | 建议留空使用默认格式；自定义时填完整内联 JSON |

## 通知规则

点击 **「新建配置」** 创建规则，规则卡片上只展示名称、启停状态、订阅的事件和选择的渠道（支持随时编辑或删除）：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| 启用 | 是 | 关闭后该规则不生效 |
| 规则名称 | 是 | 便于区分的名字，如「同步失败钉钉告警」 |
| 触发事件 | 否 | 按分类勾选要接收的事件；**全部不勾选 = 接收所有事件** |
| 通知渠道 | 是 | 至少选择 1 个渠道（可多选） |

常见事件分组：**同步流程**（成功/失败等）、**匹配质量**（匹配到番剧、候选待确认、匹配歧义等）、**数据源**（拉取失败、返回空）、**调度任务**（飞牛 / fongmi / Trakt / 今日放送 / 追番总结等）、**Bangumi API**（不可达/恢复等）、**系统运维**（任务失败、登录锁定、磁盘告警等）。

## 默认模板与消息格式

所有渠道都建议先把模板**留空**，直接使用内置模板即可完整发送所有事件（包括追番总结正文和带任务名的标题），并且升级后会自动获得改进。

### Webhook 实际发出的内容

默认模板文件位于 `templates/notifications/webhook/default.json`。以「追番总结」为例，实际发出的 JSON 长这样（事件专属字段直接放在**顶层**，没有 `extra` 这一层）：

```json
{
  "title": "📊 追番总结 - 每日总结",
  "type": "watching_summary_daily",
  "timestamp": "2026-08-15 09:00:00",
  "user": "alice",
  "anime": "",
  "episode": "",
  "source": "summary",
  "error": "",
  "job_name": "每日总结",
  "summary": "本周共观看 3 部番剧，合计 12 集……",
  "date_range": "2026-08-09 ~ 2026-08-15",
  "record_count": 12
}
```

### 常用占位符

在自定义模板里可以用 `{变量名}` 引用以下信息（没有值的变量会自动替换为空串）：

- **基础信息**：`{timestamp}`、`{user_name}`、`{bgm_username}`、`{source}`、`{notification_type}`、`{type_display_name}`、`{type_icon}`、`{payload_title}`
- **番剧与集数**：`{title}`、`{ori_title}`、`{bgm_title}`、`{season}`、`{episode}`、`{ep_label}`（剧场版为「剧场版」，无集数时为空）、`{media_type}`、`{subject_id}`、`{episode_id}`
- **错误信息**：`{error_message}`、`{error_type}`
- **追番总结**：`{job_name}`、`{summary_text}`、`{date_range}`、`{record_count}`、`{lookback_days}`、`{model}`、`{tokens_used}`
- **追番报告统计与海报墙**（内置 `summary-posters` 邮件模板及自定义报告模板可用）：
  - 概览指标：`{report_works}`（观看作品数）、`{report_unique}`（去重集数）、`{report_success}`、`{report_failed}`、`{report_active}`（活跃天数）、`{report_period_days}`、`{report_peak}`（峰值日期）、`{report_peak_count}`、`{report_sources}`、`{report_first_title}` / `{report_last_title}`
  - 封面海报墙（Top 6，按观看集数排序）：`{poster_1_url}`..`{poster_6_url}`、`{poster_1_title}`..`{poster_6_title}`、`{poster_1_count}`..`{poster_6_count}`、`{poster_1_link}`..`{poster_6_link}`、`{poster_1_display}`..`{poster_6_display}`
  - 番剧排行（Top 3）：`{rank_1_title}`..`{rank_3_title}`、`{rank_1_count}`..`{rank_3_count}`、`{rank_1_progress}`..`{rank_3_progress}`、`{rank_1_sync}`..`{rank_3_sync}`
  - 每日节奏（1~31）：`{day_1_label}`..`{day_31_label}`、`{day_1_date}`..`{day_31_date}`、`{day_1_count}`..`{day_31_count}`、`{day_1_height}`..`{day_31_height}`

### 事件专属字段说明

Webhook 默认输出时，除了基础字段，还会把当前事件特有的信息直接平铺到 JSON 顶层（例如追番总结的 `summary` / `job_name` / `date_range` / `record_count`，候选待确认的 `candidates_count` / `top_candidate_name`，今日放送的 `airdate` / `total`，版本升级的 `current_version` / `latest_version` 等）。

字段值为空时不会输出该键；但数值 `0` 和布尔值 `false` 属于有效值，会正常保留。

## 自定义模板（进阶）

仅当你确实需要更换排版或适配特定接收端格式时，才需要自定义模板。

### Webhook：留空或填入内联 JSON

- **留空**：使用内置文件 `templates/notifications/webhook/default.json`（推荐）。
- **自定义**：在「消息模板」框里**填入合法的内联 JSON**（不要填 `default` 等纯文件名，那会导致 JSON 解析失败）。你可以先点 **「填入内置模板作为起点」** 再修改；若希望自定义结构也自动带上追番总结正文等事件专属字段，请保留 `"extra": "__type_fields__"` 这一行（渲染时会被自动替换为顶层专属字段，不会发出字面量）。
- 若使用企业微信 / 钉钉自定义模板，同样只能填入内联 JSON，不会自动附加专属字段，如需追番总结正文请把 `{summary_text}` 写进内容中。

```json
{
  "msgtype": "markdown",
  "markdown": {
    "content": "## {type_icon} {type_display_name}\n\n> **番剧**: {title} {ep_label}\n> **用户**: {user_name}\n> **时间**: {timestamp}\n\n{error_message}"
  }
}
```

### 邮件：放入 HTML 模板文件并下拉选择

1. 将 `.html` 模板文件放到 **`templates/notifications/email/`** 目录（如 `fancy.html`）。Docker 部署时需将 `./templates:/app/templates` 挂载到容器。
2. 邮件**主题**取自 HTML 的 `<title>` 标签（写 `{payload_title}` 即可保持与默认一致）；**正文**写 `<body>` 内，建议用内联 CSS 保证邮箱客户端兼容性，追番总结正文请写上 `{summary_text}`。
3. 可选：在同目录放一个同名的 `.txt` 文件作为纯文本版本；不放也能正常发送。
4. 回到 **「渠道配置 → 邮件」**，在 **「邮件模板」** 下拉框中选中新文件即可实时预览并保存，无需重启。

插入 HTML 的变量值会自动转义，避免标题或总结内容里的特殊符号破坏页面结构。

## 调试与小贴士

- **快速测试**：保存渠道后直接点击该渠道旁的「测试」按钮，即可验证连通性与渲染效果。
- **改模板即生效**：修改邮件 `.html` 文件或 Webhook 内联 JSON 后无需重启程序，下次发送自动读取最新内容。
- **找不到自定义模板**：请核对目录一定是 `templates/notifications/email/`（邮件）或 `templates/notifications/webhook/`（Webhook 默认文件），且扩展名正确（`.html` / `.json`）。

## 相关链接

- [📋 配置管理逐项说明](/config/configuration) — 全局设置与今日放送提醒
- [🧠 AI 追番总结与记忆](/config/summary-memory) — 配置追番总结任务
- [🔄 Bangumi Replay 自动补发](/config/bangumi-replay) — 接口不可达与排队补发

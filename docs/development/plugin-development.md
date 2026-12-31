---
title: 插件开发
order: 85
---

# 插件开发

社区插件与宿主运行在同一 Python 进程里，**不是沙箱**。只安装你信任的来源。公开稳定入口只有 `from app.plugins.sdk import ...`。

内置插件的实现放在 `app/plugins/builtin/<name>/`。升级后配置键、Webhook 地址、数据库表名都不变。

## 清单 `plugin.json`

必填：`id`、`name`、`version`、`category`、`api_version`、`permissions`、`config_version`。

- `id`：小写字母开头，只能含小写字母、数字和连字符。内置插件以 `builtin-` 开头，社区插件不得占用。
- `api_version`：默认 `>=1.0,<2.0`，相对宿主 `PLUGIN_API_VERSION = "1.0"`。
- `category`：`data_source` / `matcher` / `notifier` / `dashboard` / `utility` / `mcp`（界面显示为数据源 / 匹配增强 / 通知渠道 / 看板视图 / 实用工具 / AI 扩展）。
- `permissions`：安装前会用大白话展示；升级若新增高风险权限会再确认一次。
- 可选：`depends_on`、`min_app_version`、`homepage`、`icon`（插件目录内的 `icon.svg` / `png` / `webp`，禁止远程 URL）、`authors`（字符串或字符串数组；旧字段 `author` 仍可用）、`entry`（默认 `plugin:Plugin`）。卡片把作者压进版本那一行（前两位，其余收成「等 N 人」）。
- 社区插件通过 `ctx.routes.include()` 挂载的页面强制在 `/plugin-runtime/<id>`，Webhook 强制在 `/Webhook/<id>`，不能占用 `/api` 或站点根路径。安装前会核对权限清单。

## 生命周期

`on_load` → `on_enable` → `on_config_changed` → `on_disable` → `on_unload`。

启停失败会回收已登记的导航、卡片、路由、调度、钩子和 MCP 工具，不会留下半注册状态。

## `PluginContext`

| 门面 | 权限 | 用途 |
| --- | --- | --- |
| `ctx.ui` | `ui:nav` / `ui:card` | 侧栏与数据看板 |
| `ctx.routes` | `routes:register` / `webhook:register` | 页面与 Webhook |
| `ctx.scheduler` | `scheduler:register` | 定时任务（社区 job id 前缀 `plugin:{id}:`） |
| `ctx.notify` | `notify:channel` / `notify:type` | 通知渠道或事件类型 |
| `ctx.hooks` | `hook:sync` / `hook:match` | 同步钩子与匹配 Step |
| `ctx.mcp` | `mcp:tool` | 工具名强制 `plugin_<id>_` 前缀 |
| `ctx.storage` | `storage:kv` | 插件自己的 KV |
| `ctx.http` | `network:http` | 出站 HTTP（禁止 file/内网/元数据地址） |
| `ctx.sync` | `sync:submit` | 只能走 `submit_item` → `sync_custom_item` |

禁止直接 `import app.core.database` 或 `app.services.sync_service` 内部符号。

## 匹配插槽

宿主固定顺序：`Normalize → CustomMapping → [matcher 插件 Step 按 priority] → APISearch`。

- Bangumi Data 默认 priority `100`（终端命中）
- 社区默认 `150`
- Archive 默认 `200`（非终端）

LLM 匹配不是 Step，挂在匹配失败后的入队钩子。

## 安装与发布

1. 仓库根目录放 `plugin.json`
2. GitHub Topic 加上 `bangumi-syncer-plugin`
3. 或在插件中心「社区发现」粘贴 GitHub 仓库地址，或上传 ZIP
4. 建议在根目录放 `README.md`（详情「说明」）和 `CHANGELOG.md`（详情「更新日志」）。没有 changelog 时，插件中心会用该仓库的 GitHub Release 列表顶上。Markdown 会按发行说明同一套白名单清洗后再展示。

内置插件在 `app/plugins/builtin/<name>/` 根目录带了这两份文件，可直接当社区插件的样例：说明里写清用途、权限、配置键和接入步骤，更新日志用 Keep a Changelog，版本号与 `plugin.json` 的 `version` 一致。

ZIP 限制：压缩 20MiB、解压 60MiB、最多 1000 个文件；拒绝 Zip Slip 与符号链接。`README.md` / `CHANGELOG.md` 只允许出现在包根目录（禁止路径穿越），单文件不超过 256KiB。社区插件可独立升级、回滚；内置插件随宿主发版，只改某个内置包时请递增该包 `plugin.json` 的 `version`，并在对应 `CHANGELOG.md` 顶部追加一节。

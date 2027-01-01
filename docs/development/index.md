---
title: 🛠️ 开发文档
order: 100
---

# 🛠️ 开发文档

本章节面向参与开发、排查问题或接入新驱动的贡献者（普通用户无需阅读）。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [📝 贡献指南](./contributing) | 环境搭建、Git Hooks、测试自检、VitePress 构建与 PR 规范 |
| [🔄 同步服务](./sync-service) | `CustomItem`、5 步 `MatchPipeline`、裁决/门控、4 步 `SyncPipeline`、`BangumiApi` |
| [⏰ 调度器框架](./scheduler) | `BaseScheduler`、超时职责、`SchedulerRegistry`、全局热重载 |
| [⚙️ 配置系统](./config) | `ConfigManager`、`SectionMeta` 全量字段、三件套守卫、热重载与还原点 |
| [🗄️ 数据库仓储层](./database) | SQLite 全量表与 Repository、`PRAGMA`、增量迁移 |
| [🔐 OAuth 集成](./oauth) | `OAuthProvider` 注册表、PKCE 与 `oauth_states` 原子消费 |
| [🔔 通知系统](./notifications) | 事件/规则/渠道/模板解耦模型、新增渠道流程 |
| [🤖 Agent 运行时与场景协议](./agent-runtime) | `ScenarioHooks`、流式 span/replay、LLM 层与 Summary/Memory 架构 |
| [🧪 LLM 匹配 Eval 方案](./eval) | 两层评测（离线 VCR 回放 + 真实模型 judge）、场景与运行手册 |
| [🔌 MCP Server（内置模块）](./mcp) | FastMCP 子应用、OAuth 2.1/DCR/CIMD、Scope 边界与部署约束 |
| [🧾 日志分级约定](./logging) | 统一格式、中文模块标签、级别判据与静态守卫 |
| [🧪 测试与 CI](./testing) | 测试目录、手动脚本、E2E 与 GitHub Actions 工作流 |
| [🧩 新驱动接入指南](./new-driver-guide) | Webhook / 拉取型驱动从零接入模板与避坑清单 |
| [🔌 插件开发](./plugin-development) | `plugin.json`、SDK 契约、匹配插槽、安装与权限 |
| [📧 Trakt 邮箱登录协议](./trakt-login-protocol) | OTP + PKCE 换取 Bearer 凭证协议与安全要点 |

---

## v4.0.0 架构概览

```mermaid
flowchart TB
    subgraph Entry["入口层"]
        API["app/api/ (FastAPI 路由与 Webhook)"]
        MCP["app/mcp/ (独立 ASGI 子应用 mount '/')"]
        SCHED["SchedulerRegistry (APScheduler)"]
    end

    subgraph CoreSvc["核心业务层 app/services/"]
        SYNC["sync_service/ (编排 + 4 步 SyncPipeline)"]
        MATCH["matching/ (5 步 MatchPipeline + Arbiter + Gates)"]
        DRV_WH["Webhook 驱动: plex / emby / jellyfin / custom"]
        DRV_PULL["拉取驱动: feiniu / fongmi / trakt"]
        AGENT["agent/ + llm/ + summary/ + memory/"]
        AUX["notification / mapping / config_runtime / restore_point / upgrade"]
    end

    subgraph Infra["基础设施与工具层"]
        CORE["app/core/ (config / config_schema / accounts / database / security / logging)"]
        UTILS["app/utils/ (bangumi_api / bangumi_archive / bangumi_data / notifier)"]
    end

    API --> DRV_WH --> SYNC
    SCHED --> DRV_PULL --> SYNC
    SCHED --> AGENT
    MCP --> CORE
    SYNC --> MATCH
    MATCH --> UTILS
    SYNC --> UTILS
    AGENT --> CORE
    AGENT --> UTILS
    AUX --> CORE
```

- **驱动委托**：所有媒体源（Webhook 推送型 `plex`/`emby`/`jellyfin`/`custom`；定时拉取型 `feiniu`/`fongmi`/`trakt`）统一输出 `CustomItem` 并委托 `sync_service.sync_custom_item()`。
- **独立挂载**：内置 MCP Server 通过 `app.mount("/", mcp_app)` 挂载，并用 `combine_lifespans` 合并生命周期（详见 [MCP Server](./mcp)）。

---

## 仓库目录结构

```text
app/
├── main.py                      # FastAPI 入口（lifespan、路由挂载、安全响应头）
├── api/                         # HTTP 路由（sync / config / agent_runs / restore_point 等）
├── mcp/                         # 内置 FastMCP 服务（server / provider / keys / consent / tools）
├── core/
│   ├── accounts.py              # Bangumi 账号统一访问层（DB 唯一真相源）
│   ├── config.py                # ConfigManager（INI 读写、备份恢复、热重载通知）
│   ├── config_schema.py         # SectionMeta / FieldMeta 注册表（单一真相源）
│   ├── config_secret_crypto.py  # Fernet 加解密（敏感配置与 replay_delta）
│   ├── database/                # SQLite 仓储层（20 张表 / 12 个 Repository）
│   ├── scheduler_registry.py    # 调度器统一注册表
│   ├── notification_registry.py # 通知类型元数据注册表
│   ├── security.py              # 会话鉴权与登录限流
│   └── logging.py               # 自研 Logger 与 stdlib 桥接器
├── models/                      # Pydantic 模型（sync.py 含 CustomItem）
├── services/
│   ├── sync_service/            # 编排器、4 步执行管线、任务管理、重试与缓存
│   ├── matching/                # 5 步匹配管线、arbiter、gates、episode_weight、llm_assist
│   ├── agent/                   # 通用运行时（loop / budget / execution / observe / run）
│   ├── llm/                     # 流式 LLM 客户端与 3 种 provider
│   ├── memory/                  # 热层/冷层/FTS 记忆服务
│   ├── summary/                 # 追番总结生成与调度
│   ├── oauth/                   # 通用 OAuth 2.0（PKCE / state 原子消费）
│   ├── bangumi/                 # Bangumi OAuth 与账号资料
│   ├── base/                    # 驱动基类（scheduler.py / notifier_helpers.py）
│   ├── custom/ emby/ jellyfin/ plex/   # Webhook 型驱动
│   ├── feiniu/ fongmi/ trakt/          # 拉取型驱动
│   ├── config_runtime.py        # 配置热重载协调器
│   ├── restore_point_service.py # 整包还原点导出/校验/导入
│   ├── upgrade_service.py       # 应用在线升级
│   ├── scheduler_bootstrap.py   # 场景装配与调度器注册入口
│   ├── scenarios.py             # Agent 场景静态装配（Composition Root）
│   └── notification_service.py / mapping_service.py / inbox_service.py
└── utils/
    ├── bangumi_api/             # 同步/异步 HTTP 层、限速、失败分类、Archive 短路、校验
    ├── bangumi_archive/         # 本地归档导入、标题归一化、FTS 检索
    ├── bangumi_data/            # 离线数据源索引与匹配
    └── notifier/                # 通知渠道与模板渲染

templates/                       # Jinja2 模板（根目录，含 config/、dashboard/、notifications/、trakt/）
static/                          # 静态资源（根目录，含 css/、js/、fonts/）
eval/                            # LLM 匹配评测（golden/、fixtures/、lib.py、run_eval.py、judge.py）
skills/bangumi-syncer/           # MCP Skill 定义（SKILL.md 受守卫测试保护）
tests/                           # 单元 / API / eval / integration / e2e 测试
docs/                            # VitePress 文档站
```

---

## 开发配置与安全响应头

### 配置文件查找顺序

`app/core/config.py` 按以下优先级确定活动配置：

1. `CONFIG_FILE` 环境变量（文件存在时生效）
2. `/app/config/config.ini`（Docker 挂载路径）
3. `config.dev.ini`（本地开发推荐：避免改动真实 `config.ini`）
4. `config.ini`（默认路径；不存在时首次启动从 `config.example.ini` 复制）

### 内置安全机制

- **敏感信息加密**：`SectionMeta.sensitive_fields` 标记的字段写入 INI 时自动经 `config_secret_crypto.py`（Fernet）加密。
- **Web 安全响应头**：`app/main.py` 中的 `csp_middleware` 为所有 HTML 响应附加 `Content-Security-Policy`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`。
- **登录限流**：连续登录失败超阈值后由 `SecurityManager` 临时锁定。

---

## 常见任务速查

| 想做什么 | 去哪看 |
| --- | --- |
| 排查某部番为什么没匹配上 / 改匹配打分 | [同步服务](./sync-service) + `app/services/matching/` |
| 新增一个媒体服务器驱动 | [新驱动接入指南](./new-driver-guide) |
| 新增或修改配置项（注意三件套守卫） | [配置系统](./config) + 根目录 `AGENTS.md` |
| 新增数据库表或迁移字段 | [数据库仓储层](./database) |
| 调试或扩展 LLM 匹配 Agent | [Agent 运行时](./agent-runtime) + [Eval 方案](./eval) |
| 修改内置 MCP 工具或排查 OAuth/CIMD | [MCP Server](./mcp) |
| 跑测试、基线检查或 E2E | [测试与 CI](./testing) |

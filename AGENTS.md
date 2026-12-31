# AGENTS.md

AI 编码助手与协作者的 2 分钟定位手册。人类贡献流程、Git Hooks 与 VitePress 说明见 [CONTRIBUTING.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/CONTRIBUTING.md)；模块设计与架构细节见 `docs/development/`。

## 项目概览

Bangumi-syncer 将 Plex、Emby、Jellyfin、Custom、飞牛、Fongmi、Trakt 的观看进度同步到 [Bangumi](https://bgm.tv/) 官方 API（Python `>=3.10`，FastAPI + Jinja2 + SQLite + APScheduler + FastMCP，默认端口 `8000`）。

## 常用命令

```bash
uv sync --group dev
uv run ruff check . && uv run ruff format .
uv run djlint templates/ --reformat                                  # 仅改 Jinja 模板时
uv run pytest tests/ --cov=app --cov-report=term                     # 单测（默认并行，-n 0 调试）
uv export --format requirements.txt --no-dev -o requirements.txt     # 改运行时依赖后，先 uv lock
uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

## 2 分钟任务路由（Task → Files → Tests）

| 任务域 | 核心代码路径 | 优先跑的测试 |
| --- | --- | --- |
| HTTP / API 路由 | `app/api/`（只读示例 `health.py`，Webhook 分发 `sync.py`） | `tests/api/` |
| 同步与匹配管线 | `app/services/sync_service/`、`app/services/matching/`（`pipeline.py`、`arbiter.py`、`gates.py`、`steps/`） | `tests/services/test_sync_*.py`、`tests/services/matching/` |
| Bangumi API / Archive / Replay | `app/utils/bangumi_api/`、`app/plugins/builtin/bangumi_archive/`、`app/plugins/builtin/bangumi_data/`、`app/plugins/builtin/bangumi_replay/` | `tests/utils/test_bangumi_*.py`、`tests/utils/test_archive_*.py` |
| 配置 / 加密 / 热重载 / 还原点 | `app/core/config.py`、`config_schema.py`、`config_secret_crypto.py`、`app/services/config_runtime.py`、`restore_point_service.py` | `tests/test_config_schema.py`、`tests/core/test_config*.py` |
| 数据库 / 仓储 / 账号 | `app/core/database/`、`app/core/accounts.py` | `tests/core/test_database*.py`、`tests/core/test_accounts*.py` |
| 定时调度器 | `app/services/base/scheduler.py`、`app/core/scheduler_registry.py`、`app/services/scheduler_bootstrap.py` | `tests/core/test_scheduler_registry.py`、`tests/services/test_llm_match_scheduler.py` |
| 通知与模板 | `app/services/notification_service.py`、`app/core/notification_registry.py`、`app/utils/notifier/` | `tests/utils/test_notifier*.py`、`tests/utils/test_notification_titles.py` |
| OAuth / Trakt | `app/services/oauth/`、`app/services/bangumi/`、`app/plugins/builtin/trakt/` | `tests/trakt/`、`tests/services/test_trakt_*.py` |
| LLM / Agent / Summary / Memory | `app/services/llm/`、`app/services/agent/`、`app/plugins/builtin/summary/`、`app/services/scenarios.py` | `tests/services/agent/`、`tests/eval/` |
| 内置 MCP Server | `app/mcp/`（`server.py`、`provider.py`、`keys.py`、`consent.py`、`tools.py`） | `tests/test_mcp_*.py`、`tests/test_main_mcp.py` |
| Web UI / 模板 / 静态资源 | `templates/`、`static/`、`app/api/pages.py` | `tests/test_*_ui.py`、`tests/e2e/` |
| 插件系统 | `app/plugins/`、`app/api/plugins.py`、`app/core/navigation_registry.py` | `tests/plugins/`、`tests/test_plugins_page_ui.py` |

## 硬性 CI 守卫速查

改动对应区域前，先确认不会触发以下自动化守卫：

| 守卫测试 | 约束内容 |
| --- | --- |
| `tests/test_config_schema.py::TestConfigCoverage` | 新增/修改 INI 段与键必须完成下方「新增配置项」三件套 |
| `tests/core/test_logging.py::TestUniformLogStyle` | `app/` 下日志禁含表情符号、重复模块前缀、英文整句；使用中文说明并保留必要技术原文 |
| `tests/services/agent/test_log_levels.py` | agent 生态 `except` 块内禁止 `logger.debug` |
| `tests/services/agent/test_import_style.py` | `app/`、`eval/`、`tests/` 中 agent 相关导入禁止使用 `as` 别名 |
| `tests/utils/test_notification_titles.py::TestDocsExampleMatchesRealOutput` | 通知标题文档示例必须与真实渲染输出一致 |
| `tests/test_skill_md_mcp_address_check.py` | 保护 `skills/bangumi-syncer/SKILL.md` 中的 MCP 地址检查与约束文案 |
| `tests/eval/test_golden_replay.py` | L1 离线 VCR 回放（零网络、禁录），prompt / tools / 消息序列变动会触发指纹校验失败 |
| `tests/e2e/` | Playwright E2E 须加 `-n 0 -m e2e --browser chromium`（关闭默认 xdist 并行） |
| `tests/plugins/` | 内置插件清单、默认启停、SDK 公开面、关闭即回收、Zip Slip、还原点 v2 |

## 新增配置项（强制三件套）

新增任何配置段或配置键时，必须同时完成以下三件事，否则 `TestConfigCoverage` 在 CI 失败：

1. **`config.example.ini`**：写入段与键，并用注释说明取值含义与默认值。
2. **`docs/`**：在用户文档中出现该键名（通常为 `docs/config/configuration.md`，独立功能写对应页面如 `bangumi-archive.md` / `bangumi-replay.md` / `notification-configuration.md`），面向普通用户避免技术术语。
3. **配置页**：在 `app/core/config_schema.py` 注册 `SectionMeta`，并在 `templates/config/` 提供表单字段（`name="段名.键名"`，段名用下划线）。

无法在配置页提供字段时必须显式声明原因（禁止隐藏配置项）：

- 整段不做配置页：`visible_in_ui=False` + `hidden_reason="实际配置入口"`。
- 段可见但个别键不做入口：在 `SectionMeta.manual_keys` 逐键写明原因。

字段约定：`SectionMeta.fields` 默认值须与后端兜底常量一致（如 `arbiter.DEFAULT_*`）；布尔字段按需选用 `default_true`（缺失视为开）或 `loose_true`（兼容字符串 `'true'`，缺失视为关）。

## 关键约定与安全

- **风格**：以 `pyproject.toml` 中的 Ruff / djLint 配置为准，勿在其他文档重复粘贴规则全文。
- **架构**：新 HTTP 路由放 `app/api/`，业务与编排放 `app/services/`；所有媒体驱动须委托 `sync_service.sync_custom_item()`，禁止直调 Bangumi API 绕过鉴权、黑名单、记录与通知。
- **PR 标题与标签**：`<type>(<scope>): <中文简述>`，标签映射 `feat→feat`、`fix→bug`、`perf→perf`、`refactor→refactor`、`docs→docs`、`chore→chore`；单插件用 `type(plugin/<名>)` 并加 `plugin` 标签，宿主框架用 `type(plugins)`。详情见 [CONTRIBUTING.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/CONTRIBUTING.md)。
- **插件**：新能力放 `app/plugins/builtin/<name>/` 或社区包；同步必须委托 `sync_service.sync_custom_item()`（SDK 为 `ctx.sync.submit_item`）。社区插件只依赖 `app.plugins.sdk`。
- **敏感信息**：勿将 Bangumi Token、密码、私钥或 `config.ini` 写入仓库。

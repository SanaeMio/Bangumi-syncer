---
title: 🧪 测试与 CI
order: 12
---

# 🧪 测试与 CI

依赖安装、提交前检查与 Git Hooks 安装统一见 [贡献指南](./contributing)。

## 测试目录结构

```text
tests/
├── conftest.py                  # 全局 fixture（配置隔离、wire_scenarios、test_server）
├── mcp_helpers.py               # MCP 测试辅助工厂
├── api/                         # API 路由与鉴权测试
├── core/                        # 配置、加密、数据库、日志、安全、调度注册表
├── models/                      # Pydantic 模型测试
├── services/                    # SyncService、各驱动、调度器、config_runtime
│   ├── agent/                   # Agent 运行时、chat_span、replay、AST 守卫
│   └── matching/                # 匹配管线、arbiter、llm_assist
├── trakt/                       # Trakt 专项测试
├── utils/                       # BangumiApi、Archive、通知渠道/模板、标题归一化
├── eval/                        # L1 离线 VCR 回放（test_golden_replay.py，零网络）
├── e2e/                         # Playwright E2E（15 个文件 / 87 条用例，默认排除）
├── integration/
│   └── test_docker_perms.sh     # Docker 镜像权限兼容测试
└── test_*.py                    # 顶层守卫与 UI/MCP 集成测试（如 test_config_schema.py、test_mcp_*.py）
```

## 常用测试命令

```bash
# 全量单测 + 覆盖率（pyproject.toml 默认 -n auto --dist=loadscope -m 'not e2e'）
uv run pytest tests/ --cov=app --cov-report=term

# 定向测试 / 调试单用例
uv run pytest tests/services/matching/
uv run pytest tests/eval/ -q
uv run pytest tests/ -k "blacklist or gate" -n 0

# 使用本地真实 config.ini 调试（默认隔离到 config.example.ini + 临时目录）
BS_TEST_USE_LOCAL_CONFIG=1 uv run pytest tests/services/test_sync_service.py

# E2E（必须 -n 0 关闭默认并行；共 15 文件 / 87 条用例）
uv run playwright install chromium
uv run pytest tests/e2e/ -n 0 -m e2e --browser chromium

# Docker 权限集成测试
docker build -t bangumi-syncer:test .
./tests/integration/test_docker_perms.sh bangumi-syncer:test
```

::: info 测试隔离约定
- `conftest.py` 导入 `app` 前将 `CONFIG_FILE` 指向临时目录，并强制禁用 `bangumi-archive` 与 `bangumi-replay`，避免后台线程拖慢测试。
- HTTP 请求统一用 `respx` mock `httpx`；数据库用 `tmp_path` 临时 SQLite；异步测试（`asyncio_mode = "auto"`）直接写 `async def test_...`。
:::

## 手动验证脚本与关键入口

以下验证依赖本地归档库、真实网络或人工判断，**不接入 CI**，改对应模块时按需手动运行：

| 场景 | 工具 / 命令 | 前置条件 | 写库 / 写 Bangumi |
| --- | --- | --- | --- |
| 匹配基线回归 | `uv run python scripts/golden_check.py`（加 `--l2` 跑全量管线） | L1 自带 fixture；L2 需 `data/archive/` 归档库 | 否 |
| 刷新匹配基线 | `uv run python scripts/gen_golden_cases.py --mode l1\|l2\|all` | 同上（基线是行为快照，结合命中率判断方向） | 否 |
| 裁决层 A/B 评估 | `uv run python scripts/eval_arbiter.py [N]` | 需 archive 归档库 | 否 |
| 记忆三件套只读自检 | `uv run python scripts/memory_selfcheck.py [--db ...]` | 需真实 `sync_records.db` | 否 |
| LLM 匹配 L2 评测 | `EVAL_LLM_API_KEY=... uv run python eval/run_eval.py --mode live --all --judge` | 需 LLM Key（见 [Eval 方案](./eval)） | 否 |
| 匹配测试 / 同步测试 | `/debug`（`POST /api/test-match`、`POST /api/test-sync`） | 同步测试需 Bangumi Token | 匹配否 / 同步**是** |
| 驱动 / 队列 / 摘要 / 通知实测 | `/debug`、`POST /api/feiniu/sync/manual`、`POST /api/fongmi/debug/{scan,sync}`、`POST /api/trakt/sync/manual`、`POST /api/bangumi_replay/replay`、`POST /api/summary/jobs/{name}/{test,trigger}`、`POST /api/notification/test`、`POST /api/llm/test` | 视外部依赖而定 | 同步/补发**是** |

> 用户名未配好时，可临时开启 `[sync] test_skip_permission_check = true`，仅对测试来源跳过权限校验。

## CI / CD 工作流

`.github/workflows/` 关键工作流：

| 工作流 | 触发条件 | 内容 |
| --- | --- | --- |
| `lint.yml` | push `main` / PR（忽略 `docs/**` 与 `*.md`） | `ruff check .`、`ruff format --check .`、`djlint templates/ --check` |
| `ci-tests.yml` | push `main` / PR（忽略 `docs/**` 与 `*.md`） | `pytest` + 覆盖率上传 Codecov；镜像相关路径改动时跑 `test_docker_perms.sh` |
| `e2e-tests.yml` | push `main` / PR（模板/静态/API/core/E2E 等路径） | Playwright E2E（chromium，2 分片并行），失败留档截图/视频/trace |
| `docs.yml` | push `main` / PR（`docs/`、`CONTRIBUTING.md`、`scripts/sync-dev-docs.mjs` 等） | 根目录执行 `npm run docs:build`；`main` 合并后部署 GitHub Pages |
| `docker-build-test.yml` | push `main`（镜像相关路径） | 构建多架构 `:test` 镜像 |
| `docker-release.yml` / `release-zip.yml` | 推送 `v*` tag | 发布多架构镜像与 Release zip 包 |

> 本地 Git Hooks 与 `--no-verify` 跳过说明见 [贡献指南](./contributing)。

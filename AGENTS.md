# AGENTS.md

面向 AI 编码助手与本仓库协作者的快速上下文（人类贡献流程仍以 [README.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/README.md) 与 [CONTRIBUTING.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/CONTRIBUTING.md) 为准）。

## 项目概述

Bangumi-syncer 将常见媒体库（Plex、Emby、Jellyfin、Trakt、飞牛等）的观看进度同步到 [Bangumi（番组计划）](https://bgm.tv/) 官方 API。提供基于 **FastAPI** 的 Web 管理与同步接口，默认本地访问 `http://localhost:8000`。

## 技术栈与环境

- **Python**：`>=3.10`（见 [pyproject.toml](https://github.com/SanaeMio/Bangumi-syncer/blob/main/pyproject.toml) 中 `requires-python`）。
- **运行时**：FastAPI、Uvicorn、Jinja2、Pydantic、APScheduler 等（依赖见 `pyproject.toml`）。
- **包管理**：推荐 [uv](https://docs.astral.sh/uv/)。

## 仓库地图

| 路径 | 说明 |
| --- | --- |
| `app/` | 应用代码：`api/` 路由、`services/` 业务与调度、`core/` 配置与基础设施、`models/`、`utils/` |
| `app/main.py` | FastAPI 应用入口，`uvicorn app.main:app` |
| `tests/` | 单元测试与 API 测试 |
| `docs/` | 用户文档（VitePress），配图在 `docs/public/images/` |
| `templates/`、`static/` | Jinja 模板与静态资源 |
| `Dockerfile`、`entrypoint.sh` | 容器构建与启动 |
| `.github/workflows/` | CI：如 `lint.yml`、`ci-tests.yml`、Docker 相关工作流、`docs.yml` |

## 安装、构建与常用命令

在项目根目录执行：

```bash
uv sync --group dev
```

```bash
# 代码风格与静态检查（CI 中 lint 工作流使用 ruff format --check）
uv run ruff check .
uv run ruff format .

# 仅当修改了 Jinja 模板时
uv run djlint templates/ --reformat

# 单元测试与覆盖率（默认并行；调试单个测试可追加 -n 0 关闭并行）
uv run pytest tests/ --cov=app --cov-report=term
```

**仅当修改了 `pyproject.toml` 中的运行时依赖时**：在 `uv lock` 之后执行下面命令生成根目录 `requirements.txt` 并一并提交，避免与 README、用户文档里的 `pip install -r requirements.txt` 不同步。

```bash
uv export --format requirements.txt --no-dev -o requirements.txt
```

本地启动 Web 服务（等价于仓库内 `start.bat` / 镜像内 uvicorn 目标模块）：

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

更完整的说明（Fork、PR、Docker 集成测试路径等）见 [CONTRIBUTING.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/CONTRIBUTING.md)。

## 测试说明

- 行为或逻辑变更应**尽量附带或更新** `tests/` 下相关用例；难以覆盖时请在 PR 中说明，并优先用 Mock 等保持稳定。
- CI：`ci-tests` 工作流运行 `pytest tests/` 并上传覆盖率；`lint` 工作流负责 Ruff；模板由 djLint 单独检查。
- 若改动 **Dockerfile、entrypoint、镜像内权限或启动方式**，请关注 CONTRIBUTING 中提到的集成脚本 `tests/integration/test_docker_perms.sh` 及 Docker 相关 workflow。

## 新增配置项（强制三件套）

新增任何配置段或配置键时，**必须**同时完成以下三件事；漏掉任一项，`tests/test_config_schema.py::TestConfigCoverage` 会在 CI 失败。

1. **`config.example.ini`** —— 写入段与键，并用注释说明取值含义与默认值（这是用户对照修改的契约）。
2. **`docs/`** —— 在用户文档里出现该键名。绝大多数配置写在 [`docs/config/configuration.md`](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/config/configuration.md)；有独立页面的功能写进对应页面（如 `bangumi-archive.md` / `bangumi-replay.md` / `notification-configuration.md`）。**面向普通用户，避免技术术语**。
3. **配置页** —— 在 `app/core/config_schema.py` 注册 `SectionMeta`，并在 `templates/config/` 提供表单字段（`name="段名.键名"`，段名用下划线）。

做不到第 3 项时，**必须显式隐藏并说明原因**（不允许出现「文档不提、界面没有」的隐藏配置项）：

- 整段不做配置页 → `visible_in_ui=False` + `hidden_reason="在哪里配置"`（例如另有独立页面 / 弹窗 / 仅手改）。
- 段可见但个别键不做入口（自动生成的密钥、只读展示项、仅供排障的参数）→ 在 `SectionMeta.manual_keys` 里逐键写明原因。

其他约定：

- `SectionMeta.fields` 里登记的默认值必须与后端实际读取的兜底值一致（如 `arbiter.DEFAULT_*`），否则「界面显示的」和「实际生效的」会出现两条口径。
- 布尔字段按需选 `default_true`（未设置视为开）或 `loose_true`（兼容字符串 `'true'`），不要只靠注释说明。

## 代码风格与架构约定

- **风格**：以 [pyproject.toml](https://github.com/SanaeMio/Bangumi-syncer/blob/main/pyproject.toml) 中 **Ruff**、**djlint** 配置为准，勿在本文重复粘贴规则全文。
- **分层**：新 HTTP 接口放在 `app/api/`；复杂业务放在 `app/services/`（可参考现有 `sync_service`、`mapping_service` 及各媒体子包）。体量小的只读端点可参考 [`app/api/health.py`](https://github.com/SanaeMio/Bangumi-syncer/blob/main/app/api/health.py) 的组织方式。
- **文档**：配置项或面向用户的行为变更需同步更新 `docs/` 中对应 Markdown；图片放在 `docs/public/images/`，文内用根路径如 `![](/images/overview/xxx.png)`（见 CONTRIBUTING）。
- **协作**：与邻近文件保持一致的命名与注释习惯；避免无关大范围格式化或重命名。

## 安全与敏感信息

勿将 Bangumi Token、密码、私钥等**写入仓库**或提交到 Git。运行时密钥通过应用配置与环境管理；细节见在线文档与 CONTRIBUTING。

## PR 标题与标签约定

- PR 标题统一使用 Conventional Commits 风格：`<type>(<scope>): <简述>`，例如 `feat(trakt): 支持邮箱一键登录`、`fix(matching): 修正续作季号判定`、`docs(config): 补充配置说明`。
- `type` 仅使用以下之一，并在右侧选择对应的 PR 标签（`release-drafter` 按标签归类生成发布说明）：
  - `feat` → `feat`
  - `fix` → `bug`
  - `perf` → `perf`
  - `refactor` → `refactor`
  - `docs` → `docs`
  - `chore` → `chore`
- `scope` 可选，写受影响的模块名（小写，如 `trakt`、`matching`、`ui`、`config`）；跨模块或难以归类时可省略。
- 破坏性变更在 `type` 后加 `!`（如 `feat(sync)!: ...`），并在 PR 描述中说明影响与迁移方式。

## PR 与提交前自检

推送或打开 PR 前建议至少执行上文 **Ruff + pytest**（若改模板则加 **djlint**）。**若改运行时依赖**，在 `uv lock` 后按上文单独一节执行 **`uv export` 并提交 `requirements.txt`**。单个 PR 尽量聚焦单一目的，便于审查与回滚。

# 贡献指南

感谢参与 Bangumi-syncer 开发。无论报告问题、完善文档还是提交代码，都欢迎按本指南协作。

## 参与方式

- **报告缺陷或需求**：在 [Issues](https://github.com/SanaeMio/Bangumi-syncer/issues) 新建条目，尽量提供运行环境（系统、Python 或 Docker）、复现步骤与期望行为。
- **提交代码**：Fork 本仓库，在特性分支完成修改后发起 [Pull Request](https://github.com/SanaeMio/Bangumi-syncer/pulls)；若关联 Issue，在描述中写明（如 `Closes #123`）。
- **保持聚焦**：单个 PR 尽量只解决一类问题，避免无关大范围格式化或重命名；与同目录邻近文件保持一致风格。

## 开发环境

需要 **Python ≥ 3.10** 与 [uv](https://docs.astral.sh/uv/)；预览用户文档另需 **Node.js ≥ 20**。在仓库根目录执行：

```bash
uv sync --group dev
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --no-access-log
```

**运行时依赖变更**：修改 `pyproject.toml` 的 `[project].dependencies` 后，执行 `uv lock` 并同步导出根目录 `requirements.txt` 一并提交（供 `pip install -r requirements.txt` 安装路径使用）：

```bash
uv lock
uv export --format requirements.txt --no-dev -o requirements.txt
```

仅修改 `[dependency-groups].dev` 时**不需要**更新 `requirements.txt`。

## 测试与提交前自检

**行为或逻辑变更请在同一 PR 内附带或更新 `tests/` 下的相关用例**；若受外部依赖限制难以完整覆盖，请在 PR 中说明原因，并用 Mock / 桩对象补齐最小可稳定运行的测试。

提交或推送前执行（与 CI 对齐）：

```bash
uv run ruff check .                          # 静态检查（CI 同款）
uv run ruff format .                         # 格式化（CI 执行 --check）
uv run djlint templates/ --reformat          # 仅改动 Jinja 模板时
uv run pytest tests/ --cov=app --cov-report=term   # 单元测试与覆盖率（默认并行）
```

说明：

- `pyproject.toml` 默认开启 `-n auto --dist=loadscope -m 'not e2e'`；调试单用例可追加 `-n 0`，查看实时日志可加 `--log-cli-level=INFO`。
- 若改动 `Dockerfile`、`entrypoint.sh`、镜像权限或启动方式，请在本地构建镜像并运行 `tests/integration/test_docker_perms.sh <image>`（CI 亦会按路径触发）。
- 若改动配置项（段名或键名），必须同时更新 `config.example.ini`、`docs/` 与配置页注册表，规则见 [AGENTS.md](https://github.com/SanaeMio/Bangumi-syncer/blob/main/AGENTS.md)「新增配置项」。

### 本地 Git Hooks（推荐）

仓库内置 `.githooks/pre-commit` 与 `.githooks/pre-push`：

- `pre-commit`：`pyproject.toml` 暂存变更时自动执行 `uv lock` + `uv export`；随后执行 `ruff check .`、`ruff format .`、`djlint templates/ --reformat`，并重新暂存原本就在暂存区内的文件。
- `pre-push`：推送前执行一次全量并行单元测试（`-m 'not slow and not e2e'`，并行度上限 4），失败则阻止推送。

安装方式（任选其一，仅需执行一次）：

```bash
git config core.hooksPath .githooks     # 跨平台
bash .githooks/install.sh               # Linux / macOS / Git for Windows
.githooks\install.bat                   # Windows CMD / PowerShell
```

定向加速推送测试可用 `PREPUSH_TEST_ARGS`（例如 `PREPUSH_TEST_ARGS="-x tests/services" git push`）；紧急情况可用 `--no-verify` 跳过并在提交说明或 PR 中注明原因，CI 仍会执行完整检查。

## 用户文档（VitePress）

用户文档与开发文档位于根目录 `docs/`，**务必在仓库根目录运行 npm 命令**（不要 `cd docs`）：

```bash
npm install          # 首次安装
npm run docs:dev     # 本地热预览
npm run docs:build   # 生产构建（与 CI 一致）
```

- `predocs:dev` / `predocs:build` 会自动运行 `scripts/sync-dev-docs.mjs`，将根目录 `CONTRIBUTING.md` 同步到 `docs/development/_includes/` 供 `@include` 引用。
- 配图放在 `docs/public/images/`，Markdown 内使用根路径引用（如 `![](/images/overview/xxx.png)`）。
- 合并到 `main` 后，`.github/workflows/docs.yml` 自动构建并部署至 [GitHub Pages](https://sanaemio.github.io/Bangumi-syncer/)。

## PR 标题与标签约定

PR 标题统一采用 Conventional Commits 格式：`<type>(<scope>): <中文简述>`（如 `feat(trakt): 支持邮箱一键登录`、`fix(matching): 修正续作季号判定`、`docs(config): 补充配置说明`）。

`type` 仅允许以下取值，并在 PR 右侧贴上对应标签（供 `release-drafter` 生成发布说明）：

| `type` | PR 标签 | 说明 |
| --- | --- | --- |
| `feat` | `feat` | 新功能 |
| `fix` | `bug` | 缺陷修复 |
| `perf` | `perf` | 性能优化 |
| `refactor` | `refactor` | 重构 |
| `docs` | `docs` | 文档更新 |
| `chore` | `chore` | 构建 / 依赖 / 杂项 |

- `scope` 可选，填写受影响的小写模块名（如 `trakt`、`matching`、`ui`、`config`）；跨模块可省略。
- 仅改动**单个插件**时，scope 写成 `plugin/<插件名>`（如 `fix(plugin/feiniu): 修复时间戳解析`），并额外贴上 `plugin` 标签，以便发布草稿归入「🧩 插件更新」。改插件宿主框架时用 `plugins`（如 `feat(plugins): 支持社区插件回滚`）。
- 若 PR 只改某个内置插件的功能或修复，请同步递增对应 `app/plugins/builtin/<name>/plugin.json` 的 `version`。
- 破坏性变更在 `type` 后加 `!`（如 `feat(sync)!: ...`），并在 PR 描述中说明影响与迁移方式。

## 安全与敏感信息

切勿将 Bangumi Token、密码、私钥或 `config.ini` 提交到仓库。运行时密钥通过应用配置、数据库或环境变量管理。

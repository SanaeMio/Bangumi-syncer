---
title: 🔌 MCP Server（内置模块）
order: 10
---

# 🔌 MCP Server（内置模块）

内置 MCP Server 通过 Streamable HTTP 让 AI 客户端读写 Bangumi-syncer（BS）配置与查询日志。它随 BS 单进程启动，依赖（`fastmcp>=4.0.3` 等）统一声明在根 `pyproject.toml`。

> 用户接入指南见 [MCP 配置文档](/config/mcp)。

## 模块结构与挂载

```text
app/mcp/
├── server.py     # FastMCP 工厂（唯一装配入口 create_mcp_server / create_mcp_app）与单例 mcp_app
├── provider.py   # BangumiOAuthProvider（OAuth 2.1 AS、DCR、CIMD、内存状态管理）
├── keys.py       # RSAKeyManager（2048 位 RSA 密钥生成/加载/权限收紧、RS256 签名验签）
├── consent.py    # /consent 授权页 GET/POST 处理器（会话校验、CSRF 校验、redirect_uri 合并）
└── tools.py      # 5 个工具：get_logs / get_current_config / update_config / list_plugin_tools / call_plugin_tool
```

`app/main.py` 使用 `app.mount("/", mcp_app)` 将 MCP 作为**独立 ASGI 子应用**挂载在所有具体路由之后（保留 `/.well-known/*`、`/authorize`、`/token`、`/consent`、`/mcp` 根路径），并配合：

- `combine_lifespans(lifespan, mcp_app.lifespan)`：外层不会自动启动子应用 lifespan。
- `mcp_app.add_exception_handler(404, _mcp_json_404)`：子应用 404 不经过外层处理器。
- `/consent` 必须在 `http_app()` 之前通过 `custom_route()` 注册，故所有调用方与测试须经 `create_mcp_server()` / `create_mcp_app()` 装配。

::: warning 单进程限制（全内存状态）
`BangumiOAuthProvider` 的 `_clients`、`_pending_auths`、`_auth_codes`、`_refresh_tokens`、`_revoked_tokens` 全部保存在**进程内存**中。**仅支持单进程运行**（勿使用 `--workers N` / gunicorn 多 worker），否则授权码、Refresh Token 与吊销状态会在进程间不一致。重启会清空上述状态；若已持久化 RSA 密钥，已签发 Access Token 在 1 小时有效期内仍可通过无状态 RS256 验签（**已吊销的 Access Token 在重启后会恢复有效直至自然过期**）。
:::

---

## OAuth 授权流程与内存状态

```text
① 客户端身份
   ├─ DCR（RFC 7591）：POST /register（未认证可达）→ _clients（上限 MAX_CLIENTS=1000）
   └─ CIMD：client_id 为 HTTPS URL，无注册表，每次拉取文档并校验 redirect_uri（无状态）

② GET /authorize → 校验 client / redirect_uri → 写入 _pending_auths → 302 /consent?request_token=...
③ GET/POST /consent（app/mcp/consent.py）
   ├─ auth.enabled=true 时校验 BS session_token Cookie，未登录则 302 /login?next=<urlencode(/consent?...)>
   ├─ auth.enabled=false 时直接使用配置的 auth_username
   └─ POST Allow 校验一次性 CSRF token → 签发 _auth_codes → 302 回 redirect_uri（保留原有 query）
④ POST /token（authorization_code + PKCE）→ 签发 RS256 JWT Access Token（1h）+ Refresh Token（30d）
⑤ POST /token（refresh_token）→ 轮换 Refresh Token（滑动窗口重置过期时间）
⑥ POST /revoke → access token 记入 _revoked_tokens[jti]=exp；refresh token 从 _refresh_tokens 删除
```

| 状态表 | TTL / 上限 | 清理方式 |
| --- | --- | --- |
| `_clients` | `MAX_CLIENTS = 1000` | 仅重启清空 |
| `_pending_auths` | `PENDING_AUTH_TTL = 600s` | 消费即删 + 惰性 sweep |
| `_auth_codes` | `AUTH_CODE_TTL = 300s` | 一次性兑换即删 + 惰性 sweep |
| `_refresh_tokens` | `REFRESH_TOKEN_TTL = 2592000s`（30 天，`MCP_REFRESH_TOKEN_TTL` 可覆写） | 轮换 + 惰性 sweep |
| `_revoked_tokens` | 跟随对应 JWT 的 `exp` | 过期后惰性 sweep（避免删早导致复活） |

`_cleanup_expired_state()` 在 `authorize`、`get_consent_context`、`handle_consent_allow`、`exchange_authorization_code`、`exchange_refresh_token`、`revoke_token` 中惰性执行。

### DCR 与 CIMD 边界

- **注册 ≠ 授权**：即使 `/register` 未认证可达，仍须通过 BS 登录会话与 consent 页人工点击 Allow。
- **元数据声明**：`BangumiOAuthProvider.get_routes()` 重写 `/.well-known/oauth-authorization-server`，注入 `client_id_metadata_document_supported = True`。
- **redirect_uri 校验**：CIMD 走 `CIMDFetcher.validate_redirect_uri()`；DCR 走组件级精确匹配 `_matches_redirect_uri()`（按 RFC 8252 §7.3 仅 loopback 主机允许动态端口）。
- **关闭 DCR**：当前无配置开关。`_create_provider()` 未显式传入 `client_registration_options` / `revocation_options` / `required_scopes`，均回退到 `BangumiOAuthProvider.__init__` 默认值：`ClientRegistrationOptions(enabled=True, valid_scopes=["read", "write"])`、`RevocationOptions(enabled=True)`、`required_scopes=["read"]`。如需关闭 DCR，须在构造时显式传 `ClientRegistrationOptions(enabled=False)`。

---

## Scope 模型（三层区分，勿混用）

| 概念 | 字段 / 常量 | 当前值 | 作用 |
| --- | --- | --- | --- |
| 校验允许集 | `_ALLOWED_SCOPES` / `valid_scopes` / CIMD `default_scope` | `read write` | SDK `validate_scope()` 据此判定客户端请求的 scope 是否合法；**CIMD 的 `default_scope="read write"` 仅作允许集，不是发放默认值** |
| 发放默认值 | `_default_scopes` | `["read"]` | 客户端**未显式请求 scope** 时实际发放的值：`authorize()` 的 `params.scopes or self._default_scopes` 与 DCR `register_client()` 空 scope 回填均为 `read` |
| 传输层准入底线 | `required_scopes` | `["read"]` | FastMCP `RequireAuthMiddleware` 校验 `/mcp` 请求的 access token；**仅含 `write` 不含 `read` 的 token 返回 403 `insufficient_scope`** |

工具侧 `_require_read_scope()` 与 `update_config` 的 `write` 校验作为纵深防御保留。JWT claims 固定含 `sub`、`scope`、`iss`（解析后的 `base_url`）、`aud`（`"bangumi-syncer"`）、`iat`、`exp`（`+3600s`）、`jti`（由 `RSAKeyManager.sign_jwt` 自动补齐）以及可选 `resource` / `client_id`。

---

## RSA 密钥管理（`app/mcp/keys.py`）

- 默认路径相对工作目录：`data/mcp_private.pem` 与 `data/mcp_public.pem`（Docker 内为 `/app/data/`）。可通过 `MCP_RSA_PRIVATE_KEY` / `MCP_RSA_PUBLIC_KEY` 覆盖。
- `load_or_generate()` 仅在私钥缺失时重新生成 2048 位密钥对；公钥缺失会从私钥重新派生，不影响已签发 JWT。
- 私钥落盘为明文 PKCS#8，POSIX 下强制校验并收紧为 `0o600`；Windows 下仅执行 chmod 不做位校验（由目录 ACL 隔离）。
- **容器部署务必挂载 `/app/data`** 以持久化密钥，避免容器重建使所有客户端 token 失效。

---

## MCP 工具与写入策略（`app/mcp/tools.py`）

所有工具直接调用同进程业务层，返回 `{"status": "success", "data": ...}`，失败抛 `ToolError`：

| 工具 | 所需 Scope | 参数与行为 |
| --- | --- | --- |
| `get_logs` | `read` | `level`（`DEBUG`/`INFO`/`WARNING`/`ERROR`）、`search`、`limit`（1–10000，默认 50）、`since`/`until`（ISO 时间）；异常堆栈续行随主条目保留 |
| `get_current_config` | `read` | 无参数；敏感字段（含额外屏蔽的 `auth.password` / `auth.secret_key`）掩码为 `***` |
| `update_config` | `read` + `write` | `section`（下划线自动归一化为连字符；多实例段须带合法实例后缀）、`key`（禁止包含连字符 `-`）、`value`；若写入此前不存在的新键，返回结果会附加 `notice` 提示复核 |

`update_config` 写入边界（判据：改完用户能否自行恢复）：

- **禁改**：`auth.enabled`、`auth.secret_key`、`auth.password`。
- **只读段**：`[bangumi]`（Web 无写入口，写入会在下次启动被迁移为数据库账号并清除 INI 段）。
- **放行 + `notice`**：`auth.username`、`auth.max_login_attempts`、`auth.lockout_duration`、`auth.webhook_auth_enabled`、`trakt.client_secret`、`bangumi-oauth.client_secret`。
- **其余开放**：等同 Web 配置页能力。

---

## 环境变量与不可配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MCP_BASE_URL` | `http://localhost:8000` | OAuth `issuer` 与 metadata 公共 URL。优先级：`create_mcp_server(base_url=...)` > `MCP_BASE_URL` > `dev.mcp_base_url` > 默认值 |
| `MCP_RSA_PRIVATE_KEY` | `data/mcp_private.pem` | RSA 私钥路径 |
| `MCP_RSA_PUBLIC_KEY` | `data/mcp_public.pem` | RSA 公钥路径 |
| `MCP_REFRESH_TOKEN_TTL` | `2592000`（30 天） | Refresh Token 有效期（秒，滑动窗口） |

`MCP_BASE_URL`、`dev.mcp_base_url`、`auth.enabled`、`auth_username`、`MCP_REFRESH_TOKEN_TTL` 与 `MCP_RSA_*_KEY`（`MCP_RSA_PRIVATE_KEY` / `MCP_RSA_PUBLIC_KEY`）均在启动或模块导入创建 `mcp_app` 单例时读取一次，修改后**需重启 BS**。`audience="bangumi-syncer"` 与 Access Token 有效期 `3600` 秒当前在 `server.py::_create_provider` 硬编码。

## 相关测试

运行：`uv run pytest tests/test_mcp_*.py tests/test_main_mcp.py -v`（另受 `tests/test_skill_md_mcp_address_check.py` 保护 `skills/bangumi-syncer/SKILL.md`）。

- `test_mcp_tools.py`：工具参数、掩码与禁写策略
- `test_mcp_auth.py` / `test_mcp_cimd_real.py`：OAuth、consent、DCR/CIMD 流程
- `test_mcp_embed.py` / `test_main_mcp.py`：子应用挂载、401/JSON 404、`required_scopes` 403
- `test_mcp_assembly.py` / `test_mcp_key_paths.py` / `test_mcp_integration.py`：装配唯一性、密钥路径与权限、端到端授权调用

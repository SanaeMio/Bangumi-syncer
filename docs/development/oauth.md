---
title: 🔐 OAuth 集成
order: 6
---

# 🔐 OAuth 集成

`app/services/oauth/` 是通用 OAuth 2.0 抽象层，Bangumi 与 Trakt 共用同一套授权 URL 构建、令牌交换、刷新与 CSRF `state` 管理逻辑。

> 若需要维护 Trakt 非会员「邮箱 + 验证码一键登录」链路（复用官方静态 `client_id` 与 PKCE），另见 [Trakt 邮箱登录协议](./trakt-login-protocol)。

## 技术栈

- **协议**：OAuth 2.0 Authorization Code Flow（可选 PKCE S256）
- **HTTP 客户端**：`httpx`（同步，30s 超时）
- **`state` 存储**：SQLite `oauth_states` 表（带 TTL、原子消费）
- **回调策略**：动态 `redirect_uri`（发起时绑定到 `state` 落库，回调时校验一致）

---

## OAuthProvider 注册表

`app/services/oauth/provider.py` 定义 `OAuthProvider` dataclass，`app/services/oauth/providers.py` 登记内置提供方：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | `str` | 提供方标识（如 `"bangumi"`、`"trakt"`） |
| `authorize_url` / `token_url` | `str` | 授权与令牌端点 |
| `redirect_path` | `str` | 回调路径 |
| `scopes` | `list[str]` | OAuth scopes |
| `extra_auth_params` | `dict` | 额外授权参数 |
| `get_credentials` | `Callable[[], tuple[str, str]]` | 延迟导入返回 `(client_id, client_secret)`（PKCE 公开客户端可为空） |
| `get_redirect_uri` | `Callable[[], str]` | 延迟导入返回默认回调地址 |
| `use_pkce` | `bool` | 是否启用 PKCE（RFC 7636 S256），默认 `False`；Trakt 已设为 `True` |
| `token_content_type` | `str` | 令牌请求体格式：`"form"`（默认）或 `"json"`（Trakt 使用 `"json"`） |

## OAuthService 通用能力

`app/services/oauth/service.py` 提供无状态服务（`get_oauth_service()`）：`create_state`、`consume_state`、`build_authorize_url`、`exchange_code`、`refresh_token`。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `OAUTH_STATE_TTL` | `600` 秒 | `state` 有效期 |
| 刷新提前量 | `3600` 秒 | 距过期不足 1 小时触发刷新（实现在 `app/services/bangumi/auth.py`） |
| HTTP 超时 | `30.0` 秒 | 令牌交换与刷新超时 |

::: tip `state` 原子消费
`consume_state` 依赖 `delete_oauth_state` 的 `rowcount` 判定是否首次消费成功，避免并发下 `SELECT-then-DELETE` 双重消费绕过 CSRF 防护。
:::

## 接入新 OAuth 提供方

1. **登记提供方**：在 `app/services/oauth/providers.py` 定义 `OAuthProvider` 并在 `__init__.py` 注册（使用延迟导入回调避免循环依赖）。
2. **实现账号 auth 服务**：参考 `app/services/bangumi/auth.py`，完成凭证解析、令牌落库、用户信息补全与 per-account 锁 + double-check 并发刷新。
3. **注册 API 路由**：参考 `app/api/bangumi_oauth.py` 提供 `/start`、`/callback`、`/close`、`/disconnect`；`/start` 须校验 `redirect_uri` 白名单（必须匹配预期回调路径）。

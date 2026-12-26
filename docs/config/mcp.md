---
title: 🔌 MCP 接入
order: 40
---

# 🔌 MCP 接入

Bangumi-syncer（BS）内置 MCP 服务，AI 助手可以通过它直接查看运行日志、读取和修改配置，无需打开 Web 管理页。

::: tip 能做什么
- 查看、搜索运行日志，定位同步失败原因
- 查看当前配置（令牌、密码等敏感字段自动脱敏）
- 修改常见配置项并即时生效（如同步阈值、媒体源开关）
:::

## 快速接入：让 AI 助手自己完成

如果你的 AI 助手支持技能（Skill），把下面这段话发给它：

```
请从 GitHub 仓库 SanaeMio/Bangumi-syncer 的 skills/bangumi-syncer/ 目录安装 bangumi-syncer 技能：
下载 SKILL.md 到你自己平台的技能目录（个人级或项目级），安装后加载该技能，
并按它的引导帮我接入和配置 Bangumi-syncer。
```

不支持技能的助手也可以手动接入：将 `http://<你的 BS 地址>:8000/mcp` 注册为远程 MCP 服务（Streamable HTTP）。OAuth 会自动发现，无需静态 Token。

## 授权与权限

- 首次连接会跳转到 BS 授权页（未登录时会先跳转登录，完成后自动回到授权页），确认后发放令牌并自动续期。
- **默认只授予只读权限**；需要 AI 修改配置时，请授予 `read write` 权限。不能只授予 `write`，否则会被拒绝访问。
- 停止授权或切换账号：在 AI 助手中清除该服务的认证后重新连接。
- BS 重启会清空已登记客户端（客户端需重新授权）；已签发的 Access Token 在有效期内仍可使用。

## 常见客户端接入

接入前请确保 `mcp_base_url` 与客户端实际访问的地址**逐字一致**（反向代理、局域网或域名访问场景尤其要注意）。

::: warning localhost 与 127.0.0.1 不能混用
如果 BS 的 `mcp_base_url` 为 `http://localhost:8000`，而客户端填写 `http://127.0.0.1:8000/mcp`，授权校验会直接失败。请保证两边完全一致，或把 BS 的 `mcp_base_url` 改为客户端实际使用的地址。
:::

| 客户端 | 接入方式 | 注意事项 |
| --- | --- | --- |
| Claude Code | CIMD（自动读取客户端元信息） | BS 需能出网访问 `https://claude.ai` |
| OpenCode | DCR（动态注册客户端） | 无需 BS 出网 |

### Claude Code

1. 登记 MCP 服务（加 `--scope user` 可全局生效）：
   ```bash
   claude mcp add --transport http bangumi-syncer http://<你的 BS 地址>:8000/mcp
   ```
2. 在终端运行 `claude mcp login bangumi-syncer`（或在交互界面执行 `/mcp` → 选中服务 → Authenticate），在浏览器完成登录与授权。
3. 运行 `claude mcp list`，显示 `✔ Connected` 即接入成功。

要点：

- BS 需要能访问 `https://claude.ai` 读取客户端文档；如果所在网络将该域名解析到保留网段/假 IP，会被安全防护拦截，请改用真实 DNS 或配置 hosts。
- 如需让 Claude 修改配置，请在授权请求中同时包含 `read write`。

### OpenCode

在 `opencode.json`（v1.x 格式）中添加远程服务：

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "bangumi-syncer": {
      "type": "remote",
      "url": "http://<你的 BS 地址>:8000/mcp",
      "oauth": { "scope": "read write" }
    }
  }
}
```

- `oauth` 填对象或 `false`（不要写 `"oauth": true`）；仅需只读时可省略 `scope`。
- 触发授权与验证：
  ```bash
  opencode mcp auth bangumi-syncer
  opencode mcp list   # 期望 ✓ connected (OAuth)
  ```
- v2 配置格式改为 `"mcp": { "servers": { "<name>": { ... } } }`，也可用 `opencode mcp add bangumi-syncer --url http://<你的 BS 地址>:8000/mcp` 生成骨架，但需手动补上 `"oauth": { "scope": "read write" }` 才能获得写权限。
- BS 重启后需重新执行 `opencode mcp auth`。

## 服务地址与环境变量

MCP 服务随 BS 主进程启动，相关变量通过启动环境传入（Docker 使用 `environment`）：

| 配置 / 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MCP_BASE_URL` / `mcp_base_url` | `http://localhost:8000` | 对外可达地址（含协议和端口，不含子路径），用于生成授权发现端点 |
| `MCP_RSA_PRIVATE_KEY` | `data/mcp_private.pem` | 签名私钥路径；Docker 务必挂载 `data/`，否则重建容器后旧令牌失效 |
| `MCP_RSA_PUBLIC_KEY` | `data/mcp_public.pem` | 签名公钥路径，与私钥成对持久化 |
| `MCP_REFRESH_TOKEN_TTL` | `2592000`（30 天） | Refresh Token 滑动有效期（秒） |

::: tip 在网页界面设置 MCP 地址
不想改环境变量时，可打开 **「配置管理」→ 开启右上角「显示高级设置」→「网络配置」→「MCP」**，填入 **MCP 服务公共 URL**（支持点 **「一键填入」** 直接填当前访问地址）。

优先级：`MCP_BASE_URL` 环境变量 > 配置文件 `[dev] mcp_base_url` > `http://localhost:8000`。修改 `mcp_base_url` 或 `auth.enabled` 后**需要重启 BS 才会生效**。
:::

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 授权页先跳到 BS 登录页 | 正常流程，登录后会自动回到授权页 |
| 提示「权限不足」 | 重新授权，并勾选或请求包含读写权限（`read write`） |
| 提示 `insufficient_scope` | 令牌缺少 `read` 权限，重新授权并包含只读权限 |
| 连接失败 | 检查地址与端口（默认 8000）是否可达，以及 `mcp_base_url` 是否与客户端填写一致 |
| 怀疑出现陌生客户端 | 重启 BS 即可清空已登记的客户端 |

## 安全建议

- 不要把 BS 端口直接暴露到公网；外网访问请走 VPN 或反向代理 + HTTPS。
- AI 助手无法修改 `auth.enabled`、`auth.secret_key`、`auth.password` 这三项登录核心配置；读取配置时敏感字段会自动脱敏。
- 更多协议原理与实现细节（DCR / CIMD、权限模型、单进程限制）见 [开发文档：MCP Server](/development/mcp)。

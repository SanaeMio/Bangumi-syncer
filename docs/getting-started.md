---
title: ⚡ 快速上手
order: 5
---

# ⚡ 快速上手

4 步跑通「看完一集 → 自动打格子」。

## 第 1 步：部署启动

按你的环境选一种方式启动，详细参数见 [安装指南](/quick-start/)：

- **Docker**（推荐）：见 [Docker 部署](/quick-start/docker)
- **群晖 NAS**：见 [群晖 NAS 部署](/quick-start/synology)
- **Windows**：下载解压并双击 `start.bat`，见 [Windows 部署](/quick-start/windows)

启动后打开 `http://主机IP:8000`。首次登录用户名和密码均为 `admin`，登录后请立刻在 **「配置管理」→「安全配置」** 修改。

## 第 2 步：连接 Bangumi 账号

进入 **「配置管理」→「账号配置」**：

1. 点击右上角 **「OAuth 授权」**（应用凭证已内置，开箱即用），在 Bangumi 页面登录并授权，程序会自动填好用户名、昵称和令牌并定期续期。
2. 如果无法使用 OAuth，也可点击 **「手动添加」**，自行填写 Bangumi 用户名（个人主页 `https://bgm.tv/user/xxx` 末尾的 `xxx`）和 [访问令牌](https://next.bgm.tv/demo/access-token)。

::: warning 务必填写「媒体服务器用户名」
**无论是 OAuth 授权还是手动添加，都必须填写「媒体服务器用户名」**，否则程序不知道哪位用户的观看记录该同步到这个 Bangumi 账号。多个用户名用英文逗号分隔。

- Plex / Emby / Jellyfin / 飞牛：填写对应平台的登录用户名。
- fongmi：填写设备名（可在「调试工具」→「fongmi」扫描或日志中查看）。
- Trakt：授权或邮箱登录后会自动追加当前 Web 登录用户名。
:::

::: tip 找不到部分功能卡片？
「配置管理」页面右上角有 **「显示高级设置」** 开关，**默认关闭**，只展示常用配置。需要使用飞牛影视、fongmi 局域网同步、离线数据库、自动补发、AI 追番总结、LLM 配置、屏蔽关键词、匹配裁决层或 Webhook 认证密钥时，打开该开关即可。
:::

## 第 3 步：接入媒体库

按你使用的播放端打开对应指南：

| 播放端 | 文档 | 默认 Webhook 地址 |
| --- | --- | --- |
| Plex（Tautulli） | [文档](/usage/tautulli) | `http://主机IP:8000/Custom` |
| Plex Pass 原生 | [文档](/usage/plex-webhooks) | `http://主机IP:8000/Plex` |
| Emby | [文档](/usage/emby) | `http://主机IP:8000/Emby` |
| Jellyfin | [文档](/usage/jellyfin) | `http://主机IP:8000/Jellyfin` |
| 自定义 Webhook | [文档](/usage/custom-webhook) | `http://主机IP:8000/Custom` |
| Trakt / 飞牛 / fongmi | [Trakt](/usage/trakt) · [飞牛](/usage/feiniu) · [fongmi](/usage/fongmi) | 无需 Webhook，定时拉取 |

如果开启了 **「启用Webhook认证」**（位于 **「配置管理」→ 开启「显示高级设置」→「安全配置」**），请在上方 Webhook 地址末尾拼上密钥，如 `/Plex/{webhook_key}`。完整说明见 [接入使用总览](/usage/#webhook-认证密钥路径)。

## 第 4 步：查看同步结果

1. 在媒体库里播完一集番剧（或手动标记为已看）。
2. 打开侧栏 **「同步记录」**，查看是否匹配并同步成功；点击记录可查看完整匹配步骤。
3. 前往 [Bangumi](https://bgm.tv/) 个人主页确认格子已打上。

::: tip 标题对不上或想降低 API 依赖？
- 匹配失败的相近结果会出现在 **「候选确认」**，点确认即可补发；也可在 **「映射管理」** 手动绑定条目 ID，详见 [自定义映射](/mapping/)。
- 想减少对 Bangumi API 的请求并提高匹配率，可在打开「显示高级设置」后启用 [离线数据库](/config/bangumi-archive)。
:::

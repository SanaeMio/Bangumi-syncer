---
title: 📖 简介
order: 1
---

# 简介

![Banner](/images/branding/banner.png)

Bangumi-syncer 是一款把常见媒体库与 [Bangumi（番组计划）](https://bgm.tv/) 连接在一起的轻量级工具。

你在 Plex、Emby、Jellyfin、Trakt、飞牛、fongmi 等媒体库里照常看番，看完一集后就会自动调用 [Bangumi API](https://bangumi.github.io/api/) 打格子，省去打开网站手动记录的麻烦。

![同步流程图](/images/overview/sync-demo.svg)

![Web 管理界面 - 数据看板（浅色模式）](/images/overview/screenshot.png)

![Web 管理界面 - 数据看板（深色模式）](/images/overview/screenshot-dark.png)

## 核心能力

### ✅ 看完即同步

在 Plex、Emby、Jellyfin 等媒体库里标记看完后，自动调用 Bangumi 官方 API 更新进度。内置 Bangumi OAuth 授权，连接账号开箱即用。

### 🔌 主流媒体栈都能接

- **Plex**：[Tautulli](/usage/tautulli)、[官方 Webhooks](/usage/plex-webhooks)
- [Emby](/usage/emby)、[Jellyfin](/usage/jellyfin)、[自定义 Webhook](/usage/custom-webhook)
- [Trakt 定时同步](/usage/trakt)（支持邮箱验证码一键登录）
- [飞牛定时同步](/usage/feiniu)、[fongmi 局域网同步](/usage/fongmi)

### 🧠 智能匹配与可追溯记录

自动处理多季度、分割放送与别名差异；对不上时可在「映射管理」手动指定条目 ID，详见 [自定义映射](/mapping/)。

- **同步记录**：每条记录都保留完整匹配过程、阶段耗时和多账号同步结果，方便排查问题。
- **候选确认**：相似度不够或存在相近结果时，候选会进入「候选确认」页，点确认即可自动补发同步；忽略后自动加入屏蔽列表，避免反复误标。

### 🌐 全新 Web 管理界面

- **数据看板**：汇总总同步次数、今日同步、成功率、失败次数、最近同步时间线、时间胶囊热力图与最近 7 天趋势；点击右上角 **「自定义」** 可自由显隐、拖拽和调整卡片尺寸（包括按需开启「调度器状态」「我在追的放送」及 LLM 用量统计卡片）。
- **个性化外观**：支持明暗模式切换，以及 **7 种主题色**（班娘粉、LCL 橘、樱木红、早苗绿、初音绿、天依蓝、罗兰紫）。
- **收件箱**：右上角统一查看项目公告与站内通知。
- **在线升级**：非 Docker 部署可在「数据看板」右上角 **「应用版本」** 弹窗中一键升级并重启。
- **配置管理**：自动保存、热重载生效；右上角 **「显示高级设置」** 默认关闭，让常用界面更清爽。

### 👥 多用户同步

按「媒体服务器用户名」自动将观看记录路由到对应的 Bangumi 账号。无需手动切换模式，添加一个账号即单人使用，添加多个账号即自动进入多用户分流。

### 🔔 安全与多渠道通知

- 支持 Web 登录、会话超时、登录失败锁定、HTTPS 安全 Cookie 与 Webhook 认证密钥。
- 内置 **Webhook、邮件、企业微信、钉钉** 四类通知渠道与站内信，按事件规则订阅，详见 [通知系统配置](/config/notification-configuration)。

## v4.0.0 新亮点

- **离线数据库与自动补发**：下载本地快照（[离线数据库](/config/bangumi-archive)）降低 API 依赖并提升命中率；Bangumi 暂时不可达时自动入队（[待同步队列](/config/bangumi-replay)），恢复后立即补发。两者互不依赖，可各自启停。
- **我在追的放送 & 今日放送提醒**：启用离线数据库后，可在 **数据看板 → 自定义** 中开启 **「我在追的放送」** 卡片查看未来 30 天日程，也可开启「今日放送提醒」定时推送。
- **LLM 匹配增强与运行观测**：接入兼容 OpenAI / Anthropic 的 LLM 后，匹配失败时自动提供候选建议（详见 [配置说明 - LLM 匹配增强](/config/configuration#同步配置)）；可在侧栏 **「运行观测」** 查看调用耗时、Token 与执行轨迹。
- **AI 追番总结与记忆**：创建每日 / 每周 / 每月 / 每季 / 年度总结任务，并支持跨次记忆与同剧关联回忆，详见 [AI 追番总结 · 记忆功能](/config/summary-memory)。
- **MCP 接入**：内置 MCP 服务，让支持 MCP 的 AI 助手直接查日志、排查失败和调整配置，详见 [MCP 接入](/config/mcp)。
- **还原点迁移**：在「配置管理」右上角点击 **「导出还原点 / 导入还原点」**，整包迁移配置、账号、映射、同步记录与浏览器偏好，详见 [配置说明](/config/configuration)。
- **GitHub 镜像与 ECH**：网络配置支持自定义 GitHub 镜像（检查更新/下载更顺畅）以及 ECH 加密访问（进阶可参考 [自建 ECH DoH](/config/self-hosted-doh)）。

## 接下来

- 立刻跑起来：[⚡ 快速上手](/getting-started)
- 选择部署方式：[🚀 安装指南](/quick-start/)
- 接入媒体库：[🔌 接入使用](/usage/)
- 了解全部选项：[⚙️ 配置说明](/config/)
- 标题对不上：[🔀 自定义映射](/mapping/)
- 遇到问题：[🔧 常见同步失败原因](/troubleshooting)
- 查看更新：[📝 更新日志](/changelog)
- 参与开发：[🛠️ 开发文档](/development/)

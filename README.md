<div align="center">

![Bangumi-syncer Mascot](docs/public/images/branding/banner.png)

<p align="center">
<strong>自在追番，同步随心</strong>
</p>

[用户文档](https://sanaemio.github.io/Bangumi-syncer) | [快速上手](https://sanaemio.github.io/Bangumi-syncer/getting-started) | [Docker 部署](https://sanaemio.github.io/Bangumi-syncer/quick-start/docker) | [参与开发](https://sanaemio.github.io/Bangumi-syncer/development/contributing)

[![release](https://img.shields.io/github/v/release/SanaeMio/Bangumi-syncer)](https://github.com/SanaeMio/Bangumi-syncer/releases)
[![python](https://img.shields.io/badge/python-3.10+-3776AB)](https://www.python.org/downloads/)
[![docker pulls](https://img.shields.io/docker/pulls/sanaemio/bangumi-syncer)](https://hub.docker.com/r/sanaemio/bangumi-syncer)
[![codecov](https://img.shields.io/codecov/c/github/SanaeMio/Bangumi-syncer)](https://codecov.io/gh/SanaeMio/Bangumi-syncer)
[![license](https://img.shields.io/github/license/SanaeMio/Bangumi-syncer)](https://github.com/SanaeMio/Bangumi-syncer/blob/main/LICENSE)

</div>

![Web 管理界面 - 数据看板](docs/public/images/overview/screenshot.png#gh-light-mode-only)
![Web 管理界面 - 数据看板](docs/public/images/overview/screenshot-dark.png#gh-dark-mode-only)

## 📖 简介

Bangumi-syncer 是一款把常见媒体库与 [Bangumi（番组计划）](https://bgm.tv/) 连接在一起的轻量级工具。

你在 Plex、Emby、Jellyfin、Trakt、飞牛、fongmi 等媒体库里照常看番，看完一集后就会自动调用 [Bangumi API](https://bangumi.github.io/api/) 打格子，省去手动记录的麻烦。

![同步流程图](docs/public/images/overview/sync-demo.svg)

## ✨ 特性

- 🌐 **现代 Web 管理界面**：可自定义卡片的「数据看板」，支持 7 种主题色、明暗切换、站内收件箱及在线升级（非 Docker 部署）。
- ⚙️ **全流程在线配置**：自动保存并热重载，支持「导出还原点 / 导入还原点」整包备份与迁移。
- ✅ **看完即同步**：内置 OAuth 授权开箱即用，在媒体库标记看完后自动更新 Bangumi 进度。
- 🧠 **智能匹配与候选确认**：自动处理多季度、分割放送与别名匹配；可选 LLM 匹配增强与「候选确认」人工兜底，支持自定义映射与三次元条目。
- 🔌 **主流媒体栈全覆盖**：适配 Plex、Emby、Jellyfin、Trakt（支持邮箱验证码一键登录）、飞牛影视、fongmi 及自定义 Webhook。
- 👥 **多用户同步**：按媒体服务器用户名自动分流到不同 Bangumi 账号，数据互不混淆。
- 🔔 **多渠道通知**：支持 Webhook、邮件、企业微信、钉钉与站内信，按事件规则灵活订阅。
- 🤖 **AI 追番总结与记忆**：接入 LLM 后按日 / 周 / 月 / 季 / 年生成追番总结，支持跨次记忆与同剧关联回忆。
- 🧩 **MCP / AI 助手接入**：内置 MCP 服务，可让 AI 助手直接查看日志、排查失败或调整配置。
- 🔄 **离线容错与自动补发**：Bangumi 暂时不可达时自动入队待补发（[待同步队列](https://sanaemio.github.io/Bangumi-syncer/config/bangumi-replay)）；配合本地快照（[离线数据库](https://sanaemio.github.io/Bangumi-syncer/config/bangumi-archive)）还能减少 API 依赖、提升匹配准确率。

## 📺 支持的媒体库与能力

| 媒体库 / 播放端 | 接入方式 | 番剧单集看过 | 剧场版在看 | 剧场版看过 |
| --- | --- | --- | --- | --- |
| **Plex** | Tautulli（免费） | ✅ | ✅ | ✅ |
| **Plex** | 官方 Webhooks（需 Plex Pass） | ✅ | ✅ | ✅ |
| **Emby** | 服务器自带通知 | ✅ | ✅ | ✅ |
| **Jellyfin** | Webhook 插件 | ✅ | ✅ | ✅ |
| **Trakt** | 定时拉取账户播放历史 | ✅ | ❌ | ✅ |
| **飞牛** | 定时只读数据库 | ✅ | ❌ | ✅ |
| **fongmi 及其二开版本** | 定时读取局域网播放信息 | ✅ | ❌ | ✅ |
| **任意支持 Trakt 同步的播放器** | 借助 Trakt 同步 | ✅ | ❌ | ✅ |
| **任意支持 Webhook 的播放器** | 自定义 Webhook | ✅ | ✅ | ✅ |

详细接入步骤见 [接入使用总览](https://sanaemio.github.io/Bangumi-syncer/usage/)。

## 😘 贡献

作者并非专业 Python 开发者，纯兴趣维护，如有不足欢迎指正。遇到问题或有新想法，欢迎 [提 Issue](https://github.com/SanaeMio/Bangumi-syncer/issues/new/choose) 或提交 Pull Request。

参与开发前请先看 [贡献指南](https://sanaemio.github.io/Bangumi-syncer/development/contributing)；想接入新媒体库，可参考 [新驱动接入指南](https://sanaemio.github.io/Bangumi-syncer/development/new-driver-guide)。

## 👏 鸣谢

本项目受到以下项目启发或使用过其中的内容，在此表示感谢：

- [kjtsune/embyToLocalPlayer](https://github.com/kjtsune/embyToLocalPlayer)
- [bangumi-data/bangumi-data](https://github.com/bangumi-data/bangumi-data)
- [wabisabi525/fn-bangumi-sync](https://github.com/wabisabi525/fn-bangumi-sync)

## 📄 许可

[MIT](https://github.com/SanaeMio/Bangumi-syncer/blob/main/LICENSE) © SanaeMio

## ❤️ 贡献者

<a href="https://github.com/SanaeMio/Bangumi-syncer/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=SanaeMio/Bangumi-syncer" alt="Contributors" />
</a>

## ⭐ Star 历史

[![Star History Chart](https://api.star-history.com/svg?repos=SanaeMio/Bangumi-syncer&type=Date)](https://star-history.com/#SanaeMio/Bangumi-syncer&Date)

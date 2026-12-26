---
title: 🔌 接入使用
order: 20
---

# 🔌 接入使用

按你使用的媒体库或播放器，打开对应的接入教程：

- [自定义 Webhook](./custom-webhook)
- [Plex（Tautulli）](./tautulli)
- [Plex Webhooks](./plex-webhooks)
- [Emby 通知](./emby)
- [Jellyfin Webhook 插件](./jellyfin)
- [Trakt.tv 定时同步](./trakt)
- [飞牛定时同步](./feiniu)
- [fongmi 局域网同步](./fongmi)

## 支持能力一览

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

## Webhook 认证密钥路径

如果 Bangumi-syncer 暴露在公网或多人共享网络中，建议开启 Webhook 认证：

1. 进入 **「配置管理」**，打开右上角 **「显示高级设置」**。
2. 在 **「安全配置」** 卡片打开 **「启用Webhook认证」**，复制生成的 **「Webhook认证密钥」**。
3. 将各媒体库填好的 Webhook 地址末尾加上 `/{webhook_key}`（将 `{webhook_key}` 替换为实际密钥）：
   - Plex：`http://{ip}:8000/Plex/{webhook_key}`
   - Emby：`http://{ip}:8000/Emby/{webhook_key}`
   - Jellyfin：`http://{ip}:8000/Jellyfin/{webhook_key}`
   - Tautulli / 自定义 Webhook：`http://{ip}:8000/Custom/{webhook_key}`

刷新密钥后，记得同步更新媒体库里的 Webhook 地址。

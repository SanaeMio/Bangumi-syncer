---
title: 🎬 Jellyfin Webhook 插件
order: 14
---

# 🎬 Jellyfin Webhook 插件

1. 启动 Bangumi-syncer，并在 **「配置管理」→「账号配置」** 填好对应的 Jellyfin 用户名。
2. 打开 Jellyfin 控制台 → `插件` → `目录`，找到 `Webhook`，选择最新兼容版本点击 `Install`，安装后**重启 Jellyfin**。

![](/images/usage/jellyfin/step-01.jpg)

3. 打开 Jellyfin 控制台 → `插件` → `我的插件` → `Webhook`。在 `Server Url` 填入你的 Jellyfin 地址，点击 `Add Generic Destination`。

![](/images/usage/jellyfin/step-02.jpg)

4. 展开新建的 `Generic` 项：
   - `Webhook Name`：随意填写。
   - `Webhook Url`：`http://{ip}:8000/Jellyfin`（若开启了 Webhook 认证，请改用带密钥的地址，详见 [Webhook 认证密钥路径](/usage/#webhook-认证密钥路径)）。
   - `Notification Type`：只勾选 `Playback Start` 和 `Playback Stop`。
   - `Item Type`：勾选 `Movies` 和 `Episodes`。
   - `Template`：填入下方模板，点击 `Save`：

```json
{"media_type": "{{{ItemType}}}",{{#if_equals ItemType 'Episode'}}"title": "{{{SeriesName}}}","season": {{{SeasonNumber}}},"episode": {{{EpisodeNumber}}}{{else}}"title": "{{{Name}}}","season": 1,"episode": 1{{/if_equals}},"ori_title": " ","release_date": "{{{Year}}}-01-01","user_name": "{{{NotificationUsername}}}","NotificationType": "{{{NotificationType}}}","PlayedToCompletion": "{{{PlayedToCompletion}}}", "source": "jellyfin"}
```

5. 在 Jellyfin 播完一集后，打开 Bangumi-syncer 侧栏 **「同步记录」** 查看结果。

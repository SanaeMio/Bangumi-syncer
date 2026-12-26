---
title: 📺 Emby 通知
order: 13
---

# 📺 Emby 通知

1. 启动 Bangumi-syncer，并在 **「配置管理」→「账号配置」** 填好对应的 Emby 用户名。
2. 打开 Emby 控制面板 → `应用程序设置` → `通知` → `添加通知` → 选择 `Webhooks`。

![](/images/usage/emby/step-01.jpg)

3. 名称随意填写；`URL` 填 `http://{ip}:8000/Emby`（`{ip}` 替换为实际地址）；请求内容类型选 `application/json`；Events 勾选 `播放-开始`、`播放-停止` 和 `用户-标记为已播放`；`将媒体库事件限制为` 建议只勾选包含动画的媒体库，点击 `储存`。
   - 若开启了 Webhook 认证，请改用带密钥的地址，详见 [Webhook 认证密钥路径](/usage/#webhook-认证密钥路径)。
4. 在 Emby 播完或手动标记为已播放后，打开 Bangumi-syncer 侧栏 **「同步记录」** 查看结果。

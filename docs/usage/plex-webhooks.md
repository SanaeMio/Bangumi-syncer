---
title: 📡 Plex Webhooks
order: 12
---

# 📡 Plex Webhooks

> 需要账号拥有 **Plex Pass**；没有 Plex Pass 请改用免费的 [Plex（Tautulli）](./tautulli)。

1. 启动 Bangumi-syncer，并在 **「配置管理」→「账号配置」** 填好对应的 Plex 用户名。
2. 打开 Plex 控制面板，进入 `设置` → `Webhooks` → `添加 Webhook`。

![](/images/usage/plex-webhooks/step-01.jpg)

3. 填写网址 `http://{ip}:8000/Plex`（`{ip}` 替换为实际地址），点击 `保存修改`。
   - 若开启了 Webhook 认证，请改用带密钥的地址，详见 [Webhook 认证密钥路径](/usage/#webhook-认证密钥路径)。
4. 在 Plex 播完一集后，打开 Bangumi-syncer 侧栏 **「同步记录」** 查看结果。

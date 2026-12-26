---
title: 📊 Plex（Tautulli）
order: 11
---

# 📊 Plex（Tautulli）

> 免费方案，无需 Plex Pass。请先将 Plex 与 Tautulli 绑定完成。

1. 启动 Bangumi-syncer，并在 **「配置管理」→「账号配置」** 填好对应的 Plex 用户名。
2. 打开 Tautulli，进入右上角 `Settings` → `Notification Agents` → `Add a new notification agent` → 选择 `Webhook`。

![](/images/usage/tautulli/step-01.jpg)

3. 在 `Configuration` 的 `Webhook URL` 填写 `http://{ip}:8000/Custom`（`{ip}` 替换为实际地址）。
   - 若开启了 Webhook 认证，请改用带密钥的地址，详见 [Webhook 认证密钥路径](/usage/#webhook-认证密钥路径)。

![](/images/usage/tautulli/step-02.jpg)

4. 在 `Triggers` 勾选 `Watched`。

![](/images/usage/tautulli/step-03.jpg)

5. 建议在 `Conditions` 中过滤请求：第一条限制为你的 Plex 用户名；第二条限制媒体类型为 `episode`（单集）；`Condition Logic` 填 `{1} and {2}`。

![](/images/usage/tautulli/step-04.jpg)

6. 在 `Data` 中展开 `Watched`，将 `JSON Data` 填为以下内容，点击右下角 `Save`：

```json
{"media_type": "{media_type}", "title": "{show_name}", "ori_title": " ", "season": "{season_num}", "episode": "{episode_num}", "release_date": "{air_date}", "user_name": "{username}", "source": "plex"}
```

![](/images/usage/tautulli/step-05.jpg)

7. 在 Plex 播完一集后，打开 Bangumi-syncer 侧栏 **「同步记录」** 查看结果。

## 支持剧场版同步（可选）

如果需要同步剧场版动画的「在看」与「看过」，请再**新增第二个** `Webhook` 通知代理：

1. `Webhook URL` 同样填 `http://{ip}:8000/Custom`（开启认证时加上密钥后缀）。

![](/images/usage/tautulli/step-02.jpg)

2. 在 `Triggers` 勾选 `Watched` 和 `Playback Start`。

![](/images/usage/tautulli/step-03.jpg)

3. 在 `Conditions` 中限制用户名和**电影**类型：第一条限制你的 Plex 用户名；第二条限制媒体类型为 `movie`（电影）；`Condition Logic` 填 `{1} and {2}`。

![](/images/usage/tautulli/movie-step-04.jpg)

4. 在 `Data` 中展开 `Watched`，`JSON Data` 填入：

```json
{"media_type": "{media_type}", "title": "{title}", "ori_title": " ", "season": "1", "episode": "1", "release_date": "{air_date}", "user_name": "{username}", "source": "plex"}
```

5. 在 `Data` 中展开 `Playback Start`，`JSON Data` 填入：

```json
{"media_type": "{media_type}", "title": "{title}", "ori_title": " ", "season": "1", "episode": "1", "release_date": "{air_date}", "user_name": "{username}", "source": "plex", "sync_action": "mark_watching"}
```

6. 点击右下角 `Save` 保存。
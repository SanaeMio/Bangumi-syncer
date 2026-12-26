---
title: 🔗 自定义 Webhook
order: 10
---

# 🔗 自定义 Webhook

如果你的播放端不在内置列表里，只要它能在看完后发送一条 `POST` JSON 请求，就能接入 Bangumi-syncer。

1. 启动 Bangumi-syncer，并在 **「配置管理」→「账号配置」** 填好请求里对应的 `user_name`。
2. 播放完成后，向 `http://{ip}:8000/Custom` 发送 JSON（开启了 Webhook 认证时请加上密钥路径，详见 [Webhook 认证密钥路径](/usage/#webhook-认证密钥路径)）。

请求示例（TV 剧集）：

```json
{
  "media_type": "episode",
  "title": "我心里危险的东西",
  "ori_title": "僕の心のヤバイやつ",
  "season": 2,
  "episode": 12,
  "release_date": "2023-04-01",
  "user_name": "SanaeMio",
  "source": "custom"
}
```

电影 / 剧场版动画将 `media_type` 设为 `"movie"`，`season` 和 `episode` 填 `1`。

## 字段说明

| 字段 | 必填 | 默认值 | 说明 |
| --- | :---: | --- | --- |
| `title` | 是 | — | 番剧或电影标题（中文名或常用名） |
| `season` | 是 | — | 季度号（电影填 `1`） |
| `episode` | 是 | — | 集数（电影填 `1`） |
| `release_date` | 是 | — | 发行/首播日期，格式 `YYYY-MM-DD` |
| `user_name` | 是 | — | 同步发起方的用户名，需与「账号配置」里的「媒体服务器用户名」一致 |
| `media_type` | 否 | `"episode"` | 媒体类型：`"episode"`（剧集）或 `"movie"`（电影/剧场版）；省略时默认按剧集处理 |
| `ori_title` | 否 | 空 | 原始标题（如日文名），填写可显著提升匹配准确度 |
| `source` | 否 | `"custom"` | 来源标识，**仅允许英文字母、数字及 `_`、`.`、`:`、`-`**，须以字母或数字开头，长度 1–64 位（包含中文、空格或括号会被拒绝） |
| `sync_action` | 否 | 空 | 可选，填 `"mark_watching"` 时仅将剧场版条目标记为「在看」（不打格子） |
| `tmdb_id` | 否 | 空 | 可选，剧集在 TMDB 的 ID（形如 `"tv/278043"`），供 `bangumi-data` 更准确地定位条目与集号 |

3. 发送成功后，打开 Bangumi-syncer 侧栏 **「同步记录」** 查看匹配与同步结果。

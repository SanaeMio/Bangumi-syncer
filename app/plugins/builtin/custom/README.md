# 自定义 Webhook

接收自定义 JSON Webhook，把播放进度同步到 Bangumi。适合名单外的播放端。新安装默认启用。

## 使用

播放完成后 `POST` 到 `http://主机:8000/Custom`（开启认证时加上密钥）：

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

`user_name` 必须和「账号配置」里的媒体服务器用户名一致。电影把 `media_type` 设为 `movie`，`season` / `episode` 填 `1`。

## 权限

- `webhook:register`：登记接收地址
- `sync:submit`：把进度交给主程序同步

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `webhook_path` | 只读，复制用 | `/Custom` |

这是最简的被动 Webhook 数据源样例：没有抽取器、没有定时任务，直接把 JSON 转成 `CustomItem` 再 `submit_item`。进度必须走 `ctx.sync.submit_item()`，不要直调 Bangumi API。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

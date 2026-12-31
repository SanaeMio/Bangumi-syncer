# Jellyfin

接收 Jellyfin Webhook，把播放完成进度同步到 Bangumi。新安装默认启用。

## 使用

1. 在插件中心打开本插件。
2. 在 Jellyfin 填写 Webhook 地址 `http://主机:8000/Jellyfin`。若开启了 Webhook 认证，在末尾拼上密钥。
3. 播放完成后走主程序的匹配与同步管线。

停用后该地址返回 403；配置键和路径保持不变。

## 权限

- `webhook:register`：登记接收地址
- `sync:submit`：把进度交给主程序同步

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `webhook_path` | 只读，复制用 | `/Jellyfin` |

内置数据源保留历史路径 `/Jellyfin`。社区插件的 Webhook 只能挂在 `/Webhook/<插件id>`。进度必须走 `ctx.sync.submit_item()`，不要直调 Bangumi API。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

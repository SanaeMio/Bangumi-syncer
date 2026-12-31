# Trakt

把 Trakt 观看记录同步到 Bangumi。新安装默认关闭。点卡片详情里的 **「打开工作台」** 进入原 Trakt 配置页（授权、同步周期、手动同步）。

## 使用

1. 在 Trakt 创建应用，填好 Client ID / Secret 和回调地址。
2. 在工作台完成 OAuth 或邮箱登录。
3. 按同步周期拉取观看记录；也可手动触发。

回调地址形如 `http://localhost:8000/api/trakt/auth/callback`，端口以你实际部署为准。

## 权限

- `scheduler:register`：定时同步
- `sync:submit`：把进度交给主程序同步
- `routes:register` / `ui:nav`：独立工作台
- `network:http`：访问 Trakt API
- `storage:kv`：保存令牌等插件数据

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `client_id` | Trakt Client ID | 空 |
| `client_secret` | Trakt Client Secret（密钥，保存后不回显） | 空 |
| `redirect_uri` | OAuth 回调地址 | 空 |

这是带独立工作台的数据源样例：卡片只放密钥类字段，授权与同步状态放在 `/trakt/config`。进度必须走 `ctx.sync.submit_item()`，不要直调 Bangumi API。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

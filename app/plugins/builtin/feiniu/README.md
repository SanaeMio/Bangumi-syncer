# 飞牛影视

读取飞牛影视本机数据库里的观看记录，定时同步到 Bangumi。新安装默认关闭。

## 使用

1. 填好飞牛数据库路径，保存后按同步周期拉取。
2. 首次开启只同步**开启之后**新更新的记录，不会把历史存量一次性推上 Bangumi。
3. 飞牛里已标记看完的视为 100%。

## 权限

- `scheduler:register`：定时拉取
- `sync:submit`：把进度交给主程序同步
- `routes:register` / `ui:nav`：用户列表等辅助接口

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `db_path` | 飞牛数据库路径 | 空 |
| `min_percent` | 视为看完的最低进度 (%) | `85` |
| `limit` | 每次读取条数 | `100` |
| `user_filter` | 用户过滤，`all` 或飞牛用户 guid | `all` |
| `time_range` | 时间范围 | `all` |
| `sync_interval` | 同步周期（cron） | `*/15 * * * *` |

这是**主动轮询型数据源**样例：在 `on_enable` 登记调度器，配置变更时 `ctx.scheduler.reschedule`。进度必须走 `ctx.sync.submit_item()`，不要直调 Bangumi API。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

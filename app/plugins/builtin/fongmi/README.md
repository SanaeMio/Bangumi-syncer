# Fongmi

轮询局域网 Fongmi 设备的播放进度，并同步到 Bangumi。新安装默认关闭。

## 使用

1. 填写设备列表，或打开自动扫描并指定网段。
2. 达到完成百分比阈值后提交同步。
3. 设备需和 Bangumi-syncer 在同一局域网。

## 权限

- `scheduler:register`：定时轮询
- `sync:submit`：把进度交给主程序同步
- `routes:register`：设备扫描等辅助接口
- `network:http`：访问局域网设备 HTTP 接口

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `devices` | 设备列表 | 空 |
| `subnet` | 扫描网段 | 空 |
| `auto_scan` | 自动扫描设备 | 开 |
| `min_percent` | 视为看完的最低进度 (%) | `80` |
| `sync_interval` | 轮询周期（cron） | `*/3 * * * *` |

社区插件若要访问内网地址，需自行说明风险；宿主出站 HTTP 默认禁止内网/元数据地址，本插件走专用设备探测。进度必须走 `ctx.sync.submit_item()`，不要直调 Bangumi API。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

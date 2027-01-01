# 自动补发

Bangumi 暂时不可达时把同步任务排队，恢复后自动补发。新安装默认启用。侧栏有队列管理页。

## 使用

打开即可。主程序探测到 Bangumi 恢复后，按补发周期批量重试。超过最大尝试次数的条目会停在队列里，可在管理页查看。

## 权限

- `scheduler:register`：定时补发
- `routes:register` / `ui:nav`：队列管理页

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `api_probe_interval` | 探活间隔（秒） | `300` |
| `replay_cron` | 补发周期 | `*/10 * * * *` |
| `replay_batch_size` | 每批条数 | `20` |
| `max_attempts` | 最大尝试次数 | `50` |

这是实用工具样例：不提交新进度，只重放已有同步任务。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

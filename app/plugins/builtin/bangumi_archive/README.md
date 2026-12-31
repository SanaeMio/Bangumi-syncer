# Bangumi Archive

导入 Bangumi 官方离线库，优先本地识别，并提供放送日历。新安装默认关闭。侧栏有独立管理页。

## 使用

1. 打开插件并导入离线库（体积较大，请预留磁盘）。
2. 导入完成后匹配会优先走本地库。
3. 数据看板可打开「我在追的放送」卡片。

## 权限

- `hook:match`：插入匹配 Step
- `scheduler:register`：定时检查更新
- `routes:register` / `ui:nav` / `ui:card`：管理页、看板卡片
- `network:http`：下载离线库

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `ssl_verify` | 校验证书 | 开 |
| `update_cron` | 检查更新时间 | `0 8 * * 3` |
| `data_dir` | 数据目录 | `./data/archive` |
| `min_disk_space_mb` | 最小剩余磁盘 (MB) | `3000` |
| `use_bktree` | 模糊标题索引（高级） | 关 |

这是非终端匹配 Step 样例（priority `200`），同时示范侧栏、看板卡片和定时任务。今日放送提醒依赖本插件。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

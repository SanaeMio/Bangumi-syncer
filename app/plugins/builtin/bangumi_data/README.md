# Bangumi Data

用离线番组数据加速识别：命中后不再请求在线搜索。新安装默认启用。

## 使用

打开即可。可换数据地址或缓存路径；缓存有效天数到期后会重新拉取。

## 权限

- `hook:match`：插入匹配 Step
- `network:http`：下载番组数据

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `use_cache` | 使用本地缓存 | 开 |
| `cache_ttl_days` | 缓存有效天数 | `7` |
| `data_url` | 数据地址 | unpkg bangumi-data |
| `local_cache_path` | 本地缓存路径 | `./bangumi_data_cache.json` |

这是**终端匹配 Step** 样例：`on_enable` 里 `ctx.hooks.register_match_step(..., priority=100)`。宿主顺序是 `Normalize → CustomMapping → [插件 Step] → APISearch`。社区匹配插件默认 priority `150`。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

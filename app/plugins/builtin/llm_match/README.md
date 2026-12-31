# LLM 智能匹配

常规识别失败时，把条目交给大模型辅助匹配。新安装默认关闭。需先在 **「配置管理」** 填好 LLM 接口密钥，否则无法启用。

## 使用

1. 填好 LLM 密钥后再打开本插件。
2. 匹配失败的条目会入队，按处理周期交给模型。
3. 结果可在待确认列表里审核。

LLM 匹配不是匹配 Step，而是挂在匹配失败后的入队钩子。

## 权限

- `scheduler:register`：定时处理队列
- `hook:sync`：在同步流程插入失败入队
- `network:http`：调用大模型接口

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `llm_match_cron` | 处理周期 | `*/1 * * * *` |
| `llm_match_retention_days` | 结果保留天数（高级） | `30` |
| `llm_match_thinking_level` | 思考强度（高级） | `medium` |
| `llm_match_concurrency` | 并发数（高级） | `3` |

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

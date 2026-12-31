# AI 追番总结

定时生成在追番剧的 AI 总结。新安装默认关闭。点卡片详情里的 **「打开工作台」** 管理任务卡片。

## 使用

1. 先在配置管理填好 LLM 接口密钥。
2. 打开本插件，在工作台添加总结任务（账号、周期、思考强度等）。
3. 生成结果可按通知规则推送。

## 权限

- `scheduler:register`：定时跑任务
- `routes:register` / `ui:nav`：总结工作台
- `network:http`：调用大模型接口

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `thinking_level` | 默认思考强度 | `off` |
| `jobs` | 总结任务列表（在专属页管理） | `[]` |

这是带 `object_list` 配置和独立工作台的样例。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

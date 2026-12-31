# Webhook 通知

把通知推送到自定义 Webhook 地址。新安装默认关闭。可添加多个地址；**通知规则仍在配置管理页维护**。

## 使用

1. 打开本插件，填写目标 URL 与可选请求头。
2. 到 **「配置管理 → 通知规则」** 勾选要推送的事件。

## 权限

- `notify:channel`：登记通知渠道
- `network:http`：向外部地址发 POST

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `channels` | Webhook 渠道列表 | `[]` |

出站 HTTP 禁止 `file://`、内网和云元数据地址。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

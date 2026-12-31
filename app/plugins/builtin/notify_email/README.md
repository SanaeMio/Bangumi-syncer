# 邮件通知

通过 SMTP 发送通知邮件。新安装默认关闭。可添加多个邮件渠道；**通知规则仍在配置管理页维护**。

## 使用

1. 打开本插件，添加 SMTP 渠道（服务器、账号、发件人等）。
2. 到 **「配置管理 → 通知规则」** 勾选要走邮件的事件。

## 权限

- `notify:channel`：登记通知渠道
- `network:http`：连接 SMTP 服务器

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `channels` | 邮件渠道列表 | `[]` |

这是 `object_list` 多渠道通知插件样例。密钥字段保存后不回显。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

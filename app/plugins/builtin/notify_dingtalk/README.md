# 钉钉通知

把通知发到钉钉机器人。新安装默认关闭。可添加多个机器人；**通知规则仍在配置管理页维护**。

## 使用

1. 在钉钉群添加自定义机器人，复制 webhook。
2. 打开本插件，填入 access_token 或完整 URL。
3. 到 **「配置管理 → 通知规则」** 勾选要推送的事件。

## 权限

- `notify:channel`：登记通知渠道
- `network:http`：调用钉钉机器人接口

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `channels` | 钉钉渠道列表 | `[]` |

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

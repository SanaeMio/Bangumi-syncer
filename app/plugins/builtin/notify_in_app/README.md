# 站内信

在网页顶栏显示同步与系统消息。新安装默认启用，没有需要填写的选项。

## 使用

打开即可。事件会写入顶栏收件箱。通知规则里也可以勾选站内信渠道。

## 权限

- `notify:channel`：登记通知渠道

## 配置

无需配置。这是最简通知渠道样例：`on_enable` 时把渠道装进通知服务，没有 `config_schema`。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

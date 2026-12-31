# 今日放送提醒

每天提醒今天要更新的在追番剧。新安装默认关闭。依赖 **Bangumi Archive** 的离线库。

## 使用

1. 先启用并导入 Bangumi Archive。
2. 打开本插件，设定提醒时间。
3. 若要发到邮件 / 钉钉等外部渠道，还要在 **「配置管理 → 通知规则」** 勾选「今日放送提醒」。

## 权限

- `scheduler:register`：每天定时跑
- `notify:type`：登记通知事件类型

## 配置

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `cron` | 提醒时间 | `0 9 * * *` |
| `only_watching` | 仅提醒在看 | 开 |

## 依赖

`plugin.json` 的 `depends_on` 指向 `builtin-bangumi-archive`，启用时会提示先打开离线库。这是插件依赖声明的样例。

## 开发参考

仓库根目录放 `plugin.json`、`README.md`、`CHANGELOG.md`、`icon.svg`。版本号与更新日志第一节保持一致；Markdown 只允许包根目录、单文件不超过 256KiB。完整约定见 [插件开发](https://github.com/SanaeMio/Bangumi-syncer/blob/main/docs/development/plugin-development.md)。

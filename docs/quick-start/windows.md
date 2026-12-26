---
title: 🖥️ Windows
order: 10
---

# 🖥️ Windows

## 首次安装

1. 下载最新版本的 zip 包并解压到任意目录：[点击下载](https://github.com/SanaeMio/Bangumi-syncer/releases/latest/download/Bangumi-syncer.zip)。
2. 确认已安装 **Python 3.10 及以上版本**，在解压目录打开终端并安装依赖：

```bash
pip install -r requirements.txt
```

3. 双击 `start.bat` 启动。首次启动会在目录下自动生成 `config.ini`，无需手动创建或重启。
4. 浏览器访问 `http://localhost:8000`，使用默认账号密码（均为 `admin`）登录。
5. 登录后请立刻在 **「配置管理」→「安全配置」** 修改默认密码，再按 [⚡ 快速上手](/getting-started) 完成账号连接与媒体库接入。

::: tip 修改默认端口
如需更换 `8000` 端口，用文本编辑器打开 `start.bat`，把里面的**两处** `--port 8000` 都改成你的目标端口（分别对应不同的启动方式），然后重新运行 `start.bat`。
:::

## 升级到新版本

- **在线升级（推荐）**：在 **「数据看板」** 右上角点击 **「应用版本」** 弹窗中的 **「一键升级」**，按提示完成升级并重启。
- **从旧版本手动升级**：v4.0 需要 Python 3.10+ 及新版依赖。覆盖新版文件后，请在项目目录重新执行以下命令再启动：

```bash
pip install -r requirements.txt --upgrade
```

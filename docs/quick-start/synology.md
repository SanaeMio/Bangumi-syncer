---
title: 🏠 群晖 NAS
order: 12
---

# 🏠 群晖 NAS

以下以 DSM 7.2 的 Container Manager 为例，提供两种部署方式；环境变量、升级命令与 fongmi 网络模式说明详见 [Docker 部署](./docker)。

## 方式一：Container Manager 项目（推荐）

1. 打开 Container Manager → **「项目」→「新增」**。
2. 项目名称填 `bangumi-syncer`，路径选择 `/docker/bangumi-syncer`。
3. 来源选择 **「创建 docker-compose.yml」**，填入以下内容：

```yaml
services:
  bangumi-syncer:
    image: sanaemio/bangumi-syncer:latest
    container_name: bangumi-syncer
    # 默认使用 bridge + ports；若使用 fongmi 自动扫描局域网设备，
    # 请注释掉下面三行，改为取消注释 network_mode: host。
    network_mode: bridge
    ports:
      - '8000:8000'
    # network_mode: host
    volumes:
      - ./config:/app/config
      - ./logs:/app/logs
      - ./data:/app/data
    restart: unless-stopped
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai
```

> 若有权限需要，也可以把相对路径改为如 `/volume1/docker/bangumi-syncer/config` 的绝对路径。

4. 点击 **「下一步」**，按需配置反向代理，预览无误后点击 **「完成」** 等待启动。

## 方式二：镜像仓库（图形界面）

> 大陆网络环境下若拉取缓慢，请先在 Container Manager 中配置可用的镜像源。

1. 打开 Container Manager → **「镜像仓库」**，搜索 `sanaemio/bangumi-syncer`，选择 `latest` 标签下载。
2. 在 **「映像」** 中选中该镜像并点击 **「运行」**，容器名称填 `bangumi-syncer`。
3. 在 **「高级设置」** 中填写：
   - **端口设置**：本地端口 `8000`，容器端口 `8000`，协议 `TCP`。
   - **存储空间**：将以下三个共享目录挂载为可读写：
     - `/docker/bangumi-syncer/config` → `/app/config`
     - `/docker/bangumi-syncer/logs` → `/app/logs`
     - `/docker/bangumi-syncer/data` → `/app/data`
4. 点击 **「下一步」→「完成」**，等待容器启动。

## 启动后完成设置

1. 浏览器访问 `http://群晖IP:8000` 进入 Web 管理界面。
2. 首次登录用户名与密码均为 `admin`，登录后请立刻在 **「配置管理」→「安全配置」** 修改密码。
3. 首次启动会在挂载的 `config` 目录自动生成 `config.ini`，容器重建或升级后配置与数据不会丢失。
4. 接下来按 [⚡ 快速上手](/getting-started) 连接 Bangumi 账号并接入媒体库。

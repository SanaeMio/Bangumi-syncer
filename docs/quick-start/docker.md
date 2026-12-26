---
title: 🐳 Docker
order: 11
---

# 🐳 Docker

使用 `docker-compose.yml` 部署（将挂载路径改成你的实际目录）：

```yaml
services:
  bangumi-syncer:
    image: sanaemio/bangumi-syncer:latest
    container_name: bangumi-syncer
    # 网络模式二选一：
    # 默认使用 bridge + ports；若使用 fongmi 自动扫描局域网设备，
    # 请注释掉下面三行，改为取消注释 network_mode: host。
    network_mode: bridge
    ports:
      - '8000:8000'
    # network_mode: host
    volumes:
      - /docker/bangumi-syncer/config:/app/config
      - /docker/bangumi-syncer/logs:/app/logs
      - /docker/bangumi-syncer/data:/app/data
      # 以下仅在使用「飞牛影视」同步时启用（只读挂载），不用请保持注释：
      # - /usr/local/apps/@appdata/trim.media/database:/app/data/feiniu-db:ro
    restart: unless-stopped
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai
```

环境变量说明：

| 参数名 | 默认值 | 说明 |
| :---: | :---: | --- |
| `PUID` | `1000` | 运行容器的用户 ID |
| `PGID` | `1000` | 运行容器的组 ID |
| `TZ` | `Asia/Shanghai` | 容器时区 |

## 启动与首次登录

1. 在 `docker-compose.yml` 所在目录执行 `docker compose up -d`。
2. 浏览器访问 `http://主机IP:8000` 进入 Web 管理界面。
3. 使用默认账号密码（均为 `admin`）登录，并立即在 **「配置管理」→「安全配置」** 修改密码。

::: tip 配置文件与数据
首次启动会在挂载的 `config` 目录自动生成 `config.ini`，重建容器后配置与 `data` 目录中的记录都不会丢失。
:::

::: tip 使用 fongmi 局域网自动扫描？
`bridge` 模式下容器只能看到内部网段，无法发现局域网设备。使用 fongmi 自动扫描时，请切换为 `network_mode: host` 并注释掉 `ports:`。
:::

## 升级镜像

在 `docker-compose.yml` 所在目录执行：

```bash
docker pull sanaemio/bangumi-syncer && docker compose up -d
```

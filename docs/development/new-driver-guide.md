---
title: 🧩 新驱动接入指南
order: 13
---

# 🧩 新驱动接入指南

所有驱动统一将数据源转换为 `CustomItem`（见 [同步服务](./sync-service)），并委托单例 `sync_service.sync_custom_item()`，**禁止直接调用 Bangumi API**（否则会跳过鉴权、屏蔽关键词、用户路由、同步记录、通知与 Replay 入队）。

## 驱动类型与参考实现

| 类型 | 数据流 | 推荐参考 |
| --- | --- | --- |
| **Webhook 推送型** | 媒体服务器 `POST` → `_dispatch_media_server_webhook` → `extractor` → `sync_custom_item()` | `app/plugins/builtin/custom/`（最简，约 80 行）、`app/plugins/builtin/emby/`（标准 Webhook） |
| **主动拉取型** | `BaseScheduler` → `reader`/`client` → `run_sync()` → `sync_custom_item()` | `app/plugins/builtin/feiniu/`（读 SQLite）、`app/plugins/builtin/fongmi/`（轮询）、`app/plugins/builtin/trakt/`（OAuth） |

## 接入步骤（以 `mydriver` 为例）

### 1. 创建子包

```text
app/plugins/builtin/mydriver/
├── __init__.py
├── models.py          # 原始报文/记录模型
├── extractor.py       # Webhook 型；拉取型改为 reader.py / client.py
├── sync_service.py    # 同步委托（必填）
└── scheduler.py       # 仅拉取型
```

### 2. 转换 `CustomItem` 与委托 `SyncService`

`extractor.py` 输出 `CustomItem(..., source="mydriver")`（`source` 必须全局唯一）。`sync_service.py` 校验字段、过滤事件并捕获异常（返回 `SyncResponse(status="error")`，不要向外抛）：

```python
from ...core.logging import logger
from ...models.sync import SyncResponse
from .extractor import extract_mydriver_data

MYDRIVER_SYNC_SOURCE = "mydriver"


class MyDriverSyncService:
    def sync_item(self, raw_data: dict, sync_svc=None) -> SyncResponse:
        if sync_svc is None:
            from ..sync_service import sync_service as sync_svc
        try:
            for field in ("title", "season", "episode", "user_name"):
                if field not in raw_data:
                    return SyncResponse(status="error", message=f"缺少必要字段: {field}")
            if raw_data.get("event") != "playback.completed":
                return SyncResponse(status="ignored", message="事件无需同步")
            item = extract_mydriver_data(raw_data)
            return sync_svc.sync_custom_item(item, source=MYDRIVER_SYNC_SOURCE)
        except Exception as e:
            logger.error(f"MyDriver 同步出错: {e}")
            return SyncResponse(status="error", message=str(e))


mydriver_sync_service = MyDriverSyncService()
```

拉取型驱动请提供 `async def run_sync()` 并做好进程内去重/水位控制（参考 `feiniu/sync_service.py` 与 `fongmi/sync_service.py`）。

### 3. 注册 Webhook 路由与异步委托（仅 Webhook 型）

在 `app/services/sync_service/task_manager.py` 的 `TaskManagerMixin` 仿照 Plex/Emby/Jellyfin 添加委托方法，复用 `_submit_media_server_task`（内部调度 `_run_media_server_task`）：

```python
async def sync_mydriver_item_async(self, mydriver_data: dict[str, Any]) -> str:
    return self._submit_media_server_task(
        mydriver_data, source="mydriver", sync_method_name="sync_mydriver_item"
    )

def sync_mydriver_item(self, mydriver_data: dict[str, Any]) -> SyncResponse:
    from ..mydriver.sync_service import mydriver_sync_service

    return mydriver_sync_service.sync_item(mydriver_data, self)
```

在 `app/api/sync.py` 复用 `_dispatch_media_server_webhook`（统一处理全局 `[auth] webhook_key` 鉴权、报文解析、异步提交与同步回退）：

```python
async def _parse_mydriver_body(request: Request) -> dict:
    return json.loads(await request.body())


async def _handle_mydriver_sync(request: Request, webhook_key: str = "") -> dict[str, Any]:
    return await _dispatch_media_server_webhook(
        request,
        webhook_key,
        source_name="MyDriver",
        parse_body=_parse_mydriver_body,
        async_fn=sync_service.sync_mydriver_item_async,
        sync_fn=sync_service.sync_mydriver_item,
    )


@root_router.post("/MyDriver/{webhook_key}")
async def mydriver_sync(request: Request, webhook_key: str) -> dict[str, Any]:
    return await _handle_mydriver_sync(request, webhook_key)


@root_router.post("/MyDriver")
async def mydriver_sync_no_key(request: Request) -> dict[str, Any]:
    return await _handle_mydriver_sync(request, "")
```

### 4. 配置与调度器注册

1. **`ConfigManager`**：在 `app/core/config.py` 添加 `get_mydriver_config()`。
2. **强制三件套**（`tests/test_config_schema.py::TestConfigCoverage` 校验，字段语义与示例见 [配置系统](./config) 与根目录 `AGENTS.md`）：
   - [ ] `config.example.ini`：添加 `[mydriver]` 段、键与中文注释。
   - [ ] `docs/config/configuration.md`：面向用户说明新配置键。
   - [ ] `app/core/config_schema.py` + `templates/config/`：登记 `SectionMeta` 并添加表单字段（或显式设置 `visible_in_ui=False` + `hidden_reason`）。
3. **调度器（仅拉取型）**：继承 `BaseScheduler`（**注意子类须自行用 `asyncio.wait_for` 或 `_run_sync_with_timeout` 控制超时**，详见 [调度器框架](./scheduler)），在 `app/services/scheduler_bootstrap.py::register_all()` 中调用 `scheduler_registry.register_spec(JobSpec(scheduler_id="mydriver", runner=mydriver_scheduler))`，并在 `SectionMeta` 填写相同 `scheduler_id="mydriver"`。配置保存后会自动热联动，勿自行监听配置变化。

### 5. 编写测试

详见 [测试与 CI](./testing)，至少覆盖：数据模型与提取器、委托 `sync_custom_item` 与异常吞没、Webhook 鉴权（或调度器启停与超时）以及 `TestConfigCoverage`。

## 常见避坑清单

- **`source` 必须全局唯一**：写入 `sync_records.source` 并用于统计筛选与通知占位符。
- **`_is_enabled()` 校验外部依赖**：除了 `enabled=True`，还要校验地址/数据库路径已填写，避免空跑刷日志。
- **复用全局 `webhook_key`**：勿在驱动段内另起鉴权密钥字段。
- **遵守日志规范**：见 [日志分级约定](./logging)（勿在日志正文中加表情符号或手写模块前缀）。

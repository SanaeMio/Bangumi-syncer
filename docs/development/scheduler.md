---
title: ⏰ 调度器框架
order: 3
---

# ⏰ 调度器框架

拉取型驱动与后台周期任务通过继承 `BaseScheduler` 并注册到 `SchedulerRegistry` 接入统一启停、cron 管理与配置热重载。

## 技术栈

- **调度引擎**：[APScheduler](https://apscheduler.readthedocs.io/)（`AsyncIOScheduler`）
- **触发器**：`CronTrigger`（标准 5 字段 cron 表达式）
- **任务默认**：`coalesce=True`、`max_instances=1`、`misfire_grace_time=60`
- **时区优先级**：`config.ini [scheduler] timezone` → `TZ` 环境变量 → `Asia/Shanghai`

---

## BaseScheduler 子类实现

`app/services/base/scheduler.py` 封装 APScheduler 创建、启停、cron 解析与配置联动。子类需定义 3 个类属性并实现 3 个抽象方法：

```python
import asyncio

from ..base.notifier_helpers import notify_batch_sync_summary, notify_scheduler_failure
from ..base.scheduler import BaseScheduler


class MyDriverScheduler(BaseScheduler):
    JOB_ID = "mydriver_sync"       # 任务唯一标识
    DEFAULT_CRON = "*/10 * * * *"  # 默认 cron
    DRIVER_NAME = "MyDriver"       # 日志名

    def _is_enabled(self) -> bool:
        cfg = config_manager.get_mydriver_config()
        return bool(cfg.get("enabled")) and bool(cfg.get("api_url"))

    def _get_driver_config(self) -> dict:
        return config_manager.get_mydriver_config()

    async def _run_sync_job(self) -> None:
        if not self._is_enabled():
            return
        timeout = self._scheduler_config.get("job_timeout", 300)
        try:
            result = await asyncio.wait_for(
                mydriver_sync_service.run_sync(), timeout=timeout
            )
            notify_batch_sync_summary(
                "mydriver",
                total=result.synced_count + result.skipped_count + result.error_count,
                succeeded=result.synced_count,
                failed=result.error_count,
                skipped=result.skipped_count,
            )
        except asyncio.TimeoutError:
            logger.error(f"MyDriver 定时同步超时（{timeout} 秒）")
            notify_scheduler_failure(
                "mydriver", f"定时同步超时 ({timeout} 秒)", timeout=True
            )
        except Exception as e:
            logger.error(f"MyDriver 定时同步失败: {e}")
            notify_scheduler_failure("mydriver", str(e))
```

### 基类边界（超时职责）

`BaseScheduler` **不会自动为 `_run_sync_job()` 包裹超时或捕获异常**。子类必须自行控制超时并吞掉异常，否则协程挂起会在 `max_instances=1` 下阻塞后续所有触发：

- **方式 A（推荐，需要拿返回值或发告警时）**：如上例，显式用 `asyncio.wait_for(..., timeout=timeout)` 并配合 `try/except`。
- **方式 B（即发即忘时）**：调用基类辅助方法 `self._run_sync_with_timeout(coro)`（返回 `asyncio.ensure_future(_wrapper())`，内部读 `self._scheduler_config.get("job_timeout", 300)` 并记录超时/异常日志）。
- **动态超时特例**：`llm_match_scheduler` 使用 `compute_match_run_timeout()` 按 `max_iterations × (llm_timeout + 30s) + 120s` 计算单 run 超时，整轮再加 `60s` tick 兜底（见 [Agent 运行时](./agent-runtime)）。

### 基类自动提供

- `start()` / `stop()`（含 `wait_scheduler_stopped` 等待退出）
- `cron` 解析与非法回退 `DEFAULT_CRON`
- `refresh_scheduler_config()` 刷新全局参数缓存（`job_timeout` 等）
- `reload_job_if_running()` 与 `apply_config_after_save()` 按新配置启停/重建任务

---

## SchedulerRegistry 与已注册调度器

`app/core/scheduler_registry.py` 是调度器统一入口，在 `app/services/scheduler_bootstrap.py::register_all()` 中集中登记（**先调用 `wire_scenarios()` 装配 Agent 场景，再注册调度器**）：

| `scheduler_id` | 注册方式 | 调度器 | 说明 |
| --- | --- | --- | --- |
| `feiniu` | `register_spec` | `feiniu_scheduler` | 飞牛影视 SQLite 定时拉取 |
| `fongmi` | `register_spec` | `fongmi_scheduler` | Fongmi 设备轮询 |
| `bangumi_archive` | `register_spec` | `bangumi_archive_scheduler` | 离线归档更新（附 `pre_reload_hook=bangumi_archive.reload_config`） |
| `bangumi_replay` | `register_spec` | `bangumi_replay_scheduler` | Replay 探测与队列补发 |
| `llm_match` | `register_spec` | `llm_match_scheduler` | LLM 匹配增强消费、恢复续跑与过期清理 |
| `airing_today` | `register_spec` | `airing_today_scheduler` | 今日放送提醒（默认 `0 9 * * *`） |
| `trakt` | `register_instance` | `trakt_scheduler` | 多用户 Trakt 命令式调度器 |
| `summary` | `register_instance` | `summary_scheduler` | 多实例追番总结调度器（独立实现，参与统一启停） |

新增 spec 调度器只需在 `register_all()` 中追加 `register_spec(JobSpec(scheduler_id="...", runner=...))`，并在 `SectionMeta` 填写相同 `scheduler_id`。

---

## 全局配置热重载

配置保存或外部修改 `config.ini` 后，统一由 `app/services/config_runtime.py` 驱动调度器热重载：

- **分项联动**：`scheduler_registry.apply_config_by_section(raw_section)` 触发对应 `spec` 调度器的 `pre_reload_hook` 与 `apply_config_after_save()`，无需重启。
- **全局参数联动**：`[scheduler]` 段变更时调用 `scheduler_registry.apply_global_scheduler_config(timezone_changed=...)`——仅刷新 `job_timeout` 等参数时调用各调度器 `refresh_scheduler_config()`；时区变更时重建调度器实例并按新时区重新解释 cron。
- **启动期固化项**：`scheduler.startup_delay`、`scheduler.max_concurrent_syncs` 需重启进程才完全生效（见 [配置系统](./config)）。

"""fongmi 局域网轮询定时同步（单任务，Cron 来自 config.ini [fongmi]）"""

from __future__ import annotations

import asyncio

from app.core.config import config_manager
from app.core.logging import logger
from app.plugins.builtin.fongmi.sync_service import fongmi_sync_service
from app.services.base.models import sync_skipped_due_to_overlap
from app.services.base.notifier_helpers import (
    notify_batch_sync_summary,
    notify_scheduler_failure,
)
from app.services.base.scheduler import BaseScheduler


class FongmiScheduler(BaseScheduler):
    """fongmi 局域网轮询同步调度器

    继承 BaseScheduler，仅需实现启用判定与同步任务执行。
    """

    JOB_ID = "fongmi_media_sync"
    DEFAULT_CRON = "*/5 * * * *"
    DRIVER_NAME = "fongmi"

    def _is_enabled(self) -> bool:
        """fongmi 仅需 enabled=True（设备在同步时再发现）"""
        cfg = config_manager.get_fongmi_config()
        return bool(cfg.get("enabled"))

    # 兼容旧测试与外部调用
    def _fongmi_enabled(self) -> bool:
        return self._is_enabled()

    def _get_driver_config(self) -> dict:
        return config_manager.get_fongmi_config()

    async def _run_sync_job(self) -> None:
        if not self._is_enabled():
            logger.debug("fongmi 未启用，跳过定时同步")
            return
        timeout = self._scheduler_config.get("job_timeout", 300)
        try:
            result = await asyncio.wait_for(
                fongmi_sync_service.run_sync(), timeout=timeout
            )
            if sync_skipped_due_to_overlap(result):
                logger.info("fongmi 上一轮同步仍在运行，跳过本轮汇总通知")
                return
            await asyncio.to_thread(
                notify_batch_sync_summary,
                "fongmi",
                total=result.synced_count + result.skipped_count + result.error_count,
                succeeded=result.synced_count,
                failed=result.error_count,
                skipped=result.skipped_count,
                discovered_devices=getattr(result, "discovered_devices", 0),
            )
        except asyncio.TimeoutError:
            logger.error(f"fongmi 定时同步超时 ({timeout} 秒)")
            await asyncio.to_thread(
                notify_scheduler_failure,
                "fongmi",
                f"定时同步超时 ({timeout} 秒)",
                timeout=True,
            )
        except Exception as e:
            logger.error(f"fongmi 定时同步失败: {e}")
            await asyncio.to_thread(notify_scheduler_failure, "fongmi", str(e))


fongmi_scheduler = FongmiScheduler()

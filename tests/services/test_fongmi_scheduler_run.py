"""fongmi 调度器 _run_sync_job 分支测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.plugins.builtin.fongmi.scheduler import FongmiScheduler


def _make_scheduler(timeout: int = 300) -> FongmiScheduler:
    s = FongmiScheduler()
    s._scheduler_config = {"job_timeout": timeout}
    return s


@pytest.mark.asyncio
async def test_run_sync_job_skips_when_disabled():
    s = _make_scheduler()
    with (
        patch(
            "app.plugins.builtin.fongmi.scheduler.config_manager.get_fongmi_config",
            return_value={"enabled": False},
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.fongmi_sync_service.run_sync",
            new=AsyncMock(),
        ) as run_sync,
    ):
        await s._run_sync_job()
    run_sync.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_sync_job_success_notifies_summary():
    s = _make_scheduler()
    result = SimpleNamespace(
        synced_count=2, skipped_count=1, error_count=1, discovered_devices=3
    )
    with (
        patch(
            "app.plugins.builtin.fongmi.scheduler.config_manager.get_fongmi_config",
            return_value={"enabled": True},
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.fongmi_sync_service.run_sync",
            new=AsyncMock(return_value=result),
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.notify_batch_sync_summary"
        ) as notify_summary,
    ):
        await s._run_sync_job()

    notify_summary.assert_called_once_with(
        "fongmi",
        total=4,
        succeeded=2,
        failed=1,
        skipped=1,
        discovered_devices=3,
    )


@pytest.mark.asyncio
async def test_run_sync_job_timeout_notifies_failure():
    s = _make_scheduler(timeout=1)
    with (
        patch(
            "app.plugins.builtin.fongmi.scheduler.config_manager.get_fongmi_config",
            return_value={"enabled": True},
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.fongmi_sync_service.run_sync",
            new=AsyncMock(side_effect=asyncio.TimeoutError()),
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.notify_scheduler_failure"
        ) as notify_fail,
    ):
        await s._run_sync_job()

    notify_fail.assert_called_once_with("fongmi", "定时同步超时 (1 秒)", timeout=True)


@pytest.mark.asyncio
async def test_run_sync_job_exception_notifies_failure():
    s = _make_scheduler()
    with (
        patch(
            "app.plugins.builtin.fongmi.scheduler.config_manager.get_fongmi_config",
            return_value={"enabled": True},
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.fongmi_sync_service.run_sync",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch(
            "app.plugins.builtin.fongmi.scheduler.notify_scheduler_failure"
        ) as notify_fail,
    ):
        await s._run_sync_job()

    notify_fail.assert_called_once_with("fongmi", "boom")

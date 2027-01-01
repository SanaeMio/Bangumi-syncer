"""飞牛 / fongmi 同步重入保护测试。"""

from __future__ import annotations

import pytest

from app.plugins.builtin.feiniu.sync_service import FeiniuSyncService
from app.plugins.builtin.fongmi.sync_service import FongmiSyncService


@pytest.mark.asyncio
async def test_feiniu_run_sync_skips_when_already_running():
    service = FeiniuSyncService()
    service._sync_in_progress = True
    result = await service.run_sync()
    assert result.success is True
    assert result.skipped_due_to_overlap is True


@pytest.mark.asyncio
async def test_fongmi_run_sync_skips_when_already_running():
    service = FongmiSyncService()
    service._sync_in_progress = True
    result = await service.run_sync()
    assert result.success is True
    assert result.skipped_due_to_overlap is True

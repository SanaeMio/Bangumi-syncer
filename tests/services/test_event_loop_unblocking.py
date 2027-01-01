"""异步路径去阻塞回归测试：阻塞的同步操作不应冻结事件循环。"""

from __future__ import annotations

import asyncio
import threading
import time
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps, sync as sync_api
from app.plugins.builtin.feiniu import scheduler as feiniu_mod


@pytest.mark.asyncio
async def test_test_match_runs_blocking_handler_in_thread():
    """同步匹配阻塞时，事件循环仍能调度其他协程。"""
    app = FastAPI()
    app.include_router(sync_api.router)

    async def mock_user():
        return {"username": "admin"}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user

    started = threading.Event()
    release = threading.Event()

    def blocking_match(item):
        started.set()
        release.wait(timeout=2.0)
        return {"steps": []}

    try:
        with patch("app.api.sync.sync_service.test_match", side_effect=blocking_match):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                t0 = time.monotonic()
                req_task = asyncio.create_task(
                    client.post("/api/test-match", json={"title": "测试番剧"})
                )
                started_ok = await asyncio.to_thread(started.wait, 1.0)
                assert started_ok
                # 同步 handler 仍在阻塞时，事件循环应能继续调度其他协程
                await asyncio.wait_for(asyncio.sleep(0.02), timeout=0.5)
                elapsed = time.monotonic() - t0
                release.set()
                resp = await req_task
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert elapsed < 1.0


@pytest.mark.asyncio
async def test_scheduler_failure_notification_does_not_block_event_loop(monkeypatch):
    """调度器发送通知（可能含慢 Webhook/SMTP）时应在线程中执行。"""
    scheduler = feiniu_mod.FeiniuScheduler()
    monkeypatch.setattr(scheduler, "_is_enabled", lambda: True)

    async def failing_sync():
        raise RuntimeError("boom")

    started = threading.Event()
    release = threading.Event()

    def blocking_notify(*args, **kwargs):
        started.set()
        release.wait(timeout=2.0)

    monkeypatch.setattr(feiniu_mod.feiniu_sync_service, "run_sync", failing_sync)
    monkeypatch.setattr(feiniu_mod, "notify_scheduler_failure", blocking_notify)

    t0 = time.monotonic()
    task = asyncio.create_task(scheduler._run_sync_job())
    started_ok = await asyncio.to_thread(started.wait, 1.0)
    assert started_ok
    await asyncio.wait_for(asyncio.sleep(0.02), timeout=0.5)
    elapsed = time.monotonic() - t0
    release.set()
    await task

    assert elapsed < 1.0

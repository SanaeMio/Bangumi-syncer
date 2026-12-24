"""后台任务注册中心测试：注册、取消、等待与跨事件循环清理。"""

from __future__ import annotations

import asyncio

import pytest

from app.core import background_tasks as bt


@pytest.fixture(autouse=True)
def _clean_background_tasks():
    bt._background_tasks.clear()
    yield
    bt._background_tasks.clear()


@pytest.mark.asyncio
async def test_register_background_task_tracks_and_auto_discards():
    async def work() -> int:
        return 42

    task = bt.register_background_task(work())
    assert task in bt._background_tasks
    assert await task == 42
    await asyncio.sleep(0)
    assert task not in bt._background_tasks


@pytest.mark.asyncio
async def test_cancel_all_cancels_tasks_in_current_loop():
    started = asyncio.Event()

    async def work() -> None:
        started.set()
        await asyncio.sleep(10)

    task = bt.register_background_task(work())
    await started.wait()
    bt.cancel_all()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_cancel_all_without_running_loop_still_cancels():
    loop = asyncio.new_event_loop()
    try:

        async def work() -> None:
            await asyncio.sleep(10)

        task = loop.create_task(work())
        bt._background_tasks.add(task)
        bt.cancel_all()
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
        assert task.cancelled()
    finally:
        loop.close()


@pytest.mark.asyncio
async def test_wait_all_empty_is_noop():
    await bt.wait_all()
    assert bt._background_tasks == set()


@pytest.mark.asyncio
async def test_wait_all_waits_for_tasks_and_clears():
    async def work(i: int) -> int:
        await asyncio.sleep(0.01)
        return i

    t1 = bt.register_background_task(work(1))
    t2 = bt.register_background_task(work(2))
    await bt.wait_all()
    assert t1.result() == 1
    assert t2.result() == 2
    assert bt._background_tasks == set()


@pytest.mark.asyncio
async def test_wait_all_timeout_cancels_pending_tasks():
    started = asyncio.Event()

    async def slow() -> None:
        started.set()
        await asyncio.sleep(10)

    task = bt.register_background_task(slow())
    await started.wait()
    await bt.wait_all(timeout=0.01)
    assert task.cancelled()
    assert bt._background_tasks == set()


def test_wait_all_clears_done_and_other_loop_tasks():
    other_loop = asyncio.new_event_loop()
    try:

        async def slow() -> None:
            await asyncio.sleep(10)

        foreign = other_loop.create_task(slow())

        async def check() -> None:
            async def quick() -> None:
                await asyncio.sleep(0)

            done = asyncio.create_task(quick())
            await done
            bt._background_tasks.add(done)
            bt._background_tasks.add(foreign)

            await bt.wait_all()
            assert not foreign.cancelled()
            assert bt._background_tasks == set()

        asyncio.run(check())
        foreign.cancel()
        other_loop.run_until_complete(asyncio.gather(foreign, return_exceptions=True))
    finally:
        other_loop.close()

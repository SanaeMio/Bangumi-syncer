"""同步 API SSE 流与仪表盘快照补充测试。"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api import sync as sync_api
from app.models.sync import CustomItem, SyncResponse


class _FakeRequest:
    def __init__(self, disconnected: list[bool]):
        self._disconnected = list(disconnected)

    async def is_disconnected(self) -> bool:
        return self._disconnected.pop(0) if self._disconnected else True


def test_dashboard_snapshot_builds_signature_and_payload():
    with (
        patch.object(
            sync_api.sync_service, "get_sync_stats", return_value={"total_syncs": 3}
        ),
        patch.object(
            sync_api.sync_service,
            "get_heatmap_stats",
            return_value=[{"date": "2026-12-24", "count": 2}],
        ),
        patch.object(
            sync_api.sync_service,
            "get_sync_records",
            return_value={"records": [{"id": 1, "status": "success"}]},
        ) as get_records,
    ):
        snapshot = sync_api._build_dashboard_snapshot()

    get_records.assert_called_once()
    assert snapshot["payload"]["stats"] == {"total_syncs": 3}
    assert snapshot["payload"]["heatmap"] == [{"date": "2026-12-24", "count": 2}]
    assert snapshot["signature"] == (3, None, None, None, 2, ((1, "success"),))


def test_dashboard_stream_slot_limit_and_release():
    sync_api._dashboard_stream_connections.clear()
    try:
        assert sync_api._acquire_dashboard_stream_slot("u1") is True
        assert sync_api._dashboard_stream_connections["u1"] == 1
        sync_api._release_dashboard_stream_slot("u1")
        assert "u1" not in sync_api._dashboard_stream_connections
        # 计数扣到负数也清理 key
        sync_api._release_dashboard_stream_slot("missing")
        assert "missing" not in sync_api._dashboard_stream_connections
    finally:
        sync_api._dashboard_stream_connections.clear()


@pytest.mark.asyncio
async def test_stream_dashboard_stats_emits_change_and_releases_slot():
    sync_api._dashboard_stream_connections.clear()
    request = _FakeRequest([False, True])
    snapshot = {"signature": ("s1",), "payload": {"stats": {"n": 1}}}
    with (
        patch.object(sync_api, "_build_dashboard_snapshot", return_value=snapshot),
        patch.object(sync_api, "DASHBOARD_STREAM_INTERVAL", 0),
    ):
        response = await sync_api.stream_dashboard_stats(
            request, current_user={"username": "u1"}
        )
        items = []
        async for item in response.body_iterator:
            items.append(item)

    assert items
    assert "u1" not in sync_api._dashboard_stream_connections


@pytest.mark.asyncio
async def test_stream_dashboard_stats_snapshot_error_skips_emit():
    sync_api._dashboard_stream_connections.clear()
    request = _FakeRequest([False, True])
    with (
        patch.object(
            sync_api, "_build_dashboard_snapshot", side_effect=RuntimeError("boom")
        ),
        patch.object(sync_api, "DASHBOARD_STREAM_INTERVAL", 0),
    ):
        response = await sync_api.stream_dashboard_stats(
            request, current_user={"username": "u2"}
        )
        items = []
        async for item in response.body_iterator:
            items.append(item)

    assert items == []
    assert "u2" not in sync_api._dashboard_stream_connections


@pytest.mark.asyncio
async def test_stream_dashboard_stats_over_limit_returns_429():
    sync_api._dashboard_stream_connections.clear()
    try:
        with patch.object(sync_api, "DASHBOARD_STREAM_MAX_PER_USER", 1):
            assert sync_api._acquire_dashboard_stream_slot("u3") is True
            with pytest.raises(HTTPException) as exc:
                await sync_api.stream_dashboard_stats(
                    _FakeRequest([]), current_user={"username": "u3"}
                )
            assert exc.value.status_code == 429
    finally:
        sync_api._dashboard_stream_connections.clear()


async def _fake_wait_for(coro, timeout):
    coro.close()
    await asyncio.sleep(0)
    raise asyncio.TimeoutError


async def _fake_to_thread(fn, *args, **kwargs):
    await asyncio.sleep(0)
    return fn(*args, **kwargs)


@pytest.mark.asyncio
async def test_retry_stream_emits_start_ping_and_done():
    record = {"id": 1, "status": "error", "source": "plex"}
    item = CustomItem(
        title="测试",
        season=1,
        episode=1,
        release_date="2024-01-01",
        user_name="u1",
        source="retry-plex",
    )
    result = SyncResponse(
        status="success", message="ok", data={"match_method": "api_search"}
    )
    with (
        patch.object(
            sync_api.sync_service, "get_sync_record_by_id", return_value=record
        ),
        patch.object(sync_api, "_build_retry_item", return_value=item),
        patch.object(sync_api, "_finalize_retry") as finalize,
        patch.object(sync_api.sync_service, "sync_custom_item", return_value=result),
        patch.object(sync_api, "new_retry_sync_run_id", return_value="run1"),
        patch.object(sync_api.asyncio, "wait_for", side_effect=_fake_wait_for),
        patch.object(sync_api.asyncio, "to_thread", side_effect=_fake_to_thread),
    ):
        response = await sync_api.retry_sync_record_stream(
            1, request=MagicMock(), current_user={"username": "u1"}
        )
        items = []
        async for event in response.body_iterator:
            items.append(str(event))

    finalize.assert_called_once()
    joined = "\n".join(items)
    assert "start" in joined
    assert "done" in joined


@pytest.mark.asyncio
async def test_retry_stream_error_event():
    record = {"id": 1, "status": "error", "source": "plex"}
    item = CustomItem(
        title="测试",
        season=1,
        episode=1,
        release_date="2024-01-01",
        user_name="u1",
        source="retry-plex",
    )
    with (
        patch.object(
            sync_api.sync_service, "get_sync_record_by_id", return_value=record
        ),
        patch.object(sync_api, "_build_retry_item", return_value=item),
        patch.object(
            sync_api.sync_service,
            "sync_custom_item",
            side_effect=RuntimeError("retry failed"),
        ),
        patch.object(sync_api, "new_retry_sync_run_id", return_value="run2"),
        patch.object(sync_api.asyncio, "wait_for", side_effect=_fake_wait_for),
        patch.object(sync_api.asyncio, "to_thread", side_effect=_fake_to_thread),
    ):
        response = await sync_api.retry_sync_record_stream(
            1, request=MagicMock(), current_user={"username": "u1"}
        )
        items = []
        async for event in response.body_iterator:
            items.append(str(event))

    joined = "\n".join(items)
    assert "start" in joined
    assert "error" in joined


@pytest.mark.asyncio
async def test_retry_stream_validation_errors():
    with patch.object(
        sync_api.sync_service, "get_sync_record_by_id", return_value=None
    ):
        with pytest.raises(HTTPException) as exc:
            await sync_api.retry_sync_record_stream(
                1, request=MagicMock(), current_user={"username": "u1"}
            )
        assert exc.value.status_code == 404

    with patch.object(
        sync_api.sync_service,
        "get_sync_record_by_id",
        return_value={"id": 1, "status": "success"},
    ):
        with pytest.raises(HTTPException) as exc:
            await sync_api.retry_sync_record_stream(
                1, request=MagicMock(), current_user={"username": "u1"}
            )
        assert exc.value.status_code == 400

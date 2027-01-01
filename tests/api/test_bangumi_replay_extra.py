"""Bangumi Replay API 用户隔离与异常分支补充测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.plugins.builtin.bangumi_replay import api


@pytest.fixture
def app_auth():
    app = FastAPI()
    app.include_router(api.router)

    async def mock_user():
        return {"username": "alice", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


def _client(app, user_override=None):
    if user_override is not None:

        async def mock_user():
            return user_override

        app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class TestResolveUserFilter:
    def test_auth_disabled_and_single_user(self):
        assert api._resolve_user_filter({"auth_disabled": True}) is None
        with patch("app.core.accounts.count_bangumi_accounts", return_value=1):
            assert api._resolve_user_filter({"username": "alice"}) is None

    def test_count_accounts_exception_returns_none(self):
        with patch(
            "app.core.accounts.count_bangumi_accounts",
            side_effect=RuntimeError("db down"),
        ):
            assert api._resolve_user_filter({"username": "alice"}) is None

    def test_multi_user_mapped_and_unmapped(self):
        with (
            patch("app.core.accounts.count_bangumi_accounts", return_value=2),
            patch(
                "app.core.accounts.get_user_mappings",
                return_value={"alice": ["bangumi-a"]},
            ),
        ):
            assert api._resolve_user_filter({"username": "alice"}) == "alice"
            assert (
                api._resolve_user_filter({"username": "nobody"})
                == api._SENTINEL_NO_ACCESS
            )
            assert api._resolve_user_filter({"username": ""}) == api._SENTINEL_NO_ACCESS

    def test_filter_kwargs(self):
        assert api._filter_kwargs(None) == {}
        assert api._filter_kwargs("alice") == {"user_name": "alice"}


class TestReplayApiBranches:
    @pytest.mark.asyncio
    async def test_status_queue_and_item_errors(self, app_auth):
        with patch(
            "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
        ) as sched:
            sched.get_status.side_effect = RuntimeError("status boom")
            async with _client(app_auth) as ac:
                r = await ac.get("/api/bangumi_replay/status")
        assert r.status_code == 500 and "status boom" in r.json()["detail"]

        db = MagicMock()
        db.get_pending_sync_queue.side_effect = RuntimeError("queue boom")
        db.get_pending_sync_record_by_id.side_effect = RuntimeError("item boom")
        with patch.object(api, "database_manager", db):
            async with _client(app_auth) as ac:
                rq = await ac.get("/api/bangumi_replay/queue")
                ri = await ac.get("/api/bangumi_replay/queue/1")
        assert rq.status_code == 500 and "queue boom" in rq.json()["detail"]
        assert ri.status_code == 500 and "item boom" in ri.json()["detail"]

    @pytest.mark.asyncio
    async def test_replay_batch_error(self, app_auth):
        svc = MagicMock()
        svc.replay_pending_batch.side_effect = RuntimeError("batch boom")
        with patch("app.services.sync_service.sync_service", svc):
            async with _client(app_auth) as ac:
                r = await ac.post("/api/bangumi_replay/replay")
        assert r.status_code == 500 and "batch boom" in r.json()["detail"]

    @pytest.mark.asyncio
    async def test_replay_single_error_and_unreachable_and_warning(self, app_auth):
        db = MagicMock()
        db.get_pending_sync_record_by_id.return_value = {"id": 1}
        svc = MagicMock()

        # 记录不存在 404
        db.get_pending_sync_record_by_id.return_value = None
        with (
            patch.object(api, "database_manager", db),
            patch("app.services.sync_service.sync_service", svc),
        ):
            async with _client(app_auth) as ac:
                not_found = await ac.post("/api/bangumi_replay/replay/1")
        assert not_found.status_code == 404

        db.get_pending_sync_record_by_id.return_value = {"id": 1}
        # 失败且原因为不可达：不写 error message
        svc.replay_pending_item.return_value = {
            "success": False,
            "message": "API 不可达",
            "should_mark_synced": False,
        }
        with (
            patch.object(api, "database_manager", db),
            patch.object(
                api.asyncio,
                "to_thread",
                new=AsyncMock(return_value=svc.replay_pending_item.return_value),
            ),
        ):
            async with _client(app_auth) as ac:
                unreachable = await ac.post("/api/bangumi_replay/replay/1")
        assert unreachable.status_code == 200
        db.update_pending_sync_error_message.assert_not_called()

        # 失败普通原因：写 error message
        svc.replay_pending_item.return_value = {
            "success": False,
            "message": "boom",
            "should_mark_synced": False,
        }
        with (
            patch.object(api, "database_manager", db),
            patch.object(
                api.asyncio,
                "to_thread",
                new=AsyncMock(return_value=svc.replay_pending_item.return_value),
            ),
        ):
            async with _client(app_auth) as ac:
                fail = await ac.post("/api/bangumi_replay/replay/1")
        assert fail.status_code == 200
        db.update_pending_sync_error_message.assert_called_once_with(1, "boom")

        # 成功但回写 sync_records 失败：仅告警，仍返回 success
        db.update_pending_sync_error_message.reset_mock()
        result = {
            "success": True,
            "message": "ok",
            "should_mark_synced": True,
            "sync_record_id": 9,
        }
        db.update_sync_record_status.side_effect = RuntimeError("write warn")
        with (
            patch.object(api, "database_manager", db),
            patch.object(api.asyncio, "to_thread", new=AsyncMock(return_value=result)),
        ):
            async with _client(app_auth) as ac:
                ok = await ac.post("/api/bangumi_replay/replay/1")
        assert ok.status_code == 200 and ok.json()["data"]["success"] is True
        db.mark_pending_sync_synced.assert_called_with(1)

        # sync service 异常 -> 500
        with (
            patch.object(api, "database_manager", db),
            patch.object(
                api.asyncio,
                "to_thread",
                new=AsyncMock(side_effect=RuntimeError("svc boom")),
            ),
        ):
            async with _client(app_auth) as ac:
                err = await ac.post("/api/bangumi_replay/replay/1")
        assert err.status_code == 500 and "svc boom" in err.json()["detail"]

    @pytest.mark.asyncio
    async def test_delete_queue_item_and_probe(self, app_auth):
        db = MagicMock()
        db.delete_pending_sync_record.return_value = False
        with patch.object(api, "database_manager", db):
            async with _client(app_auth) as ac:
                r404 = await ac.delete("/api/bangumi_replay/queue/1")
        assert r404.status_code == 404

        db.delete_pending_sync_record.side_effect = RuntimeError("del boom")
        with patch.object(api, "database_manager", db):
            async with _client(app_auth) as ac:
                r500 = await ac.delete("/api/bangumi_replay/queue/1")
        assert r500.status_code == 500

        with patch(
            "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
        ) as sched:
            sched._probe_api = AsyncMock(return_value=False)
            async with _client(app_auth) as ac:
                probe = await ac.post("/api/bangumi_replay/probe")
        assert probe.status_code == 200
        assert probe.json()["data"]["reachable"] is False
        assert "不可达" in probe.json()["data"]["message"]

        with patch(
            "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
        ) as sched:
            sched._probe_api = AsyncMock(side_effect=RuntimeError("probe boom"))
            async with _client(app_auth) as ac:
                perr = await ac.post("/api/bangumi_replay/probe")
        assert perr.status_code == 500

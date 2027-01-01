"""sync_service：API 不可达时的降级入队测试

验证：
1. mark_episode_watched 抛 _PendingSyncQueued 时，retry 层捕获并返回 MARK_QUEUED(-1)
2. 配置 enabled=false 时，_PendingSyncQueued 不被吞掉，正常向上抛
3. collection.mark_episode_watched 在 _api_unreachable=True 时直接抛 _PendingSyncQueued
4. BangumiApi.is_api_unreachable 的 TTL 过期逻辑
"""

import time
from typing import Any, cast
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.models.sync import CustomItem
from app.services.sync_service import SyncService
from app.services.sync_service.retry import MARK_QUEUED
from app.utils.bangumi_api import BangumiApi
from app.utils.bangumi_api.collection import _PendingSyncQueued


class TestRetryMarkEpisodeQueueing:
    """_retry_mark_episode 在 API 不可达时入队"""

    def test_returns_mark_queued_when_pending_sync_raised(self):
        """enabled=true + 抛 _PendingSyncQueued → 返回 MARK_QUEUED"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.username = "bangumi_account_a"  # Bangumi 账号名，不应被入队使用
        bgm.mark_episode_watched.side_effect = _PendingSyncQueued(
            subject_id=123, ep_id=456, reason="api_unreachable"
        )

        with (
            patch(
                "app.services.sync_service.retry.is_replay_enabled", return_value=True
            ),
            patch.object(svc, "_enqueue_pending_sync") as mock_enqueue,
        ):
            status = svc._retry_mark_episode(
                bgm,
                "123",
                "456",
                queue_payload={
                    "title": "测试",
                    "season": 1,
                    "episode": 1,
                    "user_name": "plex_user_b",  # 媒体库用户名
                },
            )

        assert status == MARK_QUEUED
        mock_enqueue.assert_called_once()
        # 验证传入 enqueue 的参数
        call_kwargs = mock_enqueue.call_args
        assert call_kwargs.kwargs["subject_id"] == 123
        assert call_kwargs.kwargs["ep_id"] == 456
        assert call_kwargs.kwargs["reason"] == "api_unreachable"
        # payload 必须原样透传（user_name 由 _enqueue_pending_sync 内部从 payload 读取，
        # 不使用 Bangumi 账号名；具体校验见 TestEnqueuePendingSyncUserName）
        assert call_kwargs.kwargs["payload"]["user_name"] == "plex_user_b"

    def test_raises_when_replay_disabled(self):
        """enabled=false + 抛 _PendingSyncQueued → 正常向上抛"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.mark_episode_watched.side_effect = _PendingSyncQueued(
            subject_id=123, ep_id=456
        )

        with patch(
            "app.services.sync_service.retry.is_replay_enabled", return_value=False
        ):
            with pytest.raises(_PendingSyncQueued):
                svc._retry_mark_episode(
                    bgm, "123", "456", queue_payload={"title": "测试"}
                )

    def test_raises_when_no_payload(self):
        """未传 queue_payload 时即使 enabled=true 也向上抛"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.mark_episode_watched.side_effect = _PendingSyncQueued(
            subject_id=123, ep_id=456
        )

        with patch(
            "app.services.sync_service.retry.is_replay_enabled", return_value=True
        ):
            with pytest.raises(_PendingSyncQueued):
                svc._retry_mark_episode(bgm, "123", "456")


class TestMarkEpisodeWatchedDegradation:
    """collection.mark_episode_watched 的降级行为"""

    def test_raises_pending_sync_queued_when_api_unreachable(self):
        """_api_unreachable=True 时直接抛 _PendingSyncQueued，不发请求"""
        api = BangumiApi.__new__(BangumiApi)
        # 跳过 __init__，手动设置必要属性
        api._api_unreachable = True
        api._api_unreachable_until = time.time() + 300

        with patch.object(api, "is_api_unreachable", return_value=True):
            with pytest.raises(_PendingSyncQueued) as exc_info:
                api.mark_episode_watched(subject_id=123, ep_id=456)

        assert exc_info.value.subject_id == 123
        assert exc_info.value.ep_id == 456
        assert exc_info.value.reason == "api_unreachable"

    def test_proceeds_when_api_reachable(self):
        """_api_unreachable=False 时正常调用 _do_mark_episode_watched"""
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = False

        with (
            patch.object(api, "is_api_unreachable", return_value=False),
            patch.object(api, "_do_mark_episode_watched", return_value=1) as mock_do,
        ):
            result = api.mark_episode_watched(subject_id=123, ep_id=456)

        assert result == 1
        mock_do.assert_called_once_with(123, 456)


class TestApiUnreachableTtl:
    """BangumiApi 不可达标记的 TTL 逻辑"""

    def test_returns_false_when_never_marked(self):
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = False
        api._api_unreachable_until = 0.0
        assert api.is_api_unreachable() is False

    def test_returns_true_within_ttl(self):
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = True
        api._api_unreachable_until = time.time() + 300
        assert api.is_api_unreachable() is True

    def test_returns_false_after_ttl_expiry(self):
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = True
        api._api_unreachable_until = time.time() - 1  # 已过期
        # 调用一次后应清除标记
        assert api.is_api_unreachable() is False
        assert api._api_unreachable is False

    def test_mark_unreachable_sets_ttl(self):
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = False
        api._api_unreachable_until = 0.0

        with patch("app.utils.bangumi_api.config_manager.get", return_value=300):
            api.mark_api_unreachable()

        assert api._api_unreachable is True
        assert api._api_unreachable_until > time.time()

    def test_mark_reachable_clears_flag(self):
        api = BangumiApi.__new__(BangumiApi)
        api._api_unreachable = True
        api._api_unreachable_until = time.time() + 300

        api.mark_api_reachable()

        assert api._api_unreachable is False
        assert api._api_unreachable_until == 0.0


class TestPendingSyncQueuedException:
    """_PendingSyncQueued 异常类的属性与字符串表示"""

    def test_attributes_preserved(self):
        cause = httpx.ConnectError("connection refused")
        exc = _PendingSyncQueued(
            subject_id=123, ep_id=456, reason="connect_error", cause=cause
        )
        assert exc.subject_id == 123
        assert exc.ep_id == 456
        assert exc.reason == "connect_error"
        assert exc.cause is cause

    def test_default_reason(self):
        exc = _PendingSyncQueued(subject_id=1, ep_id=2)
        assert exc.reason == "api_unreachable"
        assert exc.cause is None

    def test_str_contains_subject_and_ep(self):
        exc = _PendingSyncQueued(subject_id=42, ep_id=99, reason="http_503")
        s = str(exc)
        assert "42" in s
        assert "99" in s
        assert "http_503" in s


class TestEnqueuePendingSyncUserName:
    """_enqueue_pending_sync 必须用 payload 里的媒体库用户名（而非 Bangumi 账号名）"""

    def test_uses_payload_user_name_not_bangumi_username(self):
        from app.services.sync_service import SyncService

        payload = {
            "title": "测试番剧",
            "season": 2,
            "episode": 5,
            "user_name": "plex_user_b",  # 媒体库用户名
            "source": "plex",
            "media_type": "episode",
        }

        with (
            patch("app.core.database.database_manager") as mock_db,
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ) as mock_sched,
        ):
            SyncService._enqueue_pending_sync(
                subject_id=123,
                ep_id=456,
                reason="api_unreachable",
                last_error="timeout",
                payload=payload,
            )

        mock_db.enqueue_pending_sync.assert_called_once()
        call_kwargs = mock_db.enqueue_pending_sync.call_args.kwargs
        assert call_kwargs["user_name"] == "plex_user_b"
        assert call_kwargs["title"] == "测试番剧"
        assert call_kwargs["season"] == 2
        assert call_kwargs["episode"] == 5
        assert call_kwargs["source"] == "plex"
        assert call_kwargs["subject_id"] == "123"
        assert call_kwargs["episode_id"] == "456"
        # 入队后应立即触发补发调度器
        mock_sched.trigger_immediate_run.assert_called_once()

    def test_falls_back_to_empty_string_when_payload_missing_user_name(self):
        from app.services.sync_service import SyncService

        payload = {"title": "测试", "season": 1, "episode": 1}

        with (
            patch("app.core.database.database_manager") as mock_db,
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ),
        ):
            SyncService._enqueue_pending_sync(
                subject_id=1,
                ep_id=2,
                reason="api_unreachable",
                last_error="",
                payload=payload,
            )

        call_kwargs = mock_db.enqueue_pending_sync.call_args.kwargs
        # 缺失时回退为空串，而不是 Bangumi 账号名
        assert call_kwargs["user_name"] == ""

    def test_trigger_failure_does_not_raise(self):
        """trigger_immediate_run 抛异常时不应影响入队流程"""
        from app.services.sync_service import SyncService

        payload = {"title": "x", "season": 1, "episode": 1, "user_name": "u"}

        with (
            patch("app.core.database.database_manager") as mock_db,
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ) as mock_sched,
        ):
            mock_sched.trigger_immediate_run.side_effect = RuntimeError("boom")
            # 不应抛出
            SyncService._enqueue_pending_sync(
                subject_id=1,
                ep_id=None,
                reason="api_unreachable",
                last_error="",
                payload=payload,
            )

        mock_db.enqueue_pending_sync.assert_called_once()


class TestReplayPendingItemSyncRecordId:
    """replay_pending_item 返回 sync_record_id 字段"""

    def test_returns_sync_record_id_from_record(self):
        """补发成功时返回值带 sync_record_id（来自 pending_sync_queue 行）"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        record = {
            "id": 1,
            "user_name": "user1",
            "subject_id": "123",
            "episode_id": "456",
            "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
            '"release_date": "2024-01-01", "user_name": "user1", '
            '"source": "plex", "media_type": "episode"}',
            "source": "plex",
            "sync_record_id": 88,
        }

        with (
            patch.object(svc, "_get_bangumi_api_for_user") as mock_get_bgm,
            patch.object(svc, "_retry_mark_episode", return_value=1),
        ):
            mock_bgm = MagicMock()
            mock_bgm.mark_api_reachable = MagicMock()
            mock_get_bgm.return_value = mock_bgm

            result = svc.replay_pending_item(record)

        assert result["success"] is True
        assert result["sync_record_id"] == 88

    def test_returns_none_sync_record_id_when_missing(self):
        """旧数据无 sync_record_id 字段时返回 None"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        record = {
            "id": 1,
            "user_name": "user1",
            "subject_id": "123",
            "episode_id": "456",
            "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
            '"release_date": "2024-01-01", "user_name": "user1", '
            '"source": "plex", "media_type": "episode"}',
            "source": "plex",
            "sync_record_id": None,  # 旧数据
        }

        with (
            patch.object(svc, "_get_bangumi_api_for_user") as mock_get_bgm,
            patch.object(svc, "_retry_mark_episode", return_value=1),
        ):
            mock_bgm = MagicMock()
            mock_bgm.mark_api_reachable = MagicMock()
            mock_get_bgm.return_value = mock_bgm

            result = svc.replay_pending_item(record)

        assert result["success"] is True
        assert result["sync_record_id"] is None


class TestReplayPendingBatchWriteback:
    """replay_pending_batch 在补发成功/放弃时回写 sync_records 状态"""

    def test_writeback_success_on_replay_success(self):
        """补发成功时回写 sync_records: queued → retried（与手动重试/候选确认补发统一）"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        records = [
            {
                "id": 1,
                "user_name": "user1",
                "subject_id": "123",
                "episode_id": "456",
                "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
                '"user_name": "user1", "source": "plex", "media_type": "episode"}',
                "source": "plex",
                "attempts": 0,
                "sync_record_id": 100,
            }
        ]

        with (
            patch(
                "app.services.sync_service.config_manager.get",
                return_value=50,
            ),
            patch(
                "app.services.sync_service.database_manager.fetch_pending_sync",
                return_value=records,
            ),
            patch.object(svc, "replay_pending_item") as mock_item,
            patch(
                "app.services.sync_service.database_manager.mark_pending_sync_synced"
            ) as mock_mark,
            patch(
                "app.services.sync_service.database_manager.update_sync_record_status"
            ) as mock_update,
        ):
            mock_item.return_value = {
                "success": True,
                "message": "补发成功 mark_status=1",
                "should_mark_synced": True,
                "mark_status": 1,
                "sync_record_id": 100,
            }

            stats = svc.replay_pending_batch(limit=10)

        assert stats["success"] == 1
        mock_mark.assert_called_once_with(1)
        mock_update.assert_called_once()
        call_args = mock_update.call_args
        assert call_args.args[0] == 100  # sync_record_id
        assert call_args.args[1] == "retried"

    def test_writeback_error_on_abandoned(self):
        """补发超过 max_attempts 时回写 sync_records: queued → error"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        records = [
            {
                "id": 1,
                "user_name": "user1",
                "subject_id": "123",
                "episode_id": "456",
                "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
                '"user_name": "user1", "source": "plex", "media_type": "episode"}',
                "source": "plex",
                "attempts": 49,  # 已达上限-1
                "sync_record_id": 200,
            }
        ]

        # 模拟配置：max_attempts=50, threshold=3
        def config_get_side_effect(section, key, fallback=None):
            if key == "max_attempts":
                return 50
            if key == "replay_unreachable_threshold":
                return 3
            return fallback

        with (
            patch(
                "app.services.sync_service.config_manager.get",
                side_effect=config_get_side_effect,
            ),
            patch(
                "app.services.sync_service.database_manager.fetch_pending_sync",
                return_value=records,
            ),
            patch.object(svc, "replay_pending_item") as mock_item,
            patch(
                "app.services.sync_service.database_manager.increment_pending_sync_attempts"
            ),
            patch(
                "app.services.sync_service.database_manager.mark_pending_sync_abandoned"
            ) as mock_abandon,
            patch(
                "app.services.sync_service.database_manager.update_sync_record_status"
            ) as mock_update,
        ):
            mock_item.return_value = {
                "success": False,
                "message": "标记失败: 401 Unauthorized",
                "should_mark_synced": False,
                "sync_record_id": 200,
            }

            stats = svc.replay_pending_batch(limit=10)

        assert stats["failed"] == 1
        mock_abandon.assert_called_once()
        mock_update.assert_called_once()
        call_args = mock_update.call_args
        assert call_args.args[0] == 200  # sync_record_id
        assert call_args.args[1] == "error"

    def test_skip_writeback_when_sync_record_id_none(self):
        """旧数据 sync_record_id 为 None 时跳过回写"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        records = [
            {
                "id": 1,
                "user_name": "user1",
                "subject_id": "123",
                "episode_id": "456",
                "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
                '"user_name": "user1", "source": "plex", "media_type": "episode"}',
                "source": "plex",
                "attempts": 0,
                "sync_record_id": None,  # 旧数据
            }
        ]

        with (
            patch(
                "app.services.sync_service.config_manager.get",
                return_value=50,
            ),
            patch(
                "app.services.sync_service.database_manager.fetch_pending_sync",
                return_value=records,
            ),
            patch.object(svc, "replay_pending_item") as mock_item,
            patch(
                "app.services.sync_service.database_manager.mark_pending_sync_synced"
            ),
            patch(
                "app.services.sync_service.database_manager.update_sync_record_status"
            ) as mock_update,
        ):
            mock_item.return_value = {
                "success": True,
                "message": "补发成功 mark_status=1",
                "should_mark_synced": True,
                "mark_status": 1,
                "sync_record_id": None,
            }

            stats = svc.replay_pending_batch(limit=10)

        assert stats["success"] == 1
        # sync_record_id 为 None，不应调用 update_sync_record_status
        mock_update.assert_not_called()

    def test_abandoned_immediately_when_unrecoverable_failure(self):
        """should_mark_synced=True 且 success=False 时直接标记 abandoned 并回写 error"""
        from app.services.sync_service import SyncService

        svc = SyncService()
        records = [
            {
                "id": 9,
                "user_name": "user1",
                "subject_id": "",
                "episode_id": None,
                "payload_json": '{"title": "测试", "season": 1, "episode": 1, '
                '"user_name": "user1", "source": "emby", "media_type": "episode"}',
                "source": "emby",
                "attempts": 0,
                "sync_record_id": 300,
            }
        ]

        with (
            patch("app.services.sync_service.config_manager.get", return_value=50),
            patch(
                "app.services.sync_service.database_manager.fetch_pending_sync",
                return_value=records,
            ),
            patch.object(svc, "replay_pending_item") as mock_item,
            patch(
                "app.services.sync_service.database_manager.increment_pending_sync_attempts"
            ) as mock_inc,
            patch(
                "app.services.sync_service.database_manager.mark_pending_sync_abandoned"
            ) as mock_abandon,
            patch(
                "app.services.sync_service.database_manager.update_sync_record_status"
            ) as mock_update,
        ):
            mock_item.return_value = {
                "success": False,
                "message": "未找到匹配的番剧",
                "should_mark_synced": True,
                "sync_record_id": 300,
            }

            stats = svc.replay_pending_batch(limit=10)

        assert stats["failed"] == 1
        mock_inc.assert_not_called()
        mock_abandon.assert_called_once_with(9, reason="未找到匹配的番剧")
        mock_update.assert_called_once()
        assert mock_update.call_args.args[0] == 300
        assert mock_update.call_args.args[1] == "error"


class TestFindMatchingSubjectQuickDegrade:
    """API 不可达 + 补发开启时 _find_matching_subject 入队暂存待恢复后匹配补发"""

    @staticmethod
    def _make_item() -> CustomItem:
        return CustomItem(
            title="测试番剧",
            release_date="2024-01-01",
            season=1,
            episode=3,
            user_name="user1",
            source="plex",
            media_type="episode",
        )

    def test_enqueues_unmatched_when_api_unreachable_and_replay_enabled(self):
        """不可达 + 补发开启 → queued + 落库同步记录 + 入未匹配待同步队列 + 唤醒探测"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.is_api_unreachable.return_value = True

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=True),
            patch("app.services.sync_service.database_manager") as mock_db,
            patch("app.core.database.database_manager") as mock_core_db,
            patch("app.services.sync_service.notification_service") as mock_notify,
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ) as mock_sched,
        ):
            mock_db.log_sync_record.return_value = 77
            subject_id, is_season, err_resp, trace = svc._find_matching_subject(
                self._make_item(), actual_source="plex"
            )

        assert subject_id is None
        assert is_season is False
        assert err_resp is not None
        assert err_resp.status == "queued"
        assert "不可达" in err_resp.message
        mock_find.assert_not_called()
        mock_db.log_sync_record.assert_called_once()
        assert mock_db.log_sync_record.call_args.kwargs["status"] == "queued"
        assert mock_db.log_sync_record.call_args.kwargs["subject_id"] is None
        mock_core_db.enqueue_pending_sync.assert_called_once()
        enqueue_kw = mock_core_db.enqueue_pending_sync.call_args.kwargs
        assert enqueue_kw["subject_id"] == ""
        assert enqueue_kw["episode_id"] is None
        assert enqueue_kw["reason"] == "api_unreachable_unmatched"
        assert enqueue_kw["sync_record_id"] == 77
        assert enqueue_kw["payload"]["title"] == "测试番剧"
        mock_sched.trigger_immediate_run.assert_called_once()
        mock_notify.notify.assert_called_once()
        assert trace.final_status == "queued"

    def test_movie_watching_sets_sync_action_in_queued_payload(self):
        """剧场版在看请求在不可达期入队时，payload 应补齐 sync_action=mark_watching"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.is_api_unreachable.return_value = True
        movie = CustomItem(
            title="剧场版测试",
            release_date="2024-01-01",
            season=1,
            episode=1,
            user_name="user1",
            source="emby",
            media_type="movie",
        )

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=True),
            patch("app.services.sync_service.database_manager") as mock_db,
            patch("app.core.database.database_manager") as mock_core_db,
            patch("app.services.sync_service.notification_service"),
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ),
        ):
            mock_db.log_sync_record.return_value = 88
            subject_id, _, err_resp, _ = svc._find_matching_subject(
                movie, actual_source="emby", is_movie_watching=True
            )

        assert subject_id is None
        assert err_resp is not None
        assert err_resp.status == "queued"
        mock_find.assert_not_called()
        enqueue_kw = mock_core_db.enqueue_pending_sync.call_args.kwargs
        assert enqueue_kw["payload"]["sync_action"] == "mark_watching"

    def test_does_not_skip_when_api_reachable(self):
        """API 可达时走正常匹配链路"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.is_api_unreachable.return_value = False

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=True),
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ),
            # 匹配失败分支会写同步记录 / 发通知，mock 避免真实 I/O
            patch("app.services.sync_service.database_manager"),
            patch("app.services.sync_service.notification_service"),
        ):
            mock_find.return_value = (None, False, None)
            svc._find_matching_subject(self._make_item(), actual_source="plex")

        mock_find.assert_called_once()

    def test_does_not_skip_when_replay_disabled(self):
        """补发关闭时保持原行为（即使不可达也进入匹配）"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.is_api_unreachable.return_value = True

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=False),
            patch("app.services.sync_service.database_manager"),
            patch("app.services.sync_service.notification_service"),
        ):
            mock_find.return_value = (None, False, None)
            svc._find_matching_subject(self._make_item(), actual_source="plex")

        mock_find.assert_called_once()

    def test_does_not_skip_when_no_bangumi_api_instance(self):
        """无可用 BangumiApi 缓存实例时不跳过（保持原行为）"""
        svc = SyncService()

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=None),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=True),
            patch("app.services.sync_service.database_manager"),
            patch("app.services.sync_service.notification_service"),
        ):
            mock_find.return_value = (None, False, None)
            svc._find_matching_subject(self._make_item(), actual_source="plex")

        mock_find.assert_called_once()

    def test_trigger_failure_does_not_raise(self):
        """唤醒探测失败时仍返回 queued，不影响入队流程"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.is_api_unreachable.return_value = True

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_find_subject_id") as mock_find,
            patch("app.services.sync_service.is_replay_enabled", return_value=True),
            patch("app.services.sync_service.database_manager") as mock_db,
            patch("app.core.database.database_manager"),
            patch("app.services.sync_service.notification_service"),
            patch(
                "app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler"
            ) as mock_sched,
        ):
            mock_db.log_sync_record.return_value = 99
            mock_sched.trigger_immediate_run.side_effect = RuntimeError("boom")
            subject_id, _, err_resp, _ = svc._find_matching_subject(
                self._make_item(), actual_source="plex"
            )

        assert subject_id is None
        assert err_resp is not None
        assert err_resp.status == "queued"
        mock_find.assert_not_called()


class TestReplayUnmatchedPendingItem:
    """未匹配待同步任务（subject_id=''）在 API 恢复后的补发行为"""

    @staticmethod
    def _make_record(sync_record_id: int | None = 55) -> dict[str, Any]:
        return {
            "id": 12,
            "user_name": "user1",
            "subject_id": "",
            "episode_id": None,
            "payload_json": '{"title": "恋爱游戏世界对路人角色很不友好", "season": 2, '
            '"episode": 5, "release_date": "2026-08-05", "user_name": "user1", '
            '"source": "emby", "media_type": "episode"}',
            "source": "emby",
            "sync_record_id": sync_record_id,
        }

    def test_replay_unmatched_success_calls_sync_custom_item(self):
        from app.models.sync import SyncResponse

        svc = SyncService()
        mock_bgm = MagicMock()
        mock_bgm.is_api_unreachable.return_value = False

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=mock_bgm),
            patch.object(
                svc,
                "sync_custom_item",
                return_value=SyncResponse(status="success", message="已标记为看过"),
            ) as mock_sync,
        ):
            result = svc.replay_pending_item(self._make_record())

        mock_bgm.mark_api_reachable.assert_called_once()
        mock_sync.assert_called_once()
        assert result["success"] is True
        assert result["should_mark_synced"] is True
        assert result["sync_record_id"] == 55

    def test_replay_unmatched_ignored_marks_synced(self):
        from app.models.sync import SyncResponse

        svc = SyncService()
        mock_bgm = MagicMock()
        mock_bgm.is_api_unreachable.return_value = False

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=mock_bgm),
            patch.object(
                svc,
                "sync_custom_item",
                return_value=SyncResponse(status="ignored", message="幂等跳过"),
            ),
        ):
            result = svc.replay_pending_item(self._make_record())

        assert result["success"] is True
        assert result["should_mark_synced"] is True

    def test_replay_unmatched_queued_with_subject_supersedes_old_row(self):
        """补发期间完成了匹配但写入再次遇不可达 → 清理旧未匹配行并返回仍不可达"""
        from app.models.sync import SyncResponse

        svc = SyncService()
        mock_bgm = MagicMock()
        mock_bgm.is_api_unreachable.return_value = True

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=mock_bgm),
            patch.object(
                svc,
                "sync_custom_item",
                return_value=SyncResponse(
                    status="queued",
                    message="API 不可达已入队",
                    data={"subject_id": "412144", "episode_id": "1702375"},
                ),
            ),
            patch(
                "app.services.sync_service.database_manager.mark_pending_sync_synced"
            ) as mock_mark,
        ):
            result = svc.replay_pending_item(self._make_record())

        mock_mark.assert_called_once_with(12)
        assert result["success"] is False
        assert "不可达" in result["message"]
        assert result["should_mark_synced"] is False

    def test_replay_unmatched_error_while_api_unreachable_keeps_pending(self):
        """补发期间 API 再次不可达导致 error → 返回仍不可达，保留队列等待下次补发"""
        from app.models.sync import SyncResponse

        svc = SyncService()
        mock_bgm = MagicMock()
        mock_bgm.is_api_unreachable.return_value = True

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=mock_bgm),
            patch.object(
                svc,
                "sync_custom_item",
                return_value=SyncResponse(status="error", message="未找到匹配的番剧"),
            ),
        ):
            result = svc.replay_pending_item(self._make_record())

        assert result["success"] is False
        assert "不可达" in result["message"]
        assert result["should_mark_synced"] is False

    def test_replay_unmatched_error_while_api_reachable_marks_unrecoverable(self):
        """API 可达但匹配失败（已写入 error/候选）→ should_mark_synced=True 避免反复刷屏"""
        from app.models.sync import SyncResponse

        svc = SyncService()
        mock_bgm = MagicMock()
        mock_bgm.is_api_unreachable.return_value = False

        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=mock_bgm),
            patch.object(
                svc,
                "sync_custom_item",
                return_value=SyncResponse(status="error", message="未找到匹配的番剧"),
            ),
        ):
            result = svc.replay_pending_item(self._make_record())

        assert result["success"] is False
        assert result["should_mark_synced"] is True
        assert result["message"] == "未找到匹配的番剧"


class TestResetAllApiUnreachableFlags:
    """reset_all_api_unreachable_flags 统一复位缓存实例的不可达标记"""

    def test_resets_only_unreachable_instances(self):
        svc = SyncService()
        api_unreachable = MagicMock()
        api_unreachable.is_api_unreachable.return_value = True
        api_reachable = MagicMock()
        api_reachable.is_api_unreachable.return_value = False
        svc._bangumi_api_cache = {
            "u1": (api_unreachable, {"snapshot": 1}),
            "u2": (api_reachable, {"snapshot": 2}),
        }

        count = svc.reset_all_api_unreachable_flags()

        assert count == 1
        api_unreachable.mark_api_reachable.assert_called_once()
        api_reachable.mark_api_reachable.assert_not_called()

    def test_returns_zero_when_none_unreachable(self):
        svc = SyncService()
        api = MagicMock()
        api.is_api_unreachable.return_value = False
        svc._bangumi_api_cache = cast("Any", {"u1": (api, None)})

        count = svc.reset_all_api_unreachable_flags()

        assert count == 0
        api.mark_api_reachable.assert_not_called()

    def test_returns_zero_when_cache_empty(self):
        svc = SyncService()
        svc._bangumi_api_cache = {}
        assert svc.reset_all_api_unreachable_flags() == 0

    def test_concurrent_cache_write_during_iteration_no_error(self):
        """遍历期间 _bangumi_api_cache 被并发写入不应触发 RuntimeError。

        回归覆盖：reset_all_api_unreachable_flags 由补发调度器线程调用，
        _get_bangumi_api_for_user 由 sync worker 线程调用并写入 cache。
        直接遍历 dict 会在 size 变化时抛 "dictionary changed size during
        iteration"；list() 快照遍历规避此问题。
        """
        svc = SyncService()

        def make_api(unreachable: bool) -> MagicMock:
            api = MagicMock()
            api.is_api_unreachable.return_value = unreachable
            return api

        api1 = make_api(True)
        svc._bangumi_api_cache = {
            "u1": (api1, {"s": 1}),
            "u2": (make_api(False), {"s": 2}),
        }

        # 模拟遍历期间的并发写入：首个实例处理后，另一线程往 cache 写入新条目
        def on_is_unreachable():
            svc._bangumi_api_cache["u3"] = (make_api(True), {"s": 3})
            return True

        api1.is_api_unreachable.side_effect = on_is_unreachable

        # 不应抛 RuntimeError: dictionary changed size during iteration
        count = svc.reset_all_api_unreachable_flags()

        # u1 被复位（u3 在快照之后写入，本轮不遍历到，符合预期）
        assert count == 1
        api1.mark_api_reachable.assert_called_once()

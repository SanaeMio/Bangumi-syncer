"""replay_pending_item / replay_pending_batch 补充分支测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.services.sync_service import SyncService
from app.services.sync_service.retry import MARK_QUEUED
from app.utils.bangumi_api.collection import _PendingSyncQueued


def _record(**over):
    rec = {
        "id": 1,
        "user_name": "u1",
        "subject_id": "123",
        "episode_id": "456",
        "payload_json": (
            '{"title": "测试", "season": 1, "episode": 1, '
            '"release_date": "2024-01-01", "user_name": "u1", '
            '"source": "plex", "media_type": "episode"}'
        ),
        "source": "plex",
        "attempts": 0,
        "sync_record_id": 88,
    }
    rec.update(over)
    return rec


def _bgm():
    bgm = MagicMock()
    bgm.mark_api_reachable = MagicMock()
    return bgm


def test_replay_bad_sync_record_id_and_bad_payload_json():
    svc = SyncService()
    record = _record(sync_record_id="not-int", payload_json="{bad-json")
    result = svc.replay_pending_item(record)
    assert result["success"] is False
    assert "payload 反序列化失败" in result["message"]
    assert result["should_mark_synced"] is True
    assert result["sync_record_id"] is None


def test_replay_no_bangumi_config():
    svc = SyncService()
    with patch.object(svc, "_get_bangumi_api_for_user", return_value=None):
        result = svc.replay_pending_item(_record())
    assert result["success"] is False
    assert "配置不可用" in result["message"]
    assert result["should_mark_synced"] is False


def test_replay_tv_still_pending_returns_unreachable():
    svc = SyncService()
    with (
        patch.object(svc, "_get_bangumi_api_for_user", return_value=_bgm()),
        patch.object(
            svc,
            "_retry_mark_episode",
            side_effect=_PendingSyncQueued(subject_id=123, ep_id=456),
        ),
    ):
        result = svc.replay_pending_item(_record())
    assert result["success"] is False
    assert "仍不可达" in result["message"]
    assert result["should_mark_synced"] is False


def test_replay_tv_mark_queued_returns_unreachable():
    svc = SyncService()
    with (
        patch.object(svc, "_get_bangumi_api_for_user", return_value=_bgm()),
        patch.object(svc, "_retry_mark_episode", return_value=MARK_QUEUED),
    ):
        result = svc.replay_pending_item(_record())
    assert result["success"] is False
    assert "已重新入队" in result["message"]
    assert result["should_mark_synced"] is False


def test_replay_tv_generic_error():
    svc = SyncService()
    with (
        patch.object(svc, "_get_bangumi_api_for_user", return_value=_bgm()),
        patch.object(svc, "_retry_mark_episode", side_effect=RuntimeError("tv boom")),
    ):
        result = svc.replay_pending_item(_record())
    assert result["success"] is False
    assert "tv boom" in result["message"]
    assert result["should_mark_synced"] is False


def test_replay_movie_generic_error_and_success_swallows_notify_error():
    svc = SyncService()
    movie_record = _record(
        payload_json=(
            '{"title": "剧场版", "season": 1, "episode": 1, '
            '"release_date": "2024-01-01", "user_name": "u1", '
            '"source": "plex", "media_type": "movie"}'
        )
    )

    bad_bgm = _bgm()
    bad_bgm.ensure_subject_watching.side_effect = RuntimeError("movie boom")
    with patch.object(svc, "_get_bangumi_api_for_user", return_value=bad_bgm):
        result = svc.replay_pending_item(movie_record)
    assert result["success"] is False
    assert "movie boom" in result["message"]

    ok_bgm = _bgm()
    ok_bgm.ensure_subject_watching.return_value = 1
    with (
        patch.object(svc, "_get_bangumi_api_for_user", return_value=ok_bgm),
        patch.object(svc, "_mark_movie_watching_for_other_accounts") as fan_out,
        patch(
            "app.services.sync_service.notification_service.notify",
            side_effect=RuntimeError("notify down"),
        ),
    ):
        result = svc.replay_pending_item(movie_record)
    assert result["success"] is True
    assert result["should_mark_synced"] is True
    fan_out.assert_called_once()


def test_replay_batch_empty_records():
    svc = SyncService()
    with (
        patch("app.services.sync_service.config_manager.get", return_value=50),
        patch(
            "app.services.sync_service.database_manager.fetch_pending_sync",
            return_value=[],
        ),
    ):
        stats = svc.replay_pending_batch()
    assert stats == {"total": 0, "success": 0, "failed": 0, "still_unreachable": 0}


def test_replay_batch_unreachable_threshold_breaks_loop():
    svc = SyncService()
    records = [_record(id=i) for i in range(1, 4)]

    def fake_get(section, key, fallback=None):
        if key == "max_attempts":
            return 50
        if key == "replay_unreachable_threshold":
            return 2
        return fallback

    with (
        patch("app.services.sync_service.config_manager.get", side_effect=fake_get),
        patch(
            "app.services.sync_service.database_manager.fetch_pending_sync",
            return_value=records,
        ),
        patch.object(svc, "replay_pending_item") as replay_item,
    ):
        replay_item.return_value = {
            "success": False,
            "message": "API 仍不可达",
            "should_mark_synced": False,
            "sync_record_id": None,
        }
        stats = svc.replay_pending_batch(limit=10)

    assert stats == {"total": 3, "success": 0, "failed": 0, "still_unreachable": 2}
    assert replay_item.call_count == 2


def test_replay_batch_swallows_sync_record_writeback_errors():
    svc = SyncService()
    records = [_record(id=1, sync_record_id=100)]
    with (
        patch("app.services.sync_service.config_manager.get", return_value=50),
        patch(
            "app.services.sync_service.database_manager.fetch_pending_sync",
            return_value=records,
        ),
        patch.object(svc, "replay_pending_item") as replay_item,
        patch("app.services.sync_service.database_manager.mark_pending_sync_synced"),
        patch(
            "app.services.sync_service.database_manager.update_sync_record_status",
            side_effect=RuntimeError("db locked"),
        ),
        patch("app.services.sync_service.logger") as mock_logger,
    ):
        replay_item.return_value = {
            "success": True,
            "message": "补发成功",
            "should_mark_synced": True,
            "sync_record_id": 100,
        }
        stats = svc.replay_pending_batch(limit=10)
    assert stats["success"] == 1
    mock_logger.warning.assert_called_once()


def test_replay_batch_abandon_writeback_error_logs_warning():
    svc = SyncService()
    records = [_record(id=1, sync_record_id=100, attempts=49)]
    with (
        patch("app.services.sync_service.config_manager.get", return_value=50),
        patch(
            "app.services.sync_service.database_manager.fetch_pending_sync",
            return_value=records,
        ),
        patch.object(svc, "replay_pending_item") as replay_item,
        patch(
            "app.services.sync_service.database_manager.increment_pending_sync_attempts"
        ),
        patch("app.services.sync_service.database_manager.mark_pending_sync_abandoned"),
        patch(
            "app.services.sync_service.database_manager.update_sync_record_status",
            side_effect=RuntimeError("db locked"),
        ),
        patch("app.services.sync_service.logger") as mock_logger,
    ):
        replay_item.return_value = {
            "success": False,
            "message": "标记失败: boom",
            "should_mark_synced": False,
            "sync_record_id": 100,
        }
        stats = svc.replay_pending_batch(limit=10)
    assert stats["failed"] == 1
    mock_logger.warning.assert_called_once()

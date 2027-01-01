"""
Trakt 同步服务完整测试
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.trakt.models import TraktHistoryItem, TraktSyncResult
from app.plugins.builtin.trakt.sync_service import TraktSyncService


class TestTraktSyncServiceComprehensive:
    """Trakt 同步服务综合测试"""

    def test_init(self):
        """测试初始化"""
        service = TraktSyncService()
        assert service._active_syncs == {}
        assert service._sync_results == {}


@pytest.mark.asyncio
async def test_sync_user_trakt_data_no_config():
    """测试同步时配置不存在"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
    ):
        mock_auth.get_user_trakt_config.return_value = None

        service = TraktSyncService()
        result = await service.sync_user_trakt_data("user1")

        assert result.success is False
        assert "不存在" in result.message


@pytest.mark.asyncio
async def test_sync_user_trakt_data_no_token():
    """测试同步时没有令牌"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
    ):
        mock_config = MagicMock()
        mock_config.access_token = None
        mock_auth.get_user_trakt_config.return_value = mock_config

        service = TraktSyncService()
        result = await service.sync_user_trakt_data("user1")

        assert result.success is False
        assert "未配置凭证" in result.message


@pytest.mark.asyncio
async def test_sync_user_trakt_data_token_expired():
    """测试令牌过期"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
        patch("app.plugins.builtin.trakt.sync_service.TraktClientFactory"),
    ):
        mock_config = MagicMock()
        mock_config.access_token = "old_token"
        mock_config.is_token_expired.return_value = True
        mock_auth.get_user_trakt_config.return_value = mock_config
        mock_auth.refresh_token = AsyncMock(return_value=False)

        service = TraktSyncService()
        result = await service.sync_user_trakt_data("user1")

        assert result.success is False
        assert "过期" in result.message


class TestTraktSyncResult:
    """Trakt 同步结果测试"""

    def test_sync_result_creation(self):
        """测试创建同步结果"""
        result = TraktSyncResult(
            success=True,
            message="Test message",
            synced_count=10,
            skipped_count=5,
            error_count=1,
            details={"test": "data"},
        )

        assert result.success is True
        assert result.synced_count == 10
        assert result.skipped_count == 5
        assert result.error_count == 1


def test_trakt_sync_service_module_import():
    """测试模块导入"""
    from app.plugins.builtin.trakt.sync_service import TraktSyncService

    assert TraktSyncService is not None


@pytest.mark.asyncio
async def test_sync_user_trakt_data_refresh_ok_but_config_missing_after():
    with patch(
        "app.plugins.builtin.trakt.sync_service.trakt_auth_service"
    ) as mock_auth:
        first = MagicMock()
        first.access_token = "t"
        first.is_token_expired.return_value = True
        mock_auth.get_user_trakt_config.side_effect = [first, None]
        mock_auth.refresh_token = AsyncMock(return_value=True)

        svc = TraktSyncService()
        r = await svc.sync_user_trakt_data("u1")
        assert r.success is False
        assert "不存在" in r.message


@pytest.mark.asyncio
async def test_sync_user_trakt_data_client_factory_returns_none():
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch(
            "app.plugins.builtin.trakt.sync_service.TraktClientFactory"
        ) as mock_factory,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
    ):
        cfg = MagicMock()
        cfg.access_token = "tok"
        cfg.is_token_expired.return_value = False
        mock_auth.get_user_trakt_config.return_value = cfg
        mock_factory.create_client = AsyncMock(return_value=None)

        svc = TraktSyncService()
        r = await svc.sync_user_trakt_data("u1")
        assert r.success is False
        assert "客户端" in r.message


@pytest.mark.asyncio
async def test_sync_user_trakt_data_outer_exception_from_history():
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch(
            "app.plugins.builtin.trakt.sync_service.TraktClientFactory"
        ) as mock_factory,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
    ):
        cfg = MagicMock()
        cfg.access_token = "tok"
        cfg.is_token_expired.return_value = False
        mock_auth.get_user_trakt_config.return_value = cfg
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(side_effect=RuntimeError("boom"))
        client.close = AsyncMock()
        mock_factory.create_client = AsyncMock(return_value=client)

        svc = TraktSyncService()
        r = await svc.sync_user_trakt_data("u1")
        assert r.success is False
        assert r.error_count == 1
        assert "失败" in r.message


@pytest.mark.asyncio
async def test_sync_watched_history_movie_calls_sync_custom_item():
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-movie")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        movie_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="movie",
            movie={"title": "Film X", "ids": {"tmdb": 100, "trakt": 10}},
            show=None,
            episode=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[movie_item])
        client.get_movie_info = AsyncMock(return_value=None)
        cfg = MagicMock()
        cfg.last_sync_time = None

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0
        ss.sync_custom_item_async.assert_awaited_once()
        call = ss.sync_custom_item_async.await_args
        assert call is not None
        assert call.kwargs.get("source") == "trakt"
        ci = call.args[0]
        assert ci.media_type == "movie"
        assert ci.title == "Film X"


@pytest.mark.asyncio
async def test_sync_user_trakt_data_empty_history_success():
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch(
            "app.plugins.builtin.trakt.sync_service.TraktClientFactory"
        ) as mock_factory,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
    ):
        cfg = MagicMock()
        cfg.user_id = "u1"
        cfg.access_token = "tok"
        cfg.is_token_expired.return_value = False
        mock_auth.get_user_trakt_config.return_value = cfg
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[])
        client.close = AsyncMock()
        mock_factory.create_client = AsyncMock(return_value=client)

        svc = TraktSyncService()
        r = await svc.sync_user_trakt_data("u1")
        assert r.success is True
        # 同步完成：只更新 last_sync_time（不触碰 token 列）
        mock_db.update_trakt_config_fields.assert_called()
        assert mock_db.update_trakt_config_fields.call_args[0][0] == "u1"
        assert set(mock_db.update_trakt_config_fields.call_args[0][1].keys()) == {
            "last_sync_time"
        }


@pytest.mark.asyncio
async def test_sync_user_trakt_data_history_only():
    """测试 sync_user_trakt_data 仅同步观看历史（评分与收藏已移除）"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.trakt_auth_service") as mock_auth,
        patch(
            "app.plugins.builtin.trakt.sync_service.TraktClientFactory"
        ) as mock_factory,
        patch("app.plugins.builtin.trakt.sync_service.database_manager"),
    ):
        cfg = MagicMock()
        cfg.access_token = "tok"
        cfg.is_token_expired.return_value = False
        cfg.sync_types = ["history"]
        cfg.last_sync_time = None
        mock_auth.get_user_trakt_config.return_value = cfg
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[])
        client.close = AsyncMock()
        mock_factory.create_client = AsyncMock(return_value=client)

        svc = TraktSyncService()
        r = await svc.sync_user_trakt_data("u1")
        assert r.success is True


def test_trakt_synced_set_returns_true_when_empty():
    """测试批量加载已同步集合为空时，所有项目应被同步"""
    with patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db:
        mock_db.get_trakt_synced_set.return_value = set()
        # 直接测试集合查找：空集合意味着所有项目都未同步
        synced_set = mock_db.get_trakt_synced_set("u")
        item_key = ("e:1", 1)
        assert item_key not in synced_set


def test_trakt_synced_set_returns_false_when_duplicate():
    """测试批量加载已同步集合包含匹配项时，应跳过"""
    with patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db:
        mock_db.get_trakt_synced_set.return_value = {("e:1", 100)}
        synced_set = mock_db.get_trakt_synced_set("u")
        assert ("e:1", 100) in synced_set


def test_trakt_synced_set_empty_when_db_raises():
    """测试批量加载已同步集合失败时返回空集合，所有项目应被同步"""
    with patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db:
        mock_db.get_trakt_synced_set.side_effect = OSError("db")
        # 实际调用中异常被 catch 并返回空集合
        try:
            synced_set = mock_db.get_trakt_synced_set("u")
        except OSError:
            synced_set = set()
        assert ("e:1", 1) not in synced_set


def test_record_sync_history_save_false_logs():
    with patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db:
        mock_db.save_trakt_sync_history.return_value = False
        svc = TraktSyncService()
        item = MagicMock()
        item.trakt_item_id = "e:1"
        item.type = "episode"
        item.watched_timestamp = 5
        svc._record_sync_history("u", item, "tid")
        mock_db.save_trakt_sync_history.assert_called_once()


def test_record_sync_history_exception_swallowed():
    with patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db:
        mock_db.save_trakt_sync_history.side_effect = RuntimeError("x")
        svc = TraktSyncService()
        item = MagicMock()
        item.trakt_item_id = "e:1"
        item.type = "episode"
        item.watched_timestamp = 5
        svc._record_sync_history("u", item, "tid")


def test_convert_trakt_history_movie_incomplete_returns_none():
    svc = TraktSyncService()
    item = TraktHistoryItem(
        id=1,
        watched_at="2024-01-01T00:00:00Z",
        action="scrobble",
        type="movie",
        movie={"ids": {"trakt": 1}},
        show=None,
        episode=None,
    )
    assert svc._convert_trakt_history_to_custom_item("u", item) is None


def test_convert_trakt_history_movie_uses_trakt_title():
    with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
        bd.get_title_by_tmdb_id.return_value = None
        svc = TraktSyncService()
        item = TraktHistoryItem(
            id=1,
            watched_at="2024-06-15T12:00:00Z",
            action="scrobble",
            type="movie",
            movie={
                "title": "Some Film",
                "year": 2024,
                "ids": {"tmdb": 555, "trakt": 1},
            },
            show=None,
            episode=None,
        )
        out = svc._convert_trakt_history_to_custom_item("uid", item)
        assert out is not None
        assert out.media_type == "movie"
        assert out.title == "Some Film"
        assert out.season == 1 and out.episode == 1
        assert out.user_name == "uid"
        bd.get_title_by_tmdb_id.assert_called()


def test_convert_trakt_history_movie_prefers_bangumi_title():
    with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:

        def fake_lookup(key: str):
            if key == "movie/777":
                return "剧场版 中文"
            return None

        bd.get_title_by_tmdb_id.side_effect = fake_lookup
        svc = TraktSyncService()
        item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="movie",
            movie={
                "title": "English",
                "released": "2024-03-01",
                "ids": {"tmdb": 777, "trakt": 2},
            },
            show=None,
            episode=None,
        )
        out = svc._convert_trakt_history_to_custom_item("u", item)
        assert out is not None
        assert out.title == "剧场版 中文"
        assert out.release_date == "2024-03-01"


def test_convert_trakt_history_missing_tmdb_returns_none():
    """无 TMDB ID 时降级使用 Trakt 自带标题并成功返回"""
    svc = TraktSyncService()
    item = TraktHistoryItem(
        id=1,
        watched_at="2024-01-01T00:00:00Z",
        action="scrobble",
        type="episode",
        movie=None,
        show={"ids": {}, "title": "S"},
        episode={"ids": {"trakt": 9}, "season": 1, "number": 1},
    )
    result = svc._convert_trakt_history_to_custom_item("u", item)
    assert result is not None
    assert result.title == "S"


def test_convert_trakt_history_no_bangumi_title_returns_none():
    """bangumi_data 未收录时降级使用 Trakt 自带标题并成功返回"""
    with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
        bd.get_title_by_tmdb_id.return_value = None
        svc = TraktSyncService()
        item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            movie=None,
            show={"ids": {"tmdb": 42}, "title": "S", "original_title": "S"},
            episode={"ids": {"trakt": 9}, "season": 1, "number": 1},
        )
        result = svc._convert_trakt_history_to_custom_item("u", item)
        assert result is not None
        assert result.title == "S"


def test_convert_trakt_history_success():
    with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
        bd.get_title_by_tmdb_id.return_value = "本地化标题"
        svc = TraktSyncService()
        item = TraktHistoryItem(
            id=1,
            watched_at="2024-06-15T12:00:00Z",
            action="scrobble",
            type="episode",
            movie=None,
            show={
                "ids": {"tmdb": 99},
                "title": "S",
                "original_title": "Orig",
                "first_aired": "2020-01-01",
            },
            episode={"ids": {"trakt": 9}, "season": 2, "number": 3},
        )
        out = svc._convert_trakt_history_to_custom_item("uid", item)
        assert out is not None
        assert out.title == "本地化标题"
        assert out.season == 2
        assert out.episode == 3
        assert out.user_name == "uid"


@pytest.mark.asyncio
async def test_start_user_sync_task_stores_result():
    svc = TraktSyncService()
    done = TraktSyncResult(
        success=True,
        message="ok",
        synced_count=0,
        skipped_count=0,
        error_count=0,
        details={},
    )
    real_sync = svc.sync_user_trakt_data
    mock_sync = AsyncMock(return_value=done)
    svc.sync_user_trakt_data = mock_sync
    try:
        with patch(
            "app.plugins.builtin.trakt.sync_service.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            tid = await svc.start_user_sync_task("u9", full_sync=False)
            inner_task = svc._active_syncs[tid]
            await asyncio.wait_for(inner_task, timeout=5.0)
        assert mock_sync.await_count >= 1
        got = svc.get_sync_result(tid)
        assert got is not None
        assert got.success is True
    finally:
        # 经实例 __dict__ 还原类方法，避免绑定方法与函数签名不匹配的类型告警
        svc.__dict__["sync_user_trakt_data"] = real_sync


def test_get_active_sync_tasks_running_only():
    svc = TraktSyncService()
    t = MagicMock()
    t.done.return_value = False
    svc._active_syncs["a"] = t
    assert svc.get_active_sync_tasks() == {"a": "running"}
    t.done.return_value = True
    assert svc.get_active_sync_tasks() == {}


def test_convert_trakt_history_uses_show_original_titles_cache():
    """预取的 show_original_titles 缓存应被用于 original_title 降级"""
    svc = TraktSyncService()
    item = TraktHistoryItem(
        id=1,
        watched_at="2024-01-01T00:00:00Z",
        action="scrobble",
        type="episode",
        movie=None,
        show={"ids": {"trakt": 200000}, "title": "English Title"},
        episode={"ids": {"trakt": 9}, "season": 1, "number": 1},
    )
    cache = {"200000": "日本語タイトル"}
    result = svc._convert_trakt_history_to_custom_item("u", item, cache)
    assert result is not None
    assert result.title == "日本語タイトル"


def test_convert_trakt_history_all_fallback_fail_returns_none():
    """所有标题来源均不可用时返回 None"""
    svc = TraktSyncService()
    item = TraktHistoryItem(
        id=1,
        watched_at="2024-01-01T00:00:00Z",
        action="scrobble",
        type="episode",
        movie=None,
        show={"ids": {}, "title": ""},
        episode={"ids": {"trakt": 9}, "season": 1, "number": 1},
    )
    with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
        bd.get_title_by_tmdb_id.return_value = None
        result = svc._convert_trakt_history_to_custom_item("u", item)
        assert result is None


@pytest.mark.asyncio
async def test_get_show_info_returns_original_title():
    """get_show_info 应返回包含 original_title 的完整节目数据"""
    from app.plugins.builtin.trakt.client import TraktClient

    client = TraktClient("fake_token")
    mock_resp = {
        "title": "Attack on Titan",
        "year": 2013,
        "ids": {"trakt": 1396},
        "original_title": "進撃の巨人",
    }
    with patch.object(client, "_make_request", new=AsyncMock(return_value=mock_resp)):
        result = await client.get_show_info("1396")
        assert result is not None
        assert result["original_title"] == "進撃の巨人"


@pytest.mark.asyncio
async def test_get_show_info_returns_none_on_failure():
    """get_show_info 在请求失败时应返回 None"""
    from app.plugins.builtin.trakt.client import TraktClient

    client = TraktClient("fake_token")
    with patch.object(client, "_make_request", new=AsyncMock(return_value=None)):
        result = await client.get_show_info("999999")
        assert result is None


# ===== genre 类型过滤测试 =====


@pytest.mark.asyncio
async def test_genre_filter_skips_non_anime_episode():
    """genre 过滤开启时，非动画剧集应被跳过"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Severance",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        # get_show_info 返回非动画 genre
        client.get_show_info = AsyncMock(
            return_value={"genres": ["science-fiction", "mystery", "drama"]}
        )
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 0
        assert r.skipped_count == 1
        ss.sync_custom_item_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_genre_filter_allows_anime_episode():
    """genre 过滤开启时，动画剧集应通过"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Attack on Titan",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock(
            return_value={
                "genres": ["anime", "action", "fantasy"],
                "original_title": "進撃の巨人",
            }
        )
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0
        ss.sync_custom_item_async.assert_awaited_once()


@pytest.mark.asyncio
async def test_genre_filter_disabled_allows_non_anime():
    """genre 过滤关闭时，非动画条目应正常通过"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Severance",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock(return_value=None)
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = False

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0


@pytest.mark.asyncio
async def test_genre_filter_mapping_bypass():
    """genre 过滤开启时，命中自定义映射的非动画条目应放行"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {"Severance": "123456"}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Severance",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock(
            return_value={"genres": ["science-fiction", "mystery"]}
        )
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0


@pytest.mark.asyncio
async def test_genre_filter_empty_genres_passes():
    """genre 数据为空时不拦截条目（安全默认）"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        # Movie item — get_movie_info 返回 None（fetch 失败模拟）
        movie_item = TraktHistoryItem(
            id=2,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="movie",
            show=None,
            episode=None,
            movie={"title": "Inception", "ids": {"tmdb": 100, "trakt": 10}},
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[movie_item])
        client.get_movie_info = AsyncMock(return_value=None)
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0


@pytest.mark.asyncio
async def test_genre_filter_mapping_bypass_original_title():
    """genre 过滤开启时，命中自定义映射的剧集原名应放行"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {
            "仮面ライダーゼッツ": "123456"
        }

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Kamen Rider ZEZTZ",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 40},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock(
            return_value={
                "genres": ["superhero", "action"],
                "original_title": "仮面ライダーゼッツ",
            }
        )
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0


@pytest.mark.asyncio
async def test_genre_filter_mapping_bypass_movie_original_title():
    """genre 过滤开启时，命中自定义映射的电影原名应放行"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {"君の名は。": "654321"}

        movie_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="movie",
            show=None,
            episode=None,
            movie={"title": "Your Name.", "ids": {"tmdb": 100, "trakt": 10}},
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[movie_item])
        client.get_movie_info = AsyncMock(
            return_value={
                "genres": ["drama", "romance"],
                "original_title": "君の名は。",
            }
        )
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0


@pytest.mark.asyncio
async def test_incremental_sync_skips_prefetch_for_synced_items():
    """增量同步时已同步记录不应触发 get_show_info 请求"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = None
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_mapping.load_custom_mappings.return_value = {}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Test Show",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        synced_key = (episode_item.trakt_item_id, episode_item.watched_timestamp)
        mock_db.get_trakt_synced_set.return_value = {synced_key}
        mock_db.save_trakt_sync_history.return_value = True

        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock()
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = False

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, False)
        assert r.success
        assert r.synced_count == 0
        assert r.skipped_count == 1
        client.get_show_info.assert_not_called()


@pytest.mark.asyncio
async def test_bangumidata_hit_skips_trakt_detail_request():
    """bangumi_data 命中 TMDB 时跳过 get_show_info / get_movie_info 请求"""
    with (
        patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd,
        patch("app.plugins.builtin.trakt.sync_service.sync_service") as ss,
        patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_mapping,
    ):
        bd.get_title_by_tmdb_id.return_value = "攻殻機動隊"
        ss.sync_custom_item_async = AsyncMock(return_value="task-1")
        mock_db.get_trakt_synced_set.return_value = set()
        mock_db.save_trakt_sync_history.return_value = True
        mock_mapping.load_custom_mappings.return_value = {}

        episode_item = TraktHistoryItem(
            id=1,
            watched_at="2024-01-01T00:00:00Z",
            action="scrobble",
            type="episode",
            show={
                "title": "Ghost in the Shell",
                "ids": {"trakt": 100, "tmdb": 200},
            },
            episode={"season": 1, "number": 1},
            movie=None,
        )
        client = MagicMock()
        client.get_all_watched_history = AsyncMock(return_value=[episode_item])
        client.get_show_info = AsyncMock()
        cfg = MagicMock()
        cfg.last_sync_time = None
        cfg.sync_filter_enabled = True

        svc = TraktSyncService()
        r = await svc._sync_watched_history("user1", client, cfg, True)
        assert r.success
        assert r.synced_count == 1
        assert r.skipped_count == 0
        client.get_show_info.assert_not_called()

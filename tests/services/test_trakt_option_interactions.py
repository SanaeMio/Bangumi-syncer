"""Trakt 选项交互：类型过滤开关、自定义映射与翻译请求的共同作用

覆盖三处会影响流程的选项：
- 「仅同步动画」（sync_filter_enabled）：关闭后电影仍应进入同步并取到日期；
- 用户自定义映射：命中时豁免类型过滤，且本地库命中时不请求翻译接口；
- 三次元开关（enable_real_action）：在匹配侧决定搜索的条目类型。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.trakt.models import TraktHistoryItem
from app.plugins.builtin.trakt.sync_service import TraktSyncService


def _movie(title: str = "Spider-Man: No Way Home") -> TraktHistoryItem:
    return TraktHistoryItem(
        id=1,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="movie",
        movie={"title": title, "year": 2021, "ids": {"trakt": 474180, "tmdb": 634649}},
    )


def _episode(title: str = "Friends") -> TraktHistoryItem:
    return TraktHistoryItem(
        id=2,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="episode",
        show={"title": title, "year": 1994, "ids": {"trakt": 1657, "tmdb": 1668}},
        episode={"season": 6, "number": 7},
    )


class TestAnimeOnlyOption:
    """仅同步动画开关：关闭后仍取详情与日期；genres 证据收集随三次元开关。"""

    def test_disabled_still_fetches_movie_details_for_date(self):
        """关闭过滤后电影详情请求仍被收集（取 released）。"""
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data"):
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [_movie()], False, {}, {}
            )
        assert tasks == [("474180", "movie", 474180)]

    def test_disabled_episode_without_original_title_fetches_details(self):
        """关闭过滤后剧集缺原名时仍请求详情。"""
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data"):
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [_episode()], False, {}, {}
            )
        assert tasks == [("1657", "episode", 1657)]

    def test_disabled_movie_with_released_skips_details(self):
        """关闭过滤且已有日期时不请求详情。"""
        item = _movie()
        item.movie["released"] = "2021-12-17"
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data"):
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [item], False, {}, {}
            )
        assert tasks == []

    def test_disabled_filter_with_real_action_collects_genres(self):
        """关闭过滤 + 开启三次元：详情请求仍被收集以取得 genres 证据。"""
        item = _movie()
        item.movie["released"] = "2021-12-17"
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [item], False, {}, {}, collect_genres=True
            )
        assert tasks == [("474180", "movie", 474180)]

    @pytest.mark.asyncio
    async def test_disabled_filter_with_real_action_writes_genres_from_details(self):
        """关闭过滤 + 开启三次元：详情响应的 genres 写入 show_genres。"""
        show_genres: dict[str, list[str]] = {}
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [_episode()], False, {}, show_genres, collect_genres=True
            )
        assert tasks == [("1657", "episode", 1657)]
        show_genres_after = dict(show_genres)

        client = MagicMock()
        client.get_show_info = AsyncMock(
            return_value={"title": "Friends", "genres": ["comedy", "drama"]}
        )
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data"):
            await TraktSyncService()._fetch_details_batch(
                tasks, client, False, {}, show_genres_after, [_episode()], True
            )
        assert show_genres_after == {"1657": ["comedy", "drama"]}

    @pytest.mark.asyncio
    async def test_disabled_filter_without_real_action_still_skips_genres_writes(self):
        """关闭过滤且关闭三次元：genres 保持为空，详情回填不写入。"""
        show_genres: dict[str, list[str]] = {}
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [_episode()], False, {}, show_genres, collect_genres=False
            )
        assert tasks == [("1657", "episode", 1657)]
        show_genres_after = dict(show_genres)

        client = MagicMock()
        client.get_show_info = AsyncMock(
            return_value={"title": "Friends", "genres": ["comedy", "drama"]}
        )
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data"):
            await TraktSyncService()._fetch_details_batch(
                tasks, client, False, {}, show_genres_after, [_episode()], False
            )
        assert show_genres_after == {}


class TestCustomMappingOption:
    """自定义映射：命中时豁免类型过滤，本地库命中时不请求翻译接口。"""

    def test_mapping_bypasses_genre_filter(self):
        """命中映射的真人剧不被类型过滤跳过。"""
        item = _episode("Friends")
        svc = TraktSyncService()
        # genres 为 comedy 且无映射时应被过滤
        assert svc._is_genre_filtered_out(
            item, True, {"1657": ["comedy"]}, {"1657": "Friends"}, {}
        )
        # 有映射时豁免
        assert not svc._is_genre_filtered_out(
            item, True, {"1657": ["comedy"]}, {"1657": "Friends"}, {"Friends": "11135"}
        )

    def test_mapping_title_skips_translation_request(self):
        """自定义映射命中时本地库给出标题，不请求翻译接口。"""
        item = _movie()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = "本地条目名"
            tasks = TraktSyncService()._collect_translation_tasks([item])
        assert tasks == []


class TestRealActionOption:
    """三次元开关：匹配侧决定搜索条目类型；关闭类型过滤时经转换链判定媒体类型。"""

    @pytest.mark.parametrize("enabled,expected", [(True, [2, 6]), (False, [2])])
    def test_subject_types_follow_option(self, enabled, expected):
        """开关开时搜索动画 + 三次元，关时只搜动画。"""
        from unittest.mock import MagicMock

        from app.models.sync import CustomItem
        from app.services.matching.context import MatchContext
        from app.services.matching.steps.api_search_main import APISearchStep
        from app.services.sync_service.match_trace import MatchTrace

        item = CustomItem(
            title="Friends",
            season=6,
            episode=7,
            release_date="1999-11-12",
            user_name="u",
        )
        bgm = MagicMock()
        bgm.bgm_search.return_value = None
        ctx = MatchContext(item=item, bgm=bgm, trace=MatchTrace(), service=MagicMock())
        with patch("app.services.sync_service.config_manager") as cfg:
            cfg.get.return_value = enabled
            APISearchStep().execute(ctx)
        assert ctx.subject_types == expected

    def test_full_convert_chain_resolves_real_action_with_filter_disabled(self):
        """关闭过滤 + 开启三次元：genres 证据经完整转换链产出 real_action。

        覆盖「仅同步动画」关闭时的真实管线：genres 由详情批处理写入，
        转换层按证据判定媒体类型。
        """
        item = _episode("Moon Knight")
        item.show["ids"]["trakt"] = 151840
        show_genres = {"151840": ["action", "adventure", "fantasy"]}
        custom_item = TraktSyncService()._convert_trakt_history_to_custom_item(
            "u",
            item,
            {"151840": "Moon Knight"},
            show_genres,
            enable_real_action=True,
        )
        assert custom_item is not None
        assert custom_item.media_type == "real_action"

    def test_full_convert_chain_keeps_episode_without_genres(self):
        """关闭过滤 + 开启三次元：genres 未取到时保持 episode 类型。"""
        item = _episode("Moon Knight")
        item.show["ids"]["trakt"] = 151840
        custom_item = TraktSyncService()._convert_trakt_history_to_custom_item(
            "u",
            item,
            {"151840": "Moon Knight"},
            {},
            enable_real_action=True,
        )
        assert custom_item is not None
        assert custom_item.media_type == "episode"

"""Trakt 制作地区预过滤、tid 去重与多账号并集测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.accounts import AccountSyncPreferences, ResolvedUserSyncPreferences
from app.plugins.builtin.trakt.models import TraktHistoryItem
from app.plugins.builtin.trakt.sync_service import TraktSyncService


def _episode(trakt_id: int, tmdb_id: int, title: str, ep: int = 1) -> TraktHistoryItem:
    return TraktHistoryItem(
        id=ep,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="episode",
        show={
            "title": title,
            "year": 2025,
            "ids": {"trakt": trakt_id, "tmdb": tmdb_id},
        },
        episode={"season": 1, "number": ep},
    )


class TestTraktDetailDedupAndRegionPrefilter:
    def test_collect_detail_fetch_tasks_deduplicates_same_show_tid(self):
        items = [_episode(101, 201, "Same Show", ep=i) for i in range(1, 5)]
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                items, True, {}, {}, collect_genres=True, collect_region=True
            )
        assert tasks == [("101", "episode", 101)]

    def test_bangumi_data_lang_allows_skipping_detail_fetch_when_region_known(self):
        item = _episode(102, 202, "JP Anime")
        show_langs: dict[str, str] = {}
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = "日本动画"
            mock_bd.get_lang_by_tmdb_id.return_value = "ja"
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [item],
                True,
                {},
                {},
                collect_genres=True,
                collect_region=True,
                show_languages=show_langs,
            )
        assert tasks == []
        assert show_langs == {"102": "ja"}

    def test_bangumi_data_without_lang_falls_through_to_fetch_detail_for_region(self):
        item = _episode(103, 203, "No Lang Anime")
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd:
            mock_bd.get_title_by_tmdb_id.return_value = "某动画"
            mock_bd.get_lang_by_tmdb_id.return_value = ""
            tasks = TraktSyncService()._collect_detail_fetch_tasks(
                [item], True, {}, {}, collect_genres=True, collect_region=True
            )
        assert tasks == [("103", "episode", 103)]

    @pytest.mark.asyncio
    async def test_prefilter_runs_before_translations_and_air_dates_and_exempts_mapping(
        self,
    ):
        svc = TraktSyncService()
        us_show = _episode(1, 1001, "US Show")
        jp_show = _episode(2, 1002, "JP Show")
        mapped_us = _episode(3, 1003, "Mapped US Show")

        client = MagicMock()
        client.get_all_watched_history = AsyncMock(
            return_value=[us_show, jp_show, mapped_us]
        )

        async def fake_show_info(tid: str):
            data = {
                "1": {
                    "title": "US Show",
                    "genres": ["animation"],
                    "country": "us",
                    "language": "en",
                },
                "2": {
                    "title": "JP Show",
                    "genres": ["anime"],
                    "country": "jp",
                    "language": "ja",
                },
                "3": {
                    "title": "Mapped US Show",
                    "genres": ["animation"],
                    "country": "us",
                    "language": "en",
                },
            }
            return data[tid]

        client.get_show_info = AsyncMock(side_effect=fake_show_info)
        client.get_translations = AsyncMock(
            return_value={"ja": "日本アニメ", "zh": "日本动画"}
        )
        client.get_season_episodes = AsyncMock(return_value=[])

        global_prefs = AccountSyncPreferences(
            movie_playback_start_mark_watching=True,
            movie_mark_subject_completed=True,
            anime_mark_subject_completed=False,
            enable_real_action=False,
            allowed_regions=("jp",),
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=global_prefs,
            per_section={"bangumi-a": global_prefs},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=("jp",),
            needs_subject_filter=True,
        )
        cfg = SimpleNamespace(last_sync_time=0, sync_filter_enabled=True)

        synced_items = []

        async def fake_sync_async(custom_item, source="trakt"):
            synced_items.append(custom_item)
            return f"task-{len(synced_items)}"

        with (
            patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
            patch("app.plugins.builtin.trakt.sync_service.accounts") as mock_accounts,
            patch("app.plugins.builtin.trakt.sync_service.mapping_service") as mock_map,
            patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd,
            patch("app.plugins.builtin.trakt.sync_service.sync_service") as mock_sync,
        ):
            mock_db.get_trakt_synced_set.return_value = set()
            mock_accounts.resolve_user_sync_preferences.return_value = user_prefs
            mock_map.load_custom_mappings.return_value = {"Mapped US Show": "12345"}
            mock_bd.get_title_by_tmdb_id.return_value = None
            mock_bd.resolve_tmdb_episode.return_value = None
            mock_bd.get_begin_by_tmdb_id.return_value = ""
            mock_sync.sync_custom_item_async = AsyncMock(side_effect=fake_sync_async)

            res = await svc._sync_watched_history("u1", client, cfg, full_sync=True)

        assert res.success is True
        assert res.synced_count == 2
        assert res.skipped_count == 1
        # 被过滤的美漫不应发起翻译或整季播出日期请求
        translated_ids = [
            str(c.args[1]) for c in client.get_translations.call_args_list
        ]
        assert "1" not in translated_ids
        assert "2" in translated_ids
        assert "3" in translated_ids
        # origin_country / origin_language 已透传到 CustomItem
        by_title = {item.raw_payload["show"]["title"]: item for item in synced_items}
        assert by_title["JP Show"].origin_country == "jp"
        assert by_title["JP Show"].origin_language == "ja"
        assert by_title["Mapped US Show"].origin_country == "us"
        assert by_title["Mapped US Show"].origin_language == "en"

    def test_prefilter_respects_layer0_override_via_bangumi_data(self):
        us_like = _episode(10, 5001, "Mislabeled Anime")
        with (
            patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as mock_bd,
            patch("app.plugins.builtin.trakt.sync_service.database_manager") as mock_db,
        ):
            mock_bd.resolve_tmdb_episode.return_value = None
            mock_bd.get_bangumi_id_by_tmdb_id.return_value = "424786"
            mock_db.get_subject_region_override.return_value = "jp"
            filtered = TraktSyncService._is_region_filtered_out(
                us_like,
                ["jp"],
                {"10": "us"},
                {"10": "en"},
                {},
                {},
            )
        assert filtered is False
        mock_bd.get_bangumi_id_by_tmdb_id.assert_called_once_with("tv/5001", season=1)
        mock_db.get_subject_region_override.assert_called_once_with("424786")

    def test_index_mixin_get_bangumi_id_by_tmdb_id(self):
        from app.plugins.builtin.bangumi_data.data.index import IndexMixin

        idx = IndexMixin()
        idx._build_lock = __import__("threading").Lock()
        idx._cache_tmdb_mapping = {}
        idx._cache_tmdb_begin = {}
        idx._cache_tmdb_episode_ranges = {}
        idx._data_cache = [
            {
                "title": "Sample Anime",
                "lang": "ja",
                "begin": "2024-01-01T00:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/9001"},
                    {"site": "bangumi", "id": "123456"},
                ],
            },
            {
                "title": "Sample Anime Season 2",
                "lang": "ja",
                "begin": "2025-01-01T00:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/9001/season/2"},
                    {"site": "bangumi", "id": "654321"},
                ],
            },
        ]
        idx._parse_data = lambda: iter(idx._data_cache)
        idx._build_tmdb_mapping()
        assert idx.get_bangumi_id_by_tmdb_id("tv/9001") == "123456"
        assert idx.get_bangumi_id_by_tmdb_id("tv/9001", season=2) == "654321"
        assert idx.get_bangumi_id_by_tmdb_id("tv/9999") == ""

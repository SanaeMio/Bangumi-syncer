"""Trakt 电影的详情回填与转换

详情端点的 released 与 language 回填到观看记录，供转换层取准确上映日期；
转换层按「条目原名 → 中文译名 → Trakt 英文名」取标题，本地 bangumi-data
命中时以其本地标题为准。翻译标题的取数与回填见 test_trakt_translations.py。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.trakt.client import TraktAuthError
from app.plugins.builtin.trakt.models import TraktHistoryItem
from app.plugins.builtin.trakt.sync_service import TraktSyncService


def _movie_item(
    trakt_id: int = 474180,
    tmdb_id: int = 634649,
    title: str = "Spider-Man: No Way Home",
    year: int = 2021,
    released: str | None = None,
    language: str | None = None,
    original_title: str | None = None,
    zh_title: str | None = None,
) -> TraktHistoryItem:
    """构造一条电影观看记录（按 Trakt /sync/history 的形态）。"""
    movie: dict = {
        "title": title,
        "year": year,
        "ids": {"trakt": trakt_id, "tmdb": tmdb_id},
    }
    for key, value in (
        ("released", released),
        ("language", language),
        ("original_title", original_title),
        ("zh_title", zh_title),
    ):
        if value:
            movie[key] = value
    return TraktHistoryItem(
        id=1,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="movie",
        movie=movie,
    )


class TestDetailFetchTriggers:
    """详情请求触发条件：released 缺失与类型过滤开关无关。"""

    def test_movie_without_released_needs_details_when_filter_disabled(self):
        """关闭类型过滤后仍需详情以补齐 released。"""
        tasks = TraktSyncService()._collect_detail_fetch_tasks(
            [_movie_item()], False, {}, {}
        )
        assert tasks == [("474180", "movie", 474180)]

    def test_movie_with_released_needs_no_details_when_filter_disabled(self):
        """记录已带 released 且关闭类型过滤时不请求详情。"""
        tasks = TraktSyncService()._collect_detail_fetch_tasks(
            [_movie_item(released="2021-12-17")], False, {}, {}
        )
        assert tasks == []

    def test_movie_with_released_still_needs_details_for_genre_filter(self):
        """开启类型过滤时仍需详情端点提供 genres。"""
        tasks = TraktSyncService()._collect_detail_fetch_tasks(
            [_movie_item(released="2021-12-17")], True, {}, {}
        )
        assert tasks == [("474180", "movie", 474180)]


class TestDetailBackfill:
    """详情回填：released 与 language 供日期与标题使用。"""

    @staticmethod
    def _client(released: str | None, language: str | None = None) -> MagicMock:
        resp: dict = {}
        if released:
            resp["released"] = released
        if language:
            resp["language"] = language
        client = MagicMock()
        client.get_movie_info = AsyncMock(return_value=resp)
        return client

    @pytest.mark.asyncio
    async def test_released_is_filled_back(self):
        item = _movie_item()
        await TraktSyncService()._fetch_details_batch(
            [("474180", "movie", 474180)],
            self._client("2021-12-17"),
            False,
            {},
            {},
            [item],
        )
        assert item.movie["released"] == "2021-12-17"

    @pytest.mark.asyncio
    async def test_language_is_filled_back(self):
        item = _movie_item()
        await TraktSyncService()._fetch_details_batch(
            [("474180", "movie", 474180)],
            self._client("2021-12-17", "ja"),
            False,
            {},
            {},
            [item],
        )
        assert item.movie["language"] == "ja"

    @pytest.mark.asyncio
    async def test_existing_values_are_not_overwritten(self):
        item = _movie_item(released="2021-12-16", language="en")
        await TraktSyncService()._fetch_details_batch(
            [("474180", "movie", 474180)],
            self._client("2021-12-17", "ja"),
            False,
            {},
            {},
            [item],
        )
        assert item.movie["released"] == "2021-12-16"
        assert item.movie["language"] == "en"

    @pytest.mark.asyncio
    async def test_missing_values_leave_record_unchanged(self):
        item = _movie_item()
        await TraktSyncService()._fetch_details_batch(
            [("474180", "movie", 474180)], self._client(None), False, {}, {}, [item]
        )
        assert "released" not in item.movie
        assert "language" not in item.movie

    @pytest.mark.asyncio
    async def test_same_movie_multiple_records_all_filled(self):
        items = [_movie_item(), _movie_item()]
        await TraktSyncService()._fetch_details_batch(
            [("474180", "movie", 474180)],
            self._client("2021-12-17", "en"),
            False,
            {},
            {},
            items,
        )
        assert all(item.movie["released"] == "2021-12-17" for item in items)

    @pytest.mark.asyncio
    async def test_auth_error_propagates(self):
        client = MagicMock()
        client.get_movie_info = AsyncMock(side_effect=TraktAuthError("401"))
        with pytest.raises(TraktAuthError):
            await TraktSyncService()._fetch_details_batch(
                [("474180", "movie", 474180)], client, False, {}, {}, []
            )

    @pytest.mark.asyncio
    async def test_cancelled_error_propagates(self):
        client = MagicMock()
        client.get_movie_info = AsyncMock(side_effect=asyncio.CancelledError())
        with pytest.raises(asyncio.CancelledError):
            await TraktSyncService()._fetch_details_batch(
                [("474180", "movie", 474180)], client, False, {}, {}, []
            )


class TestMovieConversion:
    """转换层：日期与三种标题按优先级取用。"""

    @pytest.mark.asyncio
    async def test_spider_man_gets_exact_release_date(self):
        """蜘蛛侠案例：released 回填后 release_date 取到准确上映日。"""
        item = _movie_item(released="2021-12-17")
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.release_date == "2021-12-17"

    @pytest.mark.asyncio
    async def test_year_fallback_when_no_released(self):
        """无 released 时仍按 year 兜底。"""
        item = _movie_item()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.release_date == "2021-01-01"

    @pytest.mark.asyncio
    async def test_original_title_is_primary(self):
        """原名作为 title，中文译名作为 ori_title。"""
        item = _movie_item(
            title="Spider-Man: No Way Home",
            original_title="スパイダーマン: ノー・ウェイ・ホーム",
            zh_title="蜘蛛侠：英雄无归",
        )
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.title == "スパイダーマン: ノー・ウェイ・ホーム"
        assert out.ori_title == "蜘蛛侠：英雄无归"

    @pytest.mark.asyncio
    async def test_english_title_is_last_fallback(self):
        """只有英文名时 title 用英文名，ori_title 不重复。"""
        item = _movie_item()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.title == "Spider-Man: No Way Home"
        assert out.ori_title is None

    @pytest.mark.asyncio
    async def test_bangumi_data_mapping_wins_without_title_request(self):
        """本地库命中时直接用其标题，且不请求 Trakt 标题接口。"""
        item = _movie_item(original_title="原名", zh_title="译名", title="英文名")
        client = MagicMock()
        client.get_translations = AsyncMock(return_value={"ja": "另一个原名"})
        svc = TraktSyncService()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = "本地条目名"
            tasks = svc._collect_translation_tasks([item])
            await svc._fetch_translations_batch(tasks, client, [item])
            out = svc._convert_trakt_history_to_custom_item("u", item)
        client.get_translations.assert_not_called()
        assert tasks == []
        assert out.title == "本地条目名"
        assert out.ori_title is None

    @pytest.mark.asyncio
    async def test_translations_batch_cancelled_error_propagates(self):
        item = _movie_item(title="英文名")
        client = MagicMock()
        client.get_translations = AsyncMock(side_effect=asyncio.CancelledError())
        svc = TraktSyncService()
        with pytest.raises(asyncio.CancelledError):
            await svc._fetch_translations_batch(
                [("movies", "474180", 474180)], client, [item]
            )

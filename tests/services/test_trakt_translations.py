"""Trakt 翻译标题的取数与回填

电影与剧集共用 `get_translations(media, id)` 与同一套收集/回填逻辑：
一次请求取回全部语言，原名按记录的原语言选取、中文按 zh 选取。
本地 bangumi-data 能定位条目、或记录已有原名与中文译名时不发起请求。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.plugins.builtin.trakt.client import TraktAuthError, TraktClient
from app.plugins.builtin.trakt.models import TraktHistoryItem
from app.plugins.builtin.trakt.sync_service import TraktSyncService


def _movie_item(
    trakt_id: int = 474180,
    tmdb_id: int = 634649,
    language: str | None = None,
    original_title: str | None = None,
    zh_title: str | None = None,
) -> TraktHistoryItem:
    movie: dict = {
        "title": "Spider-Man: No Way Home",
        "year": 2021,
        "ids": {"trakt": trakt_id, "tmdb": tmdb_id},
    }
    for key, value in (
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


def _show_item(
    trakt_id: int = 76600,
    tmdb_id: int = 70523,
    language: str | None = None,
    original_title: str | None = None,
    zh_title: str | None = None,
) -> TraktHistoryItem:
    show: dict = {
        "title": "Re:Zero",
        "year": 2016,
        "ids": {"trakt": trakt_id, "tmdb": tmdb_id},
    }
    for key, value in (
        ("language", language),
        ("original_title", original_title),
        ("zh_title", zh_title),
    ):
        if value:
            show[key] = value
    return TraktHistoryItem(
        id=3,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="episode",
        show=show,
        episode={"season": 2, "number": 5},
    )


class TestCollectTranslationTasks:
    """任务收集：本地取不到才请求，按 (媒体, Trakt ID) 去重。"""

    def test_movie_without_titles_is_collected(self):
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_translation_tasks([_movie_item()])
        assert tasks == [("movies", "474180", 474180)]

    def test_show_without_titles_is_collected(self):
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_translation_tasks([_show_item()])
        assert tasks == [("shows", "76600", 76600)]

    def test_record_with_both_titles_is_skipped(self):
        item = _movie_item(original_title="原名", zh_title="译名")
        assert TraktSyncService()._collect_translation_tasks([item]) == []

    def test_local_mapping_is_skipped(self):
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = "本地标题"
            assert (
                TraktSyncService()._collect_translation_tasks(
                    [_movie_item(), _show_item()]
                )
                == []
            )

    def test_same_item_is_deduplicated(self):
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_translation_tasks(
                [_movie_item(), _movie_item()]
            )
        assert tasks == [("movies", "474180", 474180)]

    def test_movie_and_show_are_separate_tasks(self):
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            tasks = TraktSyncService()._collect_translation_tasks(
                [_movie_item(), _show_item()]
            )
        assert tasks == [("movies", "474180", 474180), ("shows", "76600", 76600)]

    def test_show_uses_episode_season_for_local_lookup(self):
        """剧集按 episode 的季号查本地映射，命中时不请求翻译。"""
        item = _show_item()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            TraktSyncService()._collect_translation_tasks([item])
        bd.get_title_by_tmdb_id.assert_called_with("tv/70523", season=2)

    def test_show_season_mapping_hit_skips_request(self):
        """带季映射命中时跳过该剧集的翻译请求。"""
        item = _show_item()
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = "本地剧集名"
            assert TraktSyncService()._collect_translation_tasks([item]) == []

    def test_other_item_types_are_skipped(self):
        """评分、收藏等非观看类型不纳入翻译任务。"""
        item = TraktHistoryItem(
            id=9,
            watched_at="2026-12-11T19:22:00.000Z",
            action="rating",
            type="rating",
        )
        assert TraktSyncService()._collect_translation_tasks([item]) == []


class TestFetchTranslations:
    """回填：原名按原语言取、中文按 zh 取，写入 payload 对应字段。"""

    @staticmethod
    def _client(titles: dict[str, str]) -> MagicMock:
        client = MagicMock()
        client.get_translations = AsyncMock(return_value=titles)
        return client

    @pytest.mark.asyncio
    async def test_movie_titles_are_filled_back(self):
        item = _movie_item(language="ja")
        client = self._client(
            {"ja": "原名标题", "zh": "中文标题", "en": "English Title"}
        )
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)], client, [item]
        )
        assert item.movie["original_title"] == "原名标题"
        assert item.movie["zh_title"] == "中文标题"
        assert client.get_translations.await_count == 1

    @pytest.mark.asyncio
    async def test_show_titles_are_filled_back(self):
        item = _show_item(language="ja")
        client = self._client({"ja": "Re:ゼロ", "zh": "从零开始"})
        await TraktSyncService()._fetch_translations_batch(
            [("shows", "76600", 76600)], client, [item]
        )
        assert item.show["original_title"] == "Re:ゼロ"
        assert item.show["zh_title"] == "从零开始"

    @pytest.mark.asyncio
    async def test_english_original_language_uses_en_title(self):
        item = _movie_item(language="en")
        client = self._client({"en": "English Title", "zh": "中文标题"})
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)], client, [item]
        )
        assert item.movie["original_title"] == "English Title"

    @pytest.mark.asyncio
    async def test_missing_language_falls_back_to_en(self):
        item = _movie_item()
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)], self._client({"en": "标题"}), [item]
        )
        assert item.movie["original_title"] == "标题"

    @pytest.mark.asyncio
    async def test_empty_titles_leave_record_unchanged(self):
        item = _movie_item()
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)], self._client({}), [item]
        )
        assert "original_title" not in item.movie
        assert "zh_title" not in item.movie

    @pytest.mark.asyncio
    async def test_existing_titles_are_not_overwritten(self):
        item = _movie_item(original_title="既存原名", zh_title="既存中文")
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)],
            self._client({"ja": "新原名", "zh": "新中文"}),
            [item],
        )
        assert item.movie["original_title"] == "既存原名"
        assert item.movie["zh_title"] == "既存中文"

    @pytest.mark.asyncio
    async def test_auth_error_propagates(self):
        client = MagicMock()
        client.get_translations = AsyncMock(side_effect=TraktAuthError("401"))
        with pytest.raises(TraktAuthError):
            await TraktSyncService()._fetch_translations_batch(
                [("movies", "474180", 474180)], client, []
            )

    @pytest.mark.asyncio
    async def test_empty_task_list_makes_no_request(self):
        client = self._client({"ja": "标题"})
        await TraktSyncService()._fetch_translations_batch([], client, [])
        client.get_translations.assert_not_called()

    @pytest.mark.asyncio
    async def test_other_item_types_are_skipped_on_fetch(self):
        """非观看类型在回填阶段同样被跳过，不抛异常。"""
        item = TraktHistoryItem(
            id=9,
            watched_at="2026-12-11T19:22:00.000Z",
            action="rating",
            type="rating",
        )
        client = MagicMock()
        client.get_translations = AsyncMock(return_value={"ja": "标题"})
        await TraktSyncService()._fetch_translations_batch(
            [("movies", "474180", 474180)], client, [item]
        )
        assert item.movie is None


class TestClientTranslations:
    """客户端翻译端点：一次取回全部语言。"""

    @pytest.fixture
    def mock_config(self):
        with patch("app.plugins.builtin.trakt.client.config_manager") as mock_cm:
            mock_cm.get_trakt_config.return_value = {"client_id": "test_client_id"}
            yield mock_cm

    @pytest.mark.asyncio
    @respx.mock
    async def test_returns_all_languages(self, mock_config):
        route = respx.get("https://api.trakt.tv/movies/1268606/translations").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"title": "名探偵コナン ハイウェイの堕天使", "language": "ja"},
                    {"title": "名侦探柯南 高速公路的堕天使", "language": "zh"},
                ],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 1268606)
        assert result == {
            "ja": "名探偵コナン ハイウェイの堕天使",
            "zh": "名侦探柯南 高速公路的堕天使",
        }
        assert route.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_show_media_uses_shows_endpoint(self, mock_config):
        route = respx.get("https://api.trakt.tv/shows/76600/translations").mock(
            return_value=httpx.Response(
                200, json=[{"title": "Re:ゼロ", "language": "ja"}]
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("shows", 76600)
        assert result == {"ja": "Re:ゼロ"}
        assert route.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_language_filter(self, mock_config):
        route = respx.get("https://api.trakt.tv/movies/1268606/translations/ja").mock(
            return_value=httpx.Response(
                200, json=[{"title": "日本語タイトル", "language": "ja"}]
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 1268606, "ja")
        assert result == {"ja": "日本語タイトル"}
        assert route.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_entries_without_title_or_language_are_skipped(self, mock_config):
        respx.get("https://api.trakt.tv/movies/1268606/translations").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"language": "ja"},
                    {"title": "标题"},
                    {"title": "有效", "language": "zh"},
                ],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 1268606)
        assert result == {"zh": "有效"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_non_dict_entries_are_skipped(self, mock_config):
        """响应中的非对象条目被跳过，不影响其余条目。"""
        respx.get("https://api.trakt.tv/movies/474180/translations").mock(
            return_value=httpx.Response(
                200,
                json=["字符串", None, {"title": "有效", "language": "ja"}],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 474180)
        assert result == {"ja": "有效"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_chinese_prefers_simplified_variant(self, mock_config):
        """zh 的多个地区译名中优先取简体（cn > sg > tw > hk）。"""
        respx.get("https://api.trakt.tv/movies/474180/translations").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"title": "蜘蛛俠：不戰無歸", "language": "zh", "country": "hk"},
                    {"title": "蜘蛛人：無家日", "language": "zh", "country": "tw"},
                    {"title": "蜘蛛侠：英雄无归", "language": "zh", "country": "sg"},
                ],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 474180)
        assert result == {"zh": "蜘蛛侠：英雄无归"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_chinese_mainland_variant_wins_over_singapore(self, mock_config):
        """cn 与 sg 同时存在时取 cn。"""
        respx.get("https://api.trakt.tv/movies/474180/translations").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"title": "新加坡译名", "language": "zh", "country": "sg"},
                    {"title": "大陆译名", "language": "zh", "country": "cn"},
                ],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 474180)
        assert result == {"zh": "大陆译名"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_chinese_falls_back_to_traditional(self, mock_config):
        """只有繁体译名时仍取该译名。"""
        respx.get("https://api.trakt.tv/movies/474180/translations").mock(
            return_value=httpx.Response(
                200,
                json=[{"title": "蜘蛛人：無家日", "language": "zh", "country": "tw"}],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 474180)
        assert result == {"zh": "蜘蛛人：無家日"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_duplicate_language_keeps_first_title(self, mock_config):
        respx.get("https://api.trakt.tv/movies/1268606/translations").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"title": "首个", "language": "zh"},
                    {"title": "第二个", "language": "zh"},
                ],
            )
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 1268606)
        assert result == {"zh": "首个"}

    @pytest.mark.asyncio
    @respx.mock
    async def test_empty_list_returns_empty(self, mock_config):
        respx.get("https://api.trakt.tv/movies/1268606/translations").mock(
            return_value=httpx.Response(200, json=[])
        )
        client = TraktClient(access_token="test_token")
        async with client:
            result = await client.get_translations("movies", 1268606)
        assert result == {}

    @pytest.mark.asyncio
    @respx.mock
    async def test_request_error_returns_empty(self, mock_config):
        respx.get("https://api.trakt.tv/movies/1268606/translations").mock(
            side_effect=httpx.ConnectError("boom")
        )
        client = TraktClient(access_token="test_token")
        with patch(
            "app.plugins.builtin.trakt.client.asyncio.sleep", new_callable=AsyncMock
        ):
            async with client:
                result = await client.get_translations("movies", 1268606)
        assert result == {}

    @pytest.mark.asyncio
    async def test_unexpected_error_returns_empty(self, mock_config):
        client = TraktClient(access_token="test_token")
        with patch.object(
            client, "_make_request", new_callable=AsyncMock
        ) as make_request:
            make_request.side_effect = RuntimeError("boom")
            result = await client.get_translations("movies", 1268606)
        assert result == {}

    @pytest.mark.asyncio
    async def test_auth_error_propagates(self, mock_config):
        client = TraktClient(access_token="test_token")
        with patch.object(
            client, "_make_request", new_callable=AsyncMock
        ) as make_request:
            make_request.side_effect = TraktAuthError("401")
            with pytest.raises(TraktAuthError):
                await client.get_translations("movies", 1268606)

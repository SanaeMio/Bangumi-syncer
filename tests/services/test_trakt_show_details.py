"""Trakt 剧集的详情回填与转换

剧集与电影共用翻译端点与回填逻辑（见 test_trakt_translations.py）：本地
bangumi-data 有映射时直接用本地标题；无映射时按「条目原名 → 中文译名 →
Trakt 英文名」取用，并复用 episode.first_aired 作为发行日期。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.trakt.models import TraktHistoryItem
from app.plugins.builtin.trakt.sync_service import TraktSyncService


def _show_item(
    original_title: str | None = None,
    zh_title: str | None = None,
    language: str | None = None,
    first_aired: str | None = None,
) -> TraktHistoryItem:
    show: dict = {
        "title": "Re:Zero",
        "year": 2016,
        "ids": {"trakt": 76600, "tmdb": 70523},
    }
    for key, value in (
        ("original_title", original_title),
        ("zh_title", zh_title),
        ("language", language),
        ("first_aired", first_aired),
    ):
        if value:
            show[key] = value
    episode: dict = {"season": 2, "number": 5}
    if first_aired:
        episode["first_aired"] = first_aired
    return TraktHistoryItem(
        id=3,
        watched_at="2026-12-11T19:22:00.000Z",
        action="watch",
        type="episode",
        show=show,
        episode=episode,
    )


class TestShowDetailsBackfill:
    """剧集详情回填 language，供原名判定。"""

    @pytest.mark.asyncio
    async def test_language_is_filled_back(self):
        item = _show_item()
        client = MagicMock()
        client.get_show_info = AsyncMock(return_value={"language": "ja"})
        await TraktSyncService()._fetch_details_batch(
            [("76600", "episode", 76600)], client, False, {}, {}, [item]
        )
        assert item.show["language"] == "ja"


class TestShowConversion:
    """剧集转换层：标题优先级与日期来源。"""

    @pytest.mark.asyncio
    async def test_original_title_is_primary(self):
        """原名进 title、中文译名进 ori_title。"""
        item = _show_item(
            original_title="Re:ゼロから始める異世界生活",
            zh_title="从零开始的异世界生活",
        )
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.title == "Re:ゼロから始める異世界生活"
        assert out.ori_title == "从零开始的异世界生活"

    @pytest.mark.asyncio
    async def test_local_mapping_wins(self):
        """本地映射命中时以其标题为准，ori_title 不重复。"""
        item = _show_item(original_title="原名", zh_title="译名")
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = "本地剧集名"
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.title == "本地剧集名"
        assert out.ori_title is None

    @pytest.mark.asyncio
    async def test_first_aired_is_release_date(self):
        """episode.first_aired 作为发行日期。"""
        item = _show_item(first_aired="2020-09-10T01:00:00.000Z")
        with patch("app.plugins.builtin.trakt.sync_service.bangumi_data") as bd:
            bd.get_title_by_tmdb_id.return_value = None
            out = TraktSyncService()._convert_trakt_history_to_custom_item("u", item)
        assert out.release_date == "2020-09-10"

"""BangumiData 索引构建 Mixin

职责：
- 构建 TMDB id → 番剧名映射（供 trakt 同步快速查找）
- 构建标题 → item 精确匹配索引（加速常用查找）
- 根据 TMDB id 与可选季度查询番剧名
- 根据 TMDB 集级起点推算条目归属与条目内集号
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.core.logging import logger
from app.utils.season_suffix import (
    SCOPE_TMDB_TITLE,
    has_season_marker,
    strip_season_markers,
)

# TMDB 集级 site id：tv/{id}/season/{season}/episode/{start}
# 用于表达「TMDB 未把该作品拆成多季」时，某个 bangumi-data 条目从合并季的
# 第 start 集开始。同一 base 可有多个起点，按顺序划出各条目的集边界。
_TMDB_EPISODE_KEY = re.compile(r"^(tv/\d+)/season/(\d+)/episode/(\d+)$")


@dataclass(frozen=True)
class TmdbEpisodeMatch:
    """集级起点命中的条目与换算结果。"""

    subject_id: str
    title: str
    begin: str
    start_episode: int
    target_episode: int


@dataclass(frozen=True)
class _TmdbEpisodeRange:
    """单个集级起点对应的条目信息，按 start_episode 升序组成集边界。"""

    start_episode: int
    subject_id: str
    title: str
    begin: str


class IndexMixin:
    """索引构建与查询相关方法"""

    @staticmethod
    def _parse_begin(raw: str) -> datetime:
        """将 bangumi-data 的 begin 字段解析为 datetime，解析失败返回最大日期。"""
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return datetime.max.replace(tzinfo=timezone.utc)

    def _build_tmdb_mapping(self) -> None:
        """构建 TMDB id 到番剧名的映射。

        同一 TMDB 可能对应多个季度条目，同一 key 冲突时选择最优：
        - 优先选任意标题均不含季度标记的条目。
        - 均含标记时选元数据日期最早的条目。
        - 多条目时去除尾部季度标识符。

        ``tv/{id}/season/{season}/episode/{start}`` 形式的 site id 额外构建
        集边界索引：这类 key 表示「TMDB 未拆分季度」时某个条目从合并季的
        第 start 集开始，据此可把媒体集号换算成条目内集号。
        """
        # 幂等：无论从 __init__ / _parse_data 对称重建 / _ensure_tmdb_mapping
        # 哪条路径进入，都从干净状态全量构建
        self._cache_tmdb_mapping.clear()
        self._cache_tmdb_begin.clear()
        if not hasattr(self, "_cache_tmdb_lang"):
            self._cache_tmdb_lang = {}
        else:
            self._cache_tmdb_lang.clear()
        if not hasattr(self, "_cache_bangumi_id_lang"):
            self._cache_bangumi_id_lang = {}
        else:
            self._cache_bangumi_id_lang.clear()
        if not hasattr(self, "_cache_tmdb_bangumi_id"):
            self._cache_tmdb_bangumi_id = {}
        else:
            self._cache_tmdb_bangumi_id.clear()
        self._cache_tmdb_episode_ranges.clear()

        candidates: dict[str, list[dict[str, Any]]] = {}
        ranges: dict[tuple[str, int], list[_TmdbEpisodeRange]] = {}
        for item in self._parse_data():
            lang = str(item.get("lang") or "").strip()
            tmdb_id_found = None
            bangumi_id_found = None
            for site in item.get("sites", []):
                site_name = site.get("site")
                if site_name == "tmdb" and tmdb_id_found is None:
                    tmdb_id_found = site.get("id")
                elif site_name == "bangumi" and bangumi_id_found is None:
                    site_id = site.get("id")
                    if site_id:
                        bangumi_id_found = str(site_id)
                if tmdb_id_found is not None and bangumi_id_found is not None:
                    break

            if lang and bangumi_id_found:
                self._cache_bangumi_id_lang[bangumi_id_found] = lang

            # 提取 TMDB id
            if tmdb_id_found is not None:
                title = item.get("title", "")
                if title.strip():
                    candidates.setdefault(tmdb_id_found, []).append(item)
                    self._collect_episode_range(tmdb_id_found, item, ranges)
                if lang:
                    self._cache_tmdb_lang.setdefault(tmdb_id_found, lang)
                if bangumi_id_found:
                    self._cache_tmdb_bangumi_id.setdefault(
                        tmdb_id_found, bangumi_id_found
                    )

        selected_count = 0
        multi_count = 0
        for tmdb_id, entries in candidates.items():
            if len(entries) == 1:
                item = entries[0]
                self._cache_tmdb_mapping[tmdb_id] = item.get("title", "")
                self._cache_tmdb_begin[tmdb_id] = item.get("begin", "") or ""
                entry_lang = str(item.get("lang") or "").strip()
                if entry_lang:
                    self._cache_tmdb_lang[tmdb_id] = entry_lang
                entry_bgm_id = self._extract_bangumi_id(item)
                if entry_bgm_id:
                    self._cache_tmdb_bangumi_id[tmdb_id] = entry_bgm_id
                selected_count += 1
            else:
                multi_count += 1
                self._cache_tmdb_mapping[tmdb_id] = self._pick_best_tmdb_title(
                    entries, strip_suffix=True
                )
                # begin 与 lang / bangumi_id 取选中条目的值
                no_season = [e for e in entries if not self._has_season_indicator(e)]
                picks = no_season if no_season else entries
                picks.sort(key=lambda e: self._parse_begin(e.get("begin", "") or ""))
                self._cache_tmdb_begin[tmdb_id] = picks[0].get("begin", "") or ""
                pick_lang = str(picks[0].get("lang") or "").strip()
                if pick_lang:
                    self._cache_tmdb_lang[tmdb_id] = pick_lang
                pick_bgm_id = self._extract_bangumi_id(picks[0])
                if pick_bgm_id:
                    self._cache_tmdb_bangumi_id[tmdb_id] = pick_bgm_id

        for key in ranges:
            ranges[key].sort(key=lambda r: r.start_episode)
        self._cache_tmdb_episode_ranges.update(ranges)

        logger.info(
            f"TMDB 映射构建完成，共 {len(candidates)} 个唯一 ID "
            f"({selected_count} 单节目, {multi_count} 多节目)"
        )

    @staticmethod
    def _collect_episode_range(
        tmdb_id: str,
        item: dict[str, Any],
        ranges: dict[tuple[str, int], list[_TmdbEpisodeRange]],
    ) -> None:
        """登记集级 site id 对应的条目起点。

        只接纳带 ``site=bangumi`` 的条目：换算结果要直接作为目标 subject_id，
        缺 id 时无法安全定位，交给既有匹配链处理。
        """
        if not isinstance(tmdb_id, str):
            return
        match = _TMDB_EPISODE_KEY.match(tmdb_id)
        if not match:
            return
        subject_id = ""
        for site in item.get("sites", []):
            if site.get("site") == "bangumi" and site.get("id"):
                subject_id = str(site["id"])
                break
        if not subject_id:
            return
        base, season, start = match.group(1), int(match.group(2)), int(match.group(3))
        # 起点 1 与基 key 等价，不构成分段；只有起点 >= 2 才表达集边界。
        if start < 2:
            return
        ranges.setdefault((base, season), []).append(
            _TmdbEpisodeRange(
                start_episode=start,
                subject_id=subject_id,
                title=item.get("title", ""),
                begin=item.get("begin", "") or "",
            )
        )

    @staticmethod
    def _item_all_titles(item: dict[str, Any]) -> list[str]:
        """提取条目的所有标题（原标题 + 简繁翻译），供季度检测。"""
        titles: list[str] = []
        raw = item.get("title", "")
        if raw.strip():
            titles.append(raw)
        tr = item.get("titleTranslate") or {}
        for lang in ("zh-Hans", "zh-Hant"):
            for t in tr.get(lang, []):
                if t and t.strip():
                    titles.append(t)
        return titles

    @classmethod
    def _has_season_indicator(cls, item: dict[str, Any]) -> bool:
        """检测条目的任一标题是否包含季度标记。"""
        return any(
            has_season_marker(t, SCOPE_TMDB_TITLE) for t in cls._item_all_titles(item)
        )

    @classmethod
    def _pick_best_tmdb_title(
        cls, entries: list[dict[str, Any]], strip_suffix: bool = False
    ) -> str:
        """从同一 TMDB 的多条记录中选择最佳标题。

        优先级：任意标题均无季度标记 > 日期最早。
        因为同一季度不同 part 共享 TMDB，季标检测先于日期兜底。
        """

        no_season = [e for e in entries if not cls._has_season_indicator(e)]
        picks = no_season if no_season else entries
        picks.sort(key=lambda e: cls._parse_begin(e.get("begin", "") or ""))
        title = picks[0].get("title", "")

        if strip_suffix and len(entries) > 1:
            title = strip_season_markers(title, SCOPE_TMDB_TITLE)
        return title

    def _build_title_index(self) -> None:
        """构建标题→item 精确匹配索引，加速常用查找"""
        self._title_index.clear()
        for item in self._parse_data():
            # 原标题（通常是日文），过滤空白标题
            raw_title = item.get("title")
            if raw_title and raw_title.strip():
                self._title_index.setdefault(raw_title, []).append(item)
            # 中文翻译标题，过滤空白标题
            if "titleTranslate" in item and "zh-Hans" in item["titleTranslate"]:
                for zh_title in item["titleTranslate"]["zh-Hans"]:
                    if zh_title and zh_title.strip():
                        self._title_index.setdefault(zh_title, []).append(item)
        logger.info(f"标题索引构建完成，共 {len(self._title_index)} 个唯一标题")

    def _ensure_tmdb_mapping(self) -> None:
        """TMDB 映射为空时懒重建（reload_config 清空映射后首次查询触发）。

        双重检查锁防止并发同步 worker 重复解析与重复构建；
        数据缓存缺失时先触发 _parse_data（解析完成后对称重建映射）。
        """
        if not self._cache_tmdb_mapping:
            with self._build_lock:
                if not self._cache_tmdb_mapping:
                    if self._data_cache is None:
                        # 生成器体在首个 yield 前完成解析与索引重建
                        next(iter(self._parse_data()), None)
                    if not self._cache_tmdb_mapping:
                        self._build_tmdb_mapping()

    def get_title_by_tmdb_id(
        self, tmdb_id: str, season: int | None = None
    ) -> str | None:
        """根据 TMDB id 获取番剧名。

        Args:
            tmdb_id: TMDB id（形如 tv/94664 或 movie/10387）
            season: 季编号，提供时优先查 {tmdb_id}/season/{season}

        Returns:
            番剧名或 None
        """
        self._ensure_tmdb_mapping()
        if season is not None:
            title = self._cache_tmdb_mapping.get(f"{tmdb_id}/season/{season}", None)
            if title:
                return title
        return self._cache_tmdb_mapping.get(tmdb_id, None)

    def get_begin_by_tmdb_id(self, tmdb_id: str, season: int | None = None) -> str:
        """根据 TMDB id 获取条目的开始日期。

        Args:
            tmdb_id: TMDB id（形如 tv/94664 或 movie/10387）
            season: 季编号，提供时优先查 {tmdb_id}/season/{season}

        Returns:
            开始日期字符串（空字符串表示未找到）
        """
        self._ensure_tmdb_mapping()
        if not hasattr(self, "_cache_tmdb_begin"):
            return ""
        if season is not None:
            begin = self._cache_tmdb_begin.get(f"{tmdb_id}/season/{season}", "")
            if begin:
                return begin
        return self._cache_tmdb_begin.get(tmdb_id, "")

    def get_lang_by_tmdb_id(self, tmdb_id: str, season: int | None = None) -> str:
        """根据 TMDB id 获取条目的原语言代码（如 ja / zh-Hans / en）。"""
        self._ensure_tmdb_mapping()
        cache = getattr(self, "_cache_tmdb_lang", None)
        if not cache:
            return ""
        if season is not None:
            lang = cache.get(f"{tmdb_id}/season/{season}", "")
            if lang:
                return lang
        return cache.get(tmdb_id, "")

    def get_lang_by_bangumi_id(self, subject_id: str | int) -> str:
        """根据 Bangumi subject_id 获取条目的原语言代码（零网络开销）。"""
        sid = str(subject_id or "").strip()
        if not sid:
            return ""
        self._ensure_tmdb_mapping()
        cache = getattr(self, "_cache_bangumi_id_lang", None)
        if not cache:
            return ""
        return cache.get(sid, "")

    @staticmethod
    def _extract_bangumi_id(item: dict[str, Any]) -> str:
        for site in item.get("sites", []):
            if site.get("site") == "bangumi" and site.get("id"):
                return str(site["id"]).strip()
        return ""

    def get_bangumi_id_by_tmdb_id(self, tmdb_id: str, season: int | None = None) -> str:
        """根据 TMDB id 获取对应的 Bangumi subject_id（零网络开销）。"""
        self._ensure_tmdb_mapping()
        cache = getattr(self, "_cache_tmdb_bangumi_id", None)
        if not cache:
            return ""
        if season is not None:
            bgm_id = cache.get(f"{tmdb_id}/season/{season}", "")
            if bgm_id:
                return bgm_id
        return cache.get(tmdb_id, "")

    def resolve_tmdb_episode(
        self, tmdb_id: str, season: int, episode: int
    ) -> TmdbEpisodeMatch | None:
        """按集级起点换算目标条目与条目内集号。

        ``tv/{id}/season/{s}/episode/{start}`` 表示某个 bangumi-data 条目在
        TMDB 未拆分季度的合并季里从第 ``start`` 集开始。取不大于请求集号
        的最大起点，该起点所属条目即目标条目，条目内集号为
        ``episode - start + 1``。请求集号落在首个起点之前时返回 None ——
        此时属于基 key 条目，沿用既有匹配链。

        Args:
            tmdb_id: TMDB 基 id（形如 tv/278043）
            season: 请求的季编号
            episode: 请求的集编号（媒体库集号）

        Returns:
            命中的条目与换算结果；无集边界或请求集号落在首个起点之前时为 None
        """
        self._ensure_tmdb_mapping()
        if (
            not isinstance(season, int)
            or not isinstance(episode, int)
            or episode < 1
            or season < 0
        ):
            return None
        entries = self._cache_tmdb_episode_ranges.get((tmdb_id, season))
        if not entries:
            return None
        picked: _TmdbEpisodeRange | None = None
        for entry in entries:
            if entry.start_episode > episode:
                break
            picked = entry
        if picked is None:
            return None
        return TmdbEpisodeMatch(
            subject_id=picked.subject_id,
            title=picked.title,
            begin=picked.begin,
            start_episode=picked.start_episode,
            target_episode=episode - picked.start_episode + 1,
        )

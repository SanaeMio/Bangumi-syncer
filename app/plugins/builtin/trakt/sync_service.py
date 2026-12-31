"""
Trakt 数据同步服务
"""

import asyncio
import time
from datetime import datetime, timedelta
from typing import Any

from app.core import accounts
from app.core.background_tasks import register_background_task
from app.core.config import config_manager
from app.core.database import database_manager
from app.core.logging import logger
from app.models.sync import CustomItem
from app.plugins.builtin.bangumi_data.data import bangumi_data
from app.plugins.builtin.bangumi_data.data.index import TmdbEpisodeMatch
from app.plugins.builtin.trakt.auth import trakt_auth_service
from app.plugins.builtin.trakt.client import (
    TraktAuthError,
    TraktClient,
    TraktClientFactory,
)
from app.plugins.builtin.trakt.models import TraktHistoryItem, TraktSyncResult
from app.plugins.builtin.trakt.token_refresher import (
    STATUS_OK as BEARER_REFRESH_OK,
    refresh_user_bearer,
)
from app.services.base.notifier_helpers import notify_source_event
from app.services.mapping_service import mapping_service
from app.services.notification_service import notification_service
from app.services.sync_service import sync_service
from app.utils.media_type_detector import normalize_source_media_type
from app.utils.region_detector import (
    detect_subject_regions,
    evaluate_region_filter,
    format_region_names,
)


class TraktSyncService:
    """Trakt 数据同步服务"""

    def __init__(self):
        self._active_syncs: dict[str, asyncio.Task] = {}
        self._sync_results: dict[str, TraktSyncResult] = {}
        # 同一用户的同步互斥：手动任务去重复用、定时/手动共享运行标记
        self._active_user_tasks: dict[str, str] = {}
        self._running_users: set[str] = set()

    async def sync_user_trakt_data(
        self,
        user_id: str,
        full_sync: bool = False,
        sync_types: list[str] | None = None,
    ) -> TraktSyncResult:
        """同步用户的 Trakt 数据（同一用户同时只允许一个同步在运行）。

        手动同步与定时同步可能在同一时刻触发同一用户；后到的调用直接跳过，
        避免重复拉取历史、重复调用 Bangumi 与重复写同步记录。
        """
        if user_id in self._running_users:
            logger.info(f"用户 {user_id} 已有 Trakt 同步任务正在运行，跳过本次触发")
            return TraktSyncResult(
                success=True,
                message="已有 Trakt 同步任务正在运行，跳过本次触发",
                synced_count=0,
                skipped_count=0,
                error_count=0,
                skipped_due_to_overlap=True,
                details={},
            )
        self._running_users.add(user_id)
        try:
            return await self._sync_user_trakt_data_inner(
                user_id, full_sync, sync_types
            )
        finally:
            self._running_users.discard(user_id)

    async def _sync_user_trakt_data_inner(
        self,
        user_id: str,
        full_sync: bool = False,
        sync_types: list[str] | None = None,
    ) -> TraktSyncResult:
        """同步用户的 Trakt 数据

        Args:
            user_id: 用户ID
            full_sync: 是否全量同步（忽略上次同步时间）
            sync_types: 同步类型列表，可选 ['history', 'ratings', 'collection']

        Returns:
            同步结果
        """
        if sync_types is None:
            sync_types = ["history"]  # 默认只同步观看历史

        # 获取用户的 Trakt 配置
        config = await asyncio.to_thread(
            trakt_auth_service.get_user_trakt_config, user_id
        )
        if config is None:
            return TraktSyncResult(
                success=False,
                message="Trakt 配置不存在",
                error_count=1,
                synced_count=0,
                skipped_count=0,
                details={},
            )

        if not config.access_token:
            return TraktSyncResult(
                success=False,
                message="Trakt 未配置凭证，请先授权或填写 Bearer 凭证",
                error_count=1,
                synced_count=0,
                skipped_count=0,
                details={},
            )

        # 检查令牌是否过期
        if config.is_token_expired():
            logger.warning(f"用户 {user_id} 的 Trakt 令牌已过期，尝试刷新")
            if not await self._refresh_trakt_token(user_id, config):
                return TraktSyncResult(
                    success=False,
                    message="Trakt 令牌过期且刷新失败",
                    error_count=1,
                    synced_count=0,
                    skipped_count=0,
                    details={},
                )
            # 刷新后重新获取配置
            config = await asyncio.to_thread(
                trakt_auth_service.get_user_trakt_config, user_id
            )

        # 创建 Trakt 客户端
        if config is None:
            return TraktSyncResult(
                success=False,
                message="Trakt 配置不存在",
                error_count=1,
                synced_count=0,
                skipped_count=0,
                details={},
            )

        # 同步主体；遇到 401（TraktAuthError）自动刷新凭证并重建客户端重试一次。
        # 首次创建客户端也在循环内：创建时 401 同样触发刷新重试。
        client: TraktClient | None = None
        auth_retried = False
        try:
            while True:
                try:
                    if client is None:
                        client = await TraktClientFactory.create_client(
                            config.access_token, auth_type=config.auth_type
                        )
                        if not client:
                            return TraktSyncResult(
                                success=False,
                                message="创建 Trakt 客户端失败",
                                error_count=1,
                                synced_count=0,
                                skipped_count=0,
                                details={},
                            )

                    synced_count = 0
                    skipped_count = 0
                    error_count = 0
                    details = {}

                    # 同步观看历史（评分与收藏同步暂未实现）
                    if "history" in sync_types:
                        logger.info(f"开始同步用户 {user_id} 的 Trakt 观看历史")
                        history_result = await self._sync_watched_history(
                            user_id, client, config, full_sync
                        )
                        synced_count += history_result.synced_count
                        skipped_count += history_result.skipped_count
                        error_count += history_result.error_count
                        details["history"] = history_result.details

                    # 更新最后同步时间（只要没有错误就更新）
                    # 只写 last_sync_time，不触碰 token 列：避免用本次同步开始时
                    # 读到的旧 token 覆盖并发刷新（心跳等）旋转后的新 token
                    if error_count == 0 and config is not None:
                        config.last_sync_time = int(time.time())
                        await asyncio.to_thread(
                            database_manager.update_trakt_config_fields,
                            config.user_id,
                            {"last_sync_time": config.last_sync_time},
                        )

                    success = error_count == 0

                    return TraktSyncResult(
                        success=success,
                        message=f"同步完成: {synced_count} 成功, {skipped_count} 跳过, {error_count} 失败",
                        synced_count=synced_count,
                        skipped_count=skipped_count,
                        error_count=error_count,
                        details=details,
                    )
                except TraktAuthError:
                    if auth_retried:
                        logger.error(f"用户 {user_id} 刷新凭证后仍认证失败")
                        return TraktSyncResult(
                            success=False,
                            message="Trakt 认证失败且刷新后仍失败",
                            error_count=1,
                            synced_count=0,
                            skipped_count=0,
                            details={},
                        )
                    auth_retried = True
                    logger.warning(f"用户 {user_id} 同步中遇到 401，刷新凭证后重试")
                    if not await self._refresh_trakt_token(user_id, config):
                        return TraktSyncResult(
                            success=False,
                            message="Trakt 认证失败且刷新失败",
                            error_count=1,
                            synced_count=0,
                            skipped_count=0,
                            details={},
                        )
                    # 重新读取配置并重建客户端（旋转式刷新已换新 token）
                    config = await asyncio.to_thread(
                        trakt_auth_service.get_user_trakt_config, user_id
                    )
                    if config is None:
                        return TraktSyncResult(
                            success=False,
                            message="Trakt 配置不存在",
                            error_count=1,
                            synced_count=0,
                            skipped_count=0,
                            details={},
                        )
                    if client is not None:
                        await client.close()
                    client = None  # 强制重建（刷新已换新 token）
                    continue
        except Exception as e:
            logger.error(f"同步 Trakt 数据失败: {e}")
            return TraktSyncResult(
                success=False,
                message=f"同步失败: {str(e)}",
                error_count=1,
                synced_count=0,
                skipped_count=0,
                details={},
            )
        finally:
            if client is not None:
                await client.close()

    async def _refresh_trakt_token(self, user_id: str, config) -> bool:
        """按凭证模式刷新 Trakt token。

        - oauth：走既有授权码流程（trakt_auth_service）
        - bearer：用 refresh_token 走官方 /oauth/token 旋转刷新。
          401 路径必须 force=True：本地 expires_at 可能仍认为有效（提前吊销/
          时钟差/粘贴了已旋转过的 token），按 slack 跳过会把「认证失败」
          误判成「刷新失败」。
        """
        if config.auth_type == "bearer":
            return await refresh_user_bearer(user_id, force=True) == BEARER_REFRESH_OK
        return await trakt_auth_service.refresh_token(user_id)

    def _filter_already_synced(
        self,
        syncable_items: list[TraktHistoryItem],
        full_sync: bool,
        synced_set: set,
    ) -> tuple[list[TraktHistoryItem], int]:
        """增量同步时过滤已同步记录，减少后续 API 请求。

        返回 (pending_items, skipped_count_increment)。
        """
        pending_items: list[TraktHistoryItem] = []
        skipped_count = 0
        for item in syncable_items:
            if (
                not full_sync
                and (item.trakt_item_id, item.watched_timestamp) in synced_set
            ):
                skipped_count += 1
            else:
                pending_items.append(item)
        logger.debug(f"去重后剩余 {len(pending_items)} 条待同步记录")
        return pending_items, skipped_count

    def _collect_detail_fetch_tasks(
        self,
        pending_items: list[TraktHistoryItem],
        sync_filter_enabled: bool,
        show_original_titles: dict[str, str],
        show_genres: dict[str, list[str]],
        collect_genres: bool = False,
        collect_region: bool = False,
        show_languages: dict[str, str] | None = None,
    ) -> list[tuple[str, str, int]]:
        """第一阶段：TMDB 过滤 + 按 (type, tid) 去重收集需要 API 请求的 tid。

        返回 fetch_tasks 列表 (tid, item_type, trakt_id_int)。
        命中 bangumi_data TMDB ID 的条目会直接写入 show_genres；
        collect_genres 表示调用方需要 genres 证据（类型过滤或三次元
        媒体类型判定），collect_region 表示调用方需要国家/语言证据做地区预过滤。
        """
        fetch_tasks: list[tuple[str, str, int]] = []  # (tid, item_type, trakt_id_int)
        seen_tasks: set[tuple[str, str]] = set()
        for item in pending_items:
            trakt_id = None
            need_details = sync_filter_enabled or collect_genres or collect_region
            if item.type == "episode" and item.show:
                show = item.show
                trakt_id = show.get("ids", {}).get("trakt")
                if not show.get("original_title") and not show.get("originalTitle"):
                    need_details = True
            elif item.type == "movie" and item.movie:
                trakt_id = item.movie.get("ids", {}).get("trakt")
                # 观看记录不带上映日期，需要详情端点补齐 released；
                # 该需求与类型过滤开关无关，避免关闭过滤后反而取不到日期
                if not item.movie.get("released"):
                    need_details = True
            if not trakt_id:
                continue
            tid = str(trakt_id)
            if need_details and tid not in show_original_titles:
                task_key = (item.type, tid)
                if task_key in seen_tasks:
                    continue
                # bangumi_data 仅收录动画条目，TMDB 命中则确认为动画；
                # 启用地区过滤时，仅当本地语言索引能确定地区才跳过 Trakt 详情请求
                if collect_genres or collect_region:
                    tmdb_key = ""
                    tmdb_season = None
                    if item.type == "episode" and item.show:
                        tmdb_id = item.show.get("ids", {}).get("tmdb")
                        if tmdb_id:
                            tmdb_key = f"tv/{tmdb_id}"
                            tmdb_season = (item.episode or {}).get("season")
                    elif item.type == "movie" and item.movie:
                        tmdb_id = item.movie.get("ids", {}).get("tmdb")
                        if tmdb_id:
                            tmdb_key = f"movie/{tmdb_id}"
                    if tmdb_key and bangumi_data.get_title_by_tmdb_id(
                        tmdb_key, season=tmdb_season
                    ):
                        if collect_genres:
                            show_genres[tid] = ["anime"]
                        can_skip_for_region = True
                        if collect_region:
                            raw_lang = bangumi_data.get_lang_by_tmdb_id(
                                tmdb_key, season=tmdb_season
                            )
                            lang = (
                                raw_lang.strip().lower()
                                if isinstance(raw_lang, str)
                                else ""
                            )
                            if (
                                lang
                                and detect_subject_regions(
                                    None, bangumi_data_lang=lang
                                ).regions
                            ):
                                if show_languages is not None:
                                    show_languages[tid] = lang
                            else:
                                can_skip_for_region = False
                        if can_skip_for_region:
                            logger.debug(
                                f"命中 bangumi_data 中 TMDB ID，跳过 Trakt 详情请求: {tmdb_key}"
                            )
                            seen_tasks.add(task_key)
                            continue
                seen_tasks.add(task_key)
                fetch_tasks.append((tid, item.type, trakt_id))
        return fetch_tasks

    async def _fetch_details_batch(
        self,
        fetch_tasks: list[tuple[str, str, int]],
        client: TraktClient,
        sync_filter_enabled: bool,
        show_original_titles: dict[str, str],
        show_genres: dict[str, list[str]],
        pending_items: list[TraktHistoryItem] | None = None,
        collect_genres: bool = False,
        show_countries: dict[str, str] | None = None,
        show_languages: dict[str, str] | None = None,
    ) -> None:
        """第二阶段：并发获取详情（Semaphore 控制并发避免触发速率限制）。

        将结果写入 show_original_titles、show_genres、show_countries 与 show_languages；
        电影详情里的 released 与 country/language 回填到观看记录。
        """
        if not fetch_tasks:
            return
        sem = asyncio.Semaphore(5)
        movie_payloads: dict[str, list[dict]] = {}
        show_payloads: dict[str, list[dict]] = {}
        for item in pending_items or []:
            if item.type == "movie" and item.movie:
                ids = item.movie.get("ids") or {}
                tid = str(ids.get("trakt") or "")
                if tid:
                    movie_payloads.setdefault(tid, []).append(item.movie)
            elif item.type == "episode" and item.show:
                ids = item.show.get("ids") or {}
                tid = str(ids.get("trakt") or "")
                if tid:
                    show_payloads.setdefault(tid, []).append(item.show)

        async def _fetch_one(
            tid: str, item_type: str, trakt_id_int: int
        ) -> tuple[str, str, dict | None]:
            async with sem:
                if item_type == "episode":
                    resp = await client.get_show_info(tid)
                else:
                    resp = await client.get_movie_info(trakt_id_int)
                return tid, item_type, resp

        results = await asyncio.gather(
            *[_fetch_one(t, it, tid_int) for t, it, tid_int in fetch_tasks],
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                if isinstance(result, TraktAuthError):
                    # 401：token 失效，向上传播触发整体刷新重试
                    raise result
                logger.debug(f"获取 Trakt 详情失败: {result}")
                continue
            tid, item_type, resp = result
            if resp:
                ot = resp.get("original_title")
                if ot:
                    show_original_titles[tid] = ot
                if collect_genres:
                    show_genres[tid] = resp.get("genres", [])
                country = str(resp.get("country") or "").strip().lower()
                language = str(resp.get("language") or "").strip().lower()
                if country and show_countries is not None:
                    show_countries[tid] = country
                if language and show_languages is not None:
                    show_languages[tid] = language
                if item_type == "movie":
                    for movie in movie_payloads.get(tid, []):
                        if resp.get("released") and not movie.get("released"):
                            movie["released"] = str(resp["released"])[:10]
                        if language and not movie.get("language"):
                            movie["language"] = language
                        if country and not movie.get("country"):
                            movie["country"] = country
                elif item_type == "episode":
                    for show in show_payloads.get(tid, []):
                        if language and not show.get("language"):
                            show["language"] = language
                        if country and not show.get("country"):
                            show["country"] = country

    def _apply_region_filter(
        self,
        item: TraktHistoryItem,
        allowed_regions: list[str] | tuple[str, ...],
        show_countries: dict[str, str],
        show_languages: dict[str, str],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
    ) -> bool:
        """制作地区预过滤：返回 True 表示应提前跳过该条目。"""
        if self._is_region_filtered_out(
            item,
            allowed_regions,
            show_countries,
            show_languages,
            show_original_titles,
            custom_mappings,
        ):
            payload = (
                (item.show or {}) if item.type == "episode" else (item.movie or {})
            )
            title = payload.get("title", "")
            tid = str((payload.get("ids") or {}).get("trakt") or "")
            country = show_countries.get(tid) or payload.get("country") or ""
            language = show_languages.get(tid) or payload.get("language") or ""
            allowed_text = format_region_names(allowed_regions)
            logger.debug(
                f"Trakt 地区过滤——跳过条目: {title} "
                f"(country={country}, language={language}, 允许={allowed_text})"
            )
            return True
        return False

    @staticmethod
    def _is_region_filtered_out(
        item: TraktHistoryItem,
        allowed_regions: list[str] | tuple[str, ...],
        show_countries: dict[str, str],
        show_languages: dict[str, str],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
    ) -> bool:
        """制作地区过滤判定（纯判定，无副作用；自定义映射豁免）。"""
        if not allowed_regions:
            return False
        payload = (item.show or {}) if item.type == "episode" else (item.movie or {})
        item_title = payload.get("title", "")
        trakt_id = (payload.get("ids") or {}).get("trakt")
        tid = str(trakt_id) if trakt_id else ""
        ori_title = (
            (show_original_titles.get(tid, "") if tid else "")
            or payload.get("original_title")
            or payload.get("originalTitle")
            or ""
        )
        zh_title = payload.get("zh_title") or ""
        if (
            (item_title and item_title in custom_mappings)
            or (ori_title and ori_title in custom_mappings)
            or (zh_title and zh_title in custom_mappings)
        ):
            return False
        manual_override: str | None = None
        tmdb_id = (payload.get("ids") or {}).get("tmdb")
        if tmdb_id:
            if item.type == "episode":
                tmdb_key = f"tv/{tmdb_id}"
                ep_info = item.episode or {}
                tmdb_season = ep_info.get("season")
                ep_num = ep_info.get("number")
            else:
                tmdb_key = f"movie/{tmdb_id}"
                tmdb_season = None
                ep_num = None
            bgm_id = ""
            if (
                item.type == "episode"
                and isinstance(tmdb_season, int)
                and isinstance(ep_num, int)
            ):
                ep_match = bangumi_data.resolve_tmdb_episode(
                    tmdb_key, tmdb_season, ep_num
                )
                if isinstance(ep_match, TmdbEpisodeMatch) and isinstance(
                    ep_match.subject_id, str
                ):
                    bgm_id = ep_match.subject_id.strip()
            if not bgm_id:
                raw_bgm_id = bangumi_data.get_bangumi_id_by_tmdb_id(
                    tmdb_key, season=tmdb_season
                )
                if isinstance(raw_bgm_id, str):
                    bgm_id = raw_bgm_id.strip()
            if bgm_id:
                try:
                    raw_override = database_manager.get_subject_region_override(bgm_id)
                    if isinstance(raw_override, str) and raw_override.strip():
                        manual_override = raw_override.strip().lower()
                except Exception as e:
                    logger.warning(f"Trakt 预过滤读取制作地区人工纠正失败: {e}")

        country = (show_countries.get(tid, "") if tid else "") or str(
            payload.get("country") or ""
        ).strip().lower()
        language = (show_languages.get(tid, "") if tid else "") or str(
            payload.get("language") or ""
        ).strip().lower()
        detected = detect_subject_regions(
            None,
            manual_override=manual_override,
            source_country=country or None,
            source_language=language or None,
        )
        decision = evaluate_region_filter(allowed_regions, detected)
        return not decision.allowed

    def _apply_genre_filter(
        self,
        item: TraktHistoryItem,
        sync_filter_enabled: bool,
        show_genres: dict[str, list[str]],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
    ) -> bool:
        """类型过滤：仅同步动画类型，除非命中映射。

        返回 True 表示应跳过该条目。
        """
        if self._is_genre_filtered_out(
            item,
            sync_filter_enabled,
            show_genres,
            show_original_titles,
            custom_mappings,
        ):
            show = item.show or {}
            title = show.get("title", "")
            genres = show_genres.get(
                str((show.get("ids") or {}).get("trakt") or ""), []
            )
            logger.debug(f"Trakt 类型过滤——跳过非动画条目: {title} (genres={genres})")
            return True
        return False

    @staticmethod
    def _has_anime_genre(genres: list[str] | None) -> bool:
        """genres 是否含动画类标签（Trakt 对动画剧集/动画电影使用这三种）。"""
        return bool(genres) and any(
            g in genres for g in ("anime", "donghua", "animation")
        )

    @staticmethod
    def _resolve_media_type(
        base: str,
        show_genres: dict[str, list[str]],
        trakt_id: Any,
        enable_real_action: bool = False,
    ) -> str:
        """按 Trakt genres 决定同步项的媒体类型

        非动画剧集/电影在启用三次元支持时按 ``real_action`` 同步，使匹配阶段
        只检索日剧/电影条目：Trakt 的剧集与动画都属 ``episode``，若按动画
        同步，日剧会命中同名动画条目（真实案例：Moon Knight 被匹配到
        ölmondnacht）。genres 为空（详情未取到）或未启用三次元支持时保持
        ``base``，沿用既有的类型推断。
        """
        if not enable_real_action:
            return normalize_source_media_type(base) or base
        genres = show_genres.get(str(trakt_id), []) if trakt_id else []
        if genres and not TraktSyncService._has_anime_genre(genres):
            return normalize_source_media_type("real_action") or "real_action"
        return normalize_source_media_type(base) or base

    @staticmethod
    def _is_genre_filtered_out(
        item: TraktHistoryItem,
        sync_filter_enabled: bool,
        show_genres: dict[str, list[str]],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
    ) -> bool:
        """类型过滤判定（纯判定，无副作用）。

        返回 True 表示该条目会被类型过滤跳过。供收集阶段预判，避免为
        注定被跳过的条目发起额外请求。
        """
        if not sync_filter_enabled:
            return False
        if item.type == "episode":
            show = item.show or {}
            item_title = show.get("title", "")
            trakt_id = (show.get("ids") or {}).get("trakt")
        else:
            m = item.movie or {}
            item_title = m.get("title", "")
            trakt_id = (m.get("ids") or {}).get("trakt")
        tid = str(trakt_id) if trakt_id else ""
        genres = show_genres.get(tid, []) if tid else []
        ori_title = show_original_titles.get(tid, "") if tid else ""
        if genres and not (
            TraktSyncService._has_anime_genre(genres)
            or item_title in custom_mappings
            or ori_title in custom_mappings
        ):
            return True
        return False

    @staticmethod
    def _bangumi_data_release_date(
        tmdb_key: str, season: int | None, episode_num: int
    ) -> str:
        """bangumi-data 能给出的该集/该季发行日期，取不到返回空串。

        集级起点（``tv/{id}/season/{s}/episode/{start}``）命中时给出该条目
        的 begin，否则回落到季级 key 与基 key 的 begin。
        """
        match = (
            bangumi_data.resolve_tmdb_episode(tmdb_key, season, episode_num)
            if season is not None
            else None
        )
        if isinstance(match, TmdbEpisodeMatch) and isinstance(match.begin, str):
            if match.begin:
                return match.begin[:10]
        begin = bangumi_data.get_begin_by_tmdb_id(tmdb_key, season=season)
        if begin and isinstance(begin, str):
            return begin[:10]
        return ""

    @staticmethod
    def _season_episode_key(item: TraktHistoryItem) -> tuple[str, int, int] | None:
        """观看记录对应的 (show, season, episode) 标识，取不到返回 None。

        show 标识用 Trakt 剧集 id，季与集号取整数形式；缺任一项或类型不合法
        时返回 None，调用方据此跳过该条目。
        """
        episode = item.episode or {}
        show = item.show or {}
        if not episode or not show:
            return None
        ids = show.get("ids") or {}
        show_id = ids.get("trakt")
        season = episode.get("season")
        number = episode.get("number")
        if not show_id or season is None or number is None:
            return None
        try:
            return (str(show_id), int(season), int(number))
        except (TypeError, ValueError):
            return None

    def _collect_translation_tasks(
        self, pending_items: list[TraktHistoryItem]
    ) -> list[tuple[str, str, int | str]]:
        """收集需要补齐原名与中文译名的条目，按媒体与 Trakt ID 去重。

        观看记录只带英文标题，部分 Bangumi 条目没有英文别名。本地已有
        标题（bangumi-data TMDB 映射、payload 的原名与中文译名）时跳过，
        与剧集整季取数的触发方式一致。
        """
        tasks: list[tuple[str, str, int | str]] = []
        seen: set[tuple[str, str]] = set()
        for item in pending_items:
            if item.type == "movie" and item.movie:
                media, payload = "movies", item.movie
                key_prefix = "movie/"
                season = None
            elif item.type == "episode" and item.show:
                media, payload = "shows", item.show
                key_prefix = "tv/"
                season = (item.episode or {}).get("season")
            else:
                continue
            if payload.get("original_title") and payload.get("zh_title"):
                continue
            ids = payload.get("ids") or {}
            trakt_id = ids.get("trakt")
            tmdb_id = ids.get("tmdb")
            if not trakt_id:
                continue
            if tmdb_id and bangumi_data.get_title_by_tmdb_id(
                f"{key_prefix}{tmdb_id}", season=season
            ):
                continue
            tid = str(trakt_id)
            key = (media, tid)
            if key in seen:
                continue
            seen.add(key)
            tasks.append((media, tid, trakt_id))
        return tasks

    async def _fetch_translations_batch(
        self,
        tasks: list[tuple[str, str, int | str]],
        client: TraktClient,
        pending_items: list[TraktHistoryItem],
    ) -> None:
        """并发获取翻译标题并回填到观看记录。

        一次请求取回全部语言：``language`` 指明的原语言作为原名回填到
        ``original_title``，``zh`` 作为中文译名回填到 ``zh_title``。
        两种标题经既有 title / ori_title 通道参与搜索。
        """
        if not tasks:
            return
        sem = asyncio.Semaphore(5)
        payloads: dict[tuple[str, str], list[dict]] = {}
        for item in pending_items:
            if item.type == "movie" and item.movie:
                media, payload = "movies", item.movie
            elif item.type == "episode" and item.show:
                media, payload = "shows", item.show
            else:
                continue
            ids = payload.get("ids") or {}
            tid = str(ids.get("trakt") or "")
            if tid:
                payloads.setdefault((media, tid), []).append(payload)

        async def _fetch_one(media: str, tid: str, trakt_id: int | str):
            async with sem:
                return media, tid, await client.get_translations(media, trakt_id)

        results = await asyncio.gather(
            *[_fetch_one(m, t, i) for m, t, i in tasks],
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                if isinstance(result, TraktAuthError):
                    # 401：token 失效，向上传播触发整体刷新重试
                    raise result
                logger.debug(f"获取 Trakt 翻译标题失败: {result}")
                continue
            media, tid, titles = result
            if not titles:
                continue
            for payload in payloads.get((media, tid), []):
                original_lang = payload.get("language")
                original_title = (
                    titles.get(original_lang) if original_lang else None
                ) or titles.get("en")
                if original_title and not payload.get("original_title"):
                    payload["original_title"] = original_title
                zh_title = titles.get("zh")
                if zh_title and not payload.get("zh_title"):
                    payload["zh_title"] = zh_title

    def _collect_season_air_date_tasks(
        self,
        pending_items: list[TraktHistoryItem],
        sync_filter_enabled: bool,
        show_genres: dict[str, list[str]],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
    ) -> list[tuple[str, int]]:
        """收集需要从 Trakt 取播出日期的季，按 (show, season) 去重。

        仅当该集在 Trakt 记录与 bangumi-data 中都取不到日期时才需要请求：
        本地数据能给出日期时不产生任何额外请求。类型过滤会跳过的条目
        同样不纳入，避免为注定不参与同步的剧集发请求。
        """
        tasks: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        for item in pending_items:
            episode = item.episode or {}
            show = item.show or {}
            if item.type != "episode" or not episode or not show:
                continue
            if episode.get("first_aired") or show.get("first_aired"):
                continue
            if self._is_genre_filtered_out(
                item,
                sync_filter_enabled,
                show_genres,
                show_original_titles,
                custom_mappings,
            ):
                continue
            key = self._season_episode_key(item)
            if key is None:
                continue
            tmdb_id = (show.get("ids") or {}).get("tmdb")
            if tmdb_id is not None:
                local_date = self._bangumi_data_release_date(
                    f"tv/{tmdb_id}", key[1], key[2]
                )
                if local_date:
                    continue
            season_key = (key[0], key[1])
            if season_key in seen:
                continue
            seen.add(season_key)
            tasks.append(season_key)
        return tasks

    async def _fetch_season_air_dates_batch(
        self,
        season_tasks: list[tuple[str, int]],
        client: TraktClient,
        pending_items: list[TraktHistoryItem],
    ) -> None:
        """并发获取整季剧集列表，把每集 first_aired 回填到观看记录。

        回填后转换层按 ``episode.first_aired`` 取日期，无需额外分支。
        同一季只请求一次；取不到日期的条目保持原样，转换层按既有回退链
        继续处理。
        """
        if not season_tasks:
            return
        sem = asyncio.Semaphore(5)

        async def _fetch_one(show_id: str, season: int):
            async with sem:
                return (
                    show_id,
                    season,
                    await client.get_season_episodes(show_id, season),
                )

        results = await asyncio.gather(
            *[_fetch_one(show_id, season) for show_id, season in season_tasks],
            return_exceptions=True,
        )
        air_dates: dict[tuple[str, int, int], str] = {}
        for result in results:
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                if isinstance(result, TraktAuthError):
                    # 401：token 失效，向上传播触发整体刷新重试
                    raise result
                logger.debug(f"获取 Trakt 整季剧集列表失败: {result}")
                continue
            show_id, season, episodes = result
            for ep in episodes:
                number = ep.get("number")
                first_aired = ep.get("first_aired")
                if number is None or not first_aired:
                    continue
                try:
                    key = (str(show_id), int(season), int(number))
                except (TypeError, ValueError):
                    continue
                air_dates[key] = str(first_aired)

        for item in pending_items:
            episode = item.episode or {}
            if not episode or episode.get("first_aired"):
                continue
            key = self._season_episode_key(item)
            if key is None:
                continue
            first_aired = air_dates.get(key)
            if first_aired:
                episode["first_aired"] = first_aired

    async def _convert_and_sync_items(
        self,
        user_id: str,
        pending_items: list[TraktHistoryItem],
        sync_filter_enabled: bool,
        show_genres: dict[str, list[str]],
        show_original_titles: dict[str, str],
        custom_mappings: dict,
        enable_real_action: bool = False,
        show_countries: dict[str, str] | None = None,
        show_languages: dict[str, str] | None = None,
    ) -> tuple[int, int, int, list[dict]]:
        """转换为 CustomItem 并同步。

        返回 (synced_count, skipped_count, error_count, details)。
        """
        synced_count = 0
        skipped_count = 0
        error_count = 0
        details: list[dict] = []

        for item in pending_items:
            try:
                # 类型过滤：仅同步动画类型，除非命中映射
                if self._apply_genre_filter(
                    item,
                    sync_filter_enabled,
                    show_genres,
                    show_original_titles,
                    custom_mappings,
                ):
                    skipped_count += 1
                    continue

                # 转换为 CustomItem
                custom_item = self._convert_trakt_history_to_custom_item(
                    user_id,
                    item,
                    show_original_titles,
                    show_genres,
                    enable_real_action,
                    show_countries=show_countries,
                    show_languages=show_languages,
                )

                if not custom_item:
                    await asyncio.to_thread(
                        self._report_preconvert_failure,
                        user_id,
                        item,
                        "Trakt 记录缺少可用标题，无法转为同步条目",
                    )
                    error_count += 1
                    continue

                # 调用现有同步服务
                task_id = await sync_service.sync_custom_item_async(
                    custom_item, source="trakt"
                )

                # 记录同步历史
                await asyncio.to_thread(
                    self._record_sync_history, user_id, item, task_id
                )

                synced_count += 1
                details.append(
                    {
                        "media_type": custom_item.media_type,
                        "title": custom_item.title,
                        "season": custom_item.season,
                        "episode": custom_item.episode,
                        "task_id": task_id,
                    }
                )

                # 小延迟避免请求过快
                await asyncio.sleep(0.05)

            except Exception as e:
                logger.error(f"同步单个观看历史失败: {e}")
                error_count += 1

        return synced_count, skipped_count, error_count, details

    async def _sync_watched_history(
        self, user_id: str, client: TraktClient, config, full_sync: bool
    ) -> TraktSyncResult:
        """同步观看历史"""
        try:
            # 计算开始日期（用于增量同步）
            start_date = None
            if not full_sync and config.last_sync_time:
                # 转换为 datetime，减去一天作为缓冲
                last_sync_dt = datetime.fromtimestamp(config.last_sync_time)
                start_date = last_sync_dt - timedelta(days=1)
                logger.debug(f"增量同步，从 {start_date.date()} 开始")

            # 获取所有观看历史（自动分页）
            history_items = await client.get_all_watched_history(start_date=start_date)

            if not history_items:
                await asyncio.to_thread(
                    notify_source_event,
                    "trakt",
                    "empty",
                    user_id=user_id,
                    message="没有新的观看历史需要同步",
                )
                return TraktSyncResult(
                    success=True,
                    message="没有新的观看历史需要同步",
                    synced_count=0,
                    skipped_count=0,
                    error_count=0,
                    details={},
                )

            logger.debug(f"获取到 {len(history_items)} 条观看历史记录")

            # 一次性加载已同步集合，后续 O(1) 查找（消除 N+1 查询）
            synced_set = await asyncio.to_thread(
                database_manager.get_trakt_synced_set, user_id
            )

            # 过滤：剧集需 episode+show；电影需 movie 且至少有标题或 TMDB（用于匹配 bangumi）
            syncable_items: list[TraktHistoryItem] = []
            skipped_count = 0
            error_count = 0
            for item in history_items:
                if item.type == "episode" and item.episode and item.show:
                    syncable_items.append(item)
                elif item.type == "movie" and item.movie:
                    m = item.movie
                    has_title = bool((m.get("title") or "").strip())
                    has_tmdb = m.get("ids", {}).get("tmdb") is not None
                    if has_title or has_tmdb:
                        syncable_items.append(item)
                    else:
                        logger.warning(f"跳过缺少标题与 TMDB 的电影记录: {item}")
                        await asyncio.to_thread(
                            self._report_preconvert_failure,
                            user_id,
                            item,
                            "电影记录缺少标题与 TMDB ID，无法转为同步条目",
                        )
                        error_count += 1
                else:
                    logger.warning(f"跳过不支持的类型或数据不完整的记录: {item}")
                    skipped_count += 1
            logger.debug(
                f"过滤后得到 {len(syncable_items)} 条可同步记录（剧集 + 电影）"
            )

            # 增量同步时先过滤已同步记录，减少后续 API 请求
            pending_items, dedup_skipped = self._filter_already_synced(
                syncable_items, full_sync, synced_set
            )
            skipped_count += dedup_skipped

            # 预先收集 sync/history 不包含 original_title 的节目，
            # 通过 /shows/:id?extended=full 获取日语原名；
            # 同时收集 genre / country / language 供类型过滤、三次元判定与地区预过滤
            show_original_titles: dict[str, str] = {}
            show_genres: dict[str, list[str]] = {}
            show_countries: dict[str, str] = {}
            show_languages: dict[str, str] = {}
            sync_filter_enabled = getattr(config, "sync_filter_enabled", True)
            user_prefs = await asyncio.to_thread(
                accounts.resolve_user_sync_preferences,
                user_id,
                cfg_manager=config_manager,
            )
            enable_real_action = bool(user_prefs.any_enable_real_action)
            allowed_regions = list(user_prefs.union_allowed_regions)
            collect_genres = sync_filter_enabled or enable_real_action
            collect_region = bool(allowed_regions)
            custom_mappings = (
                await asyncio.to_thread(mapping_service.load_custom_mappings)
                if (sync_filter_enabled or collect_region)
                else {}
            )

            # 第一阶段：TMDB 过滤 + 去重收集需要 API 请求的 tid
            fetch_tasks = self._collect_detail_fetch_tasks(
                pending_items,
                sync_filter_enabled,
                show_original_titles,
                show_genres,
                collect_genres,
                collect_region=collect_region,
                show_languages=show_languages,
            )

            # 第二阶段：并发获取详情（Semaphore 控制并发避免触发速率限制）
            await self._fetch_details_batch(
                fetch_tasks,
                client,
                sync_filter_enabled,
                show_original_titles,
                show_genres,
                pending_items,
                collect_genres,
                show_countries=show_countries,
                show_languages=show_languages,
            )

            # 制作地区预过滤：放在翻译与整季播出日期请求之前，直接减少无关 Trakt 请求
            if allowed_regions:
                filtered_pending: list[TraktHistoryItem] = []
                for pending_item in pending_items:
                    if self._apply_region_filter(
                        pending_item,
                        allowed_regions,
                        show_countries,
                        show_languages,
                        show_original_titles,
                        custom_mappings,
                    ):
                        skipped_count += 1
                        continue
                    filtered_pending.append(pending_item)
                pending_items = filtered_pending

            # 翻译标题：观看记录只有英文标题时按 Bangumi 原名与中文译名补齐
            translation_tasks = self._collect_translation_tasks(pending_items)
            await self._fetch_translations_batch(
                translation_tasks, client, pending_items
            )

            # 整季播出日期：本地数据取不到日期的季才请求，同一季只请求一次；
            # 结果回填到 episode.first_aired，转换层按既有回退链取用
            season_air_date_tasks = self._collect_season_air_date_tasks(
                pending_items,
                sync_filter_enabled,
                show_genres,
                show_original_titles,
                custom_mappings,
            )
            await self._fetch_season_air_dates_batch(
                season_air_date_tasks, client, pending_items
            )

            # 转换为 CustomItem 并同步
            (
                synced_count,
                sync_skipped,
                sync_error,
                details,
            ) = await self._convert_and_sync_items(
                user_id,
                pending_items,
                sync_filter_enabled,
                show_genres,
                show_original_titles,
                custom_mappings,
                enable_real_action,
                show_countries=show_countries,
                show_languages=show_languages,
            )
            skipped_count += sync_skipped
            error_count += sync_error

            return TraktSyncResult(
                success=error_count == 0,
                message=f"观看历史同步: {synced_count} 成功, {skipped_count} 跳过, {error_count} 失败",
                synced_count=synced_count,
                skipped_count=skipped_count,
                error_count=error_count,
                details={"items": details},
            )

        except TraktAuthError:
            # 401：token 失效，向上传播触发整体刷新重试（不当作普通失败结果）
            raise
        except Exception as e:
            logger.error(f"同步观看历史失败: {e}")
            await asyncio.to_thread(
                notify_source_event,
                "trakt",
                "failed",
                user_id=user_id,
                error_message=str(e),
            )
            return TraktSyncResult(
                success=False,
                message=f"同步观看历史失败: {str(e)}",
                error_count=1,
                synced_count=0,
                skipped_count=0,
                details={},
            )

    def _trakt_item_failure_context(
        self, user_id: str, item: TraktHistoryItem, reason: str
    ) -> dict[str, Any]:
        """从 Trakt 历史条目提取失败通知与 sync_records 共用字段。"""
        title = "unknown"
        ori_title = ""
        season = 0
        episode = 0
        media_type = "episode"

        if item.type == "episode" and item.show:
            show = item.show
            ep = item.episode or {}
            title = (
                show.get("title")
                or show.get("original_title")
                or show.get("originalTitle")
                or item.trakt_item_id
                or "unknown"
            )
            ori_raw = show.get("original_title") or show.get("originalTitle") or ""
            ori_title = ori_raw if str(ori_raw).strip() else ""
            season = int(ep.get("season") or 0)
            episode = int(ep.get("number") or 0)
            media_type = "episode"
        elif item.type == "movie" and item.movie:
            movie = item.movie
            raw_title = (movie.get("title") or "").strip()
            title = raw_title or item.trakt_item_id or "unknown"
            ori_raw = movie.get("original_title") or movie.get("originalTitle") or ""
            ori_title = ori_raw if str(ori_raw).strip() else ""
            season = 1
            episode = 1
            media_type = "movie"
        else:
            title = item.trakt_item_id or "unknown"

        return {
            "user_name": user_id,
            "title": str(title),
            "ori_title": ori_title,
            "season": season,
            "episode": episode,
            "media_type": media_type,
            "source": "trakt",
            "error_message": reason,
        }

    def _report_preconvert_failure(
        self, user_id: str, item: TraktHistoryItem, reason: str
    ) -> None:
        """Trakt 转 CustomItem 前失败：webhook/邮件 + 应用内 sync_records。"""
        ctx = self._trakt_item_failure_context(user_id, item, reason)
        record_id = database_manager.log_sync_record(
            user_name=ctx["user_name"],
            title=ctx["title"],
            ori_title=ctx["ori_title"],
            season=ctx["season"],
            episode=ctx["episode"],
            status="error",
            message=reason,
            source="trakt",
            media_type=ctx["media_type"],
        )
        notification_service.notify(
            "mark_failed",
            item=None,
            source="trakt",
            in_app_ref_id=record_id,
            error_type="trakt_title_unresolved",
            user_name=ctx["user_name"],
            title=ctx["title"],
            ori_title=ctx["ori_title"],
            season=ctx["season"],
            episode=ctx["episode"],
            error_message=reason,
        )

    def _record_sync_history(
        self, user_id: str, item: TraktHistoryItem, task_id: str
    ) -> None:
        """记录同步历史到数据库"""
        try:
            # 使用数据库管理器的保存方法
            history_data = {
                "user_id": user_id,
                "trakt_item_id": item.trakt_item_id,
                "media_type": item.type,
                "watched_at": item.watched_timestamp,  # Use the timestamp property for consistency
                "synced_at": int(time.time()),
                "task_id": task_id,
            }

            success = database_manager.save_trakt_sync_history(history_data)
            if not success:
                logger.error("保存同步历史失败")

        except Exception as e:
            logger.error(f"记录同步历史失败: {e}")

    def _convert_trakt_history_to_custom_item(
        self,
        user_id: str,
        item: TraktHistoryItem,
        show_original_titles: dict[str, str] | None = None,
        show_genres: dict[str, list[str]] | None = None,
        enable_real_action: bool = False,
        show_countries: dict[str, str] | None = None,
        show_languages: dict[str, str] | None = None,
    ) -> CustomItem | None:
        """将 Trakt 观看历史转换为 CustomItem"""
        try:
            if item.type == "movie":
                return self._trakt_movie_history_to_custom_item(
                    user_id,
                    item,
                    show_genres,
                    enable_real_action,
                    show_countries=show_countries,
                    show_languages=show_languages,
                )

            if item.type != "episode" or not item.episode or not item.show:
                logger.warning(f"非剧集类型或数据不完整: {item.type}")
                return None

            # 提取剧集信息
            show = item.show
            episode = item.episode

            # 获取剧集标题
            # 优先从 bangumi_data 获取中文标题；未收录时降级使用 Trakt 自带标题
            local_title: str | None = None
            title: str | None = None

            show_tmdb = show.get("ids", {}).get("tmdb")
            if show_tmdb is not None:
                local_title = bangumi_data.get_title_by_tmdb_id(
                    f"tv/{show_tmdb}", season=episode.get("season")
                )
                title = local_title

            if not title:
                # 本地无映射时按「条目原名 → 中文译名 → Trakt 英文名」降级；
                # 原名优先取 translations 回填，再取详情端点的 original_title
                prefetched = (show_original_titles or {}).get(
                    str(show.get("ids", {}).get("trakt", ""))
                )
                title = (
                    show.get("original_title")
                    or show.get("originalTitle")
                    or prefetched
                    or show.get("zh_title")
                    or show.get("title")
                )

            if not title:
                logger.warning(f"剧集标题为空: {item.trakt_item_id}")
                return None

            # 本地映射命中时 ori_title 不重要；无映射时次字段取中文译名，
            # 无译名时用 Trakt 英文标题供自定义映射备选匹配
            if local_title:
                ori_title = None
            else:
                ori_title = show.get("zh_title") or show.get("title") or title
                if ori_title == title:
                    ori_title = None

            # 获取季和集数
            season = episode.get("season", 1)
            episode_num = episode.get("number", 1)

            # 获取发行日期：episode.first_aired → show.first_aired →
            # bangumi_data 集级 begin → bangumi_data begin → show.year → watched_at
            # Trakt 的 first_aired 是带时区的完整时间戳，按 CustomItem 的
            # release_date 约定（YYYY-MM-DD）截取日期部分
            release_date = ""
            if episode.get("first_aired"):
                release_date = episode["first_aired"][:10]
            elif show.get("first_aired"):
                release_date = show["first_aired"][:10]
            elif show_tmdb is not None:
                release_date = self._bangumi_data_release_date(
                    f"tv/{show_tmdb}", season, episode_num
                )
            if not release_date and show.get("year"):
                release_date = f"{show['year']}-01-01"

            if not release_date and item.watched_at:
                try:
                    release_date = item.watched_at.split("T")[0]
                except Exception:
                    release_date = ""

            # Trakt history kind=episode —— 直接采信（不再用标题关键词细化）
            # 非动画剧集在启用三次元支持时按 real_action 同步，使匹配阶段
            # 只检索日剧/电影条目
            trakt_tid = str((show.get("ids") or {}).get("trakt") or "")
            detected = TraktSyncService._resolve_media_type(
                "episode",
                show_genres or {},
                (show.get("ids") or {}).get("trakt"),
                enable_real_action,
            )
            origin_country = (
                (show_countries or {}).get(trakt_tid) or show.get("country") or None
            )
            origin_language = (
                (show_languages or {}).get(trakt_tid) or show.get("language") or None
            )

            # 构建 CustomItem
            return CustomItem(
                media_type=detected,
                title=title,
                ori_title=ori_title,
                season=season,
                episode=episode_num,
                release_date=release_date,
                user_name=user_id,  # 使用 user_id 作为 user_name
                source="trakt",
                tmdb_id=(f"tv/{show_tmdb}" if show_tmdb is not None else None),
                origin_country=origin_country,
                origin_language=origin_language,
                raw_payload={
                    "source": "trakt",
                    "history_kind": "episode",
                    "watched_at": item.watched_at,
                    "show": {
                        "title": show.get("title"),
                        "year": show.get("year"),
                        "ids": show.get("ids", {}),
                    },
                    "episode": {
                        "season": episode.get("season"),
                        "number": episode.get("number"),
                        "title": episode.get("title"),
                        "first_aired": episode.get("first_aired"),
                    },
                },
            )

        except Exception as e:
            logger.error(f"转换 Trakt 历史记录失败: {e}, 数据: {item}")
            return None

    def _trakt_movie_history_to_custom_item(
        self,
        user_id: str,
        item: TraktHistoryItem,
        show_genres: dict[str, list[str]] | None = None,
        enable_real_action: bool = False,
        show_countries: dict[str, str] | None = None,
        show_languages: dict[str, str] | None = None,
    ) -> CustomItem | None:
        """将 Trakt 电影观看历史转为 CustomItem（剧场版 / 独立电影打格子）"""
        if not item.movie:
            logger.warning(f"电影数据缺失: {item.trakt_item_id}")
            return None
        movie = item.movie
        ids = movie.get("ids") or {}
        tmdb_num = ids.get("tmdb")

        local_title: str | None = None
        if tmdb_num is not None:
            local_title = bangumi_data.get_title_by_tmdb_id(f"movie/{tmdb_num}")
            if not local_title:
                local_title = bangumi_data.get_title_by_tmdb_id(str(tmdb_num))

        if local_title:
            # 本地库已能定位条目：直接用其标题，翻译标题仅作本地无映射时的补充
            title = local_title
            ori_title = None
        else:
            # 本地无映射时按「条目原名 → 中文译名 → Trakt 英文名」取用；
            # title 为主字段、ori_title 为次字段，搜索侧按 ori_title → title
            # 依次尝试，使三种标题都参与召回
            title = (
                movie.get("original_title")
                or movie.get("zh_title")
                or (movie.get("title") or "").strip()
            )
            ori_title = (
                movie.get("zh_title")
                or movie.get("original_title")
                or movie.get("title")
            )
            if ori_title == title:
                ori_title = None
        if not title:
            logger.warning(f"电影标题为空: {item.trakt_item_id}")
            return None

        release_date = ""
        if movie.get("released"):
            release_date = str(movie["released"])[:10]
        elif movie.get("year"):
            release_date = f"{movie['year']}-01-01"
        elif item.watched_at:
            try:
                release_date = item.watched_at.split("T")[0]
            except Exception:
                release_date = ""

        # Trakt history kind=movie —— 直接采信
        # 非动画电影在启用三次元支持时按 real_action 同步，使匹配阶段只检索
        # 三次元电影条目
        trakt_tid = str(ids.get("trakt") or "")
        detected = TraktSyncService._resolve_media_type(
            "movie",
            show_genres or {},
            ids.get("trakt"),
            enable_real_action,
        )
        origin_country = (
            (show_countries or {}).get(trakt_tid) or movie.get("country") or None
        )
        origin_language = (
            (show_languages or {}).get(trakt_tid) or movie.get("language") or None
        )

        return CustomItem(
            media_type=detected,
            title=title,
            ori_title=ori_title,
            season=1,
            episode=1,
            release_date=release_date,
            user_name=user_id,
            source="trakt",
            origin_country=origin_country,
            origin_language=origin_language,
            raw_payload={
                "source": "trakt",
                "history_kind": "movie",
                "watched_at": item.watched_at,
                "movie": {
                    "title": movie.get("title"),
                    "year": movie.get("year"),
                    "released": movie.get("released"),
                    "ids": ids,
                },
            },
        )

    async def start_user_sync_task(self, user_id: str, full_sync: bool = False) -> str:
        """启动用户同步任务（异步执行）

        同一用户已有手动同步任务在运行时复用现有任务 ID，不重复创建任务。
        Returns:
            任务ID
        """
        existing_task_id = self._active_user_tasks.get(user_id)
        if existing_task_id:
            existing_task = self._active_syncs.get(existing_task_id)
            if existing_task is not None and not existing_task.done():
                logger.info(
                    f"用户 {user_id} 已有 Trakt 同步任务 {existing_task_id} 进行中，复用现有任务"
                )
                return existing_task_id
            self._active_user_tasks.pop(user_id, None)

        base_task_id = f"trakt_sync_{user_id}_{int(time.time())}"
        task_id = base_task_id
        seq = 1
        while task_id in self._active_syncs or task_id in self._sync_results:
            task_id = f"{base_task_id}_{seq}"
            seq += 1

        async def sync_task() -> None:
            try:
                result = await self.sync_user_trakt_data(user_id, full_sync)
                self._sync_results[task_id] = result
                logger.info(f"Trakt 同步任务 {task_id} 完成: {result.message}")
            except Exception as e:
                logger.error(f"Trakt 同步任务 {task_id} 失败: {e}")
                self._sync_results[task_id] = TraktSyncResult(
                    success=False,
                    message=f"任务执行失败: {str(e)}",
                    error_count=1,
                    synced_count=0,
                    skipped_count=0,
                    details={},
                )
            finally:
                # 任务完成后立即释放活跃标记，避免 5 分钟清理等待期间阻止新同步
                if self._active_user_tasks.get(user_id) == task_id:
                    self._active_user_tasks.pop(user_id, None)
                self._active_syncs.pop(task_id, None)
                # 清理任务记录（结果暂保留一段时间供查询）
                await asyncio.sleep(300)

        # 创建并运行任务
        task = register_background_task(sync_task())
        self._active_syncs[task_id] = task
        self._active_user_tasks[user_id] = task_id

        logger.info(f"Trakt 同步任务 {task_id} 已启动")
        return task_id

    def get_sync_result(self, task_id: str) -> TraktSyncResult | None:
        """获取同步任务结果"""
        return self._sync_results.get(task_id)

    def get_active_sync_tasks(self) -> dict[str, str]:
        """获取活跃的同步任务"""
        return {
            task_id: "running"
            for task_id, task in self._active_syncs.items()
            if not task.done()
        }


# 全局 Trakt 同步服务实例
trakt_sync_service = TraktSyncService()

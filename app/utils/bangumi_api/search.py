"""BangumiApi 搜索与匹配（mixin）"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from ...core.logging import logger
from ..bangumi_archive._title_normalize import (
    _normalize_title_for_match,
    fuse_title_similarity,
)
from ..bangumi_constants import SUBJECT_TYPE_ANIME
from ..infobox import extract_infobox_aliases
from ..season_title import extract_explicit_season, extract_season_candidates
from .failure import READ_FALLBACK_ERRORS

if TYPE_CHECKING:
    from app.services.sync_service.match_trace import MatchTrace


def _search_cache_key(
    title: str,
    start_date: str,
    end_date: str,
    limit: int,
    list_only: bool,
    subject_types: list[int] | None,
) -> tuple:
    """``search`` / ``search_async`` 共用的实例缓存键（与历史键结构逐字一致）。"""
    return (
        title,
        start_date,
        end_date,
        limit,
        list_only,
        tuple(subject_types or [SUBJECT_TYPE_ANIME]),
    )


def _search_request_payload(
    title: str,
    start_date: str,
    end_date: str,
    subject_types: list[int] | None,
) -> dict[str, Any]:
    """``search`` / ``search_async`` 共用的请求体（air_date 与类型过滤）。"""
    air_date_filter: list[str] = []
    if start_date:
        air_date_filter.append(f">={start_date}")
    if end_date:
        air_date_filter.append(f"<{end_date}")
    subject_filter: dict[str, Any] = {
        "type": subject_types if subject_types else [SUBJECT_TYPE_ANIME],
        "nsfw": True,
    }
    if air_date_filter:
        subject_filter["air_date"] = air_date_filter
    return {"keyword": title, "filter": subject_filter}


def _coerce_json(
    res: httpx.Response,
    *,
    context: str,
    accept: type | tuple[type, ...],
    fallback: Any,
    type_label: str = "异常类型",
) -> Any:
    """JSON 解析 + 类型兜底（search / get_subject / get_related_subjects 同源口径）。

    解析失败或类型不符时记 error 并返回 ``fallback``（调用方语义各自的占位）。
    """
    try:
        data = res.json()
    except ValueError as e:
        logger.error(f"{context} JSON解析失败: {e}")
        return fallback
    if not isinstance(data, accept):
        logger.error(f"{context} API返回{type_label}: {type(data)}, 内容: {data}")
        return fallback
    return data


class SearchMixin:
    """搜索与匹配相关方法（供 BangumiApi 组合）"""

    def get_me(self) -> dict[str, Any]:
        res = self.get("me")
        if 400 <= res.status_code < 500:
            # 发送API认证失败通知
            from ...services.notification_service import notification_service

            notification_service.notify(
                "api_auth_error",
                user_name=self.username,
                status_code=res.status_code,
                error_message="BangumiApi: 未授权, access_token不正确或未设置",
            )
            # 同时触发 token 过期事件
            notification_service.notify(
                "bangumi_token_expired",
                user_name=self.username,
                status_code=res.status_code,
                error_message="BangumiApi: 未授权, access_token不正确或未设置",
            )
            if os.name == "nt":
                os.startfile(f"{self.next_base}/demo/access-token")
            raise ValueError("BangumiApi: 未授权, access_token不正确或未设置")
        return res.json()

    def get_user_public(
        self, username: str, *, timeout: float = 3.0
    ) -> dict[str, Any] | None:
        """读取 Bangumi 用户公开资料（``/v0/users/{username}``）。

        用于配置页异步补齐头像/昵称：不带令牌、单次请求、短超时；失败仅返回
        ``None``，不触发全局 API 不可达标记与通知，避免资料查询阻塞主流程。
        """
        name = str(username or "").strip()
        if not name:
            return None
        url = f"{self.host}/users/{quote(name, safe='')}"
        try:
            res = self._req_not_auth.get(url, timeout=timeout)
        except Exception as e:
            logger.warning(f"Bangumi 用户资料查询失败（{name}）: {e}")
            return None
        if res.status_code != 200:
            logger.debug(f"Bangumi 用户资料查询返回 HTTP {res.status_code}: {name}")
            return None
        try:
            data = res.json()
        except ValueError as e:
            logger.warning(f"Bangumi 用户资料 JSON 解析失败（{name}）: {e}")
            return None
        if not isinstance(data, dict):
            logger.warning(
                f"Bangumi 用户资料响应格式异常（{name}）: {type(data).__name__}"
            )
            return None
        return data

    def search(
        self,
        title: str,
        start_date: str = "",
        end_date: str = "",
        limit: int = 5,
        list_only: bool = True,
        subject_types: list[int] | None = None,
    ) -> list[dict[str, Any]] | dict[str, Any]:
        # 使用实例缓存避免内存泄漏（键与 async 版共用构造）
        cache_key = _search_cache_key(
            title, start_date, end_date, limit, list_only, subject_types
        )
        if cache_key in self._cache["search"]:
            return self._cache["search"][cache_key]

        # 阶段五：archive 短路已提升为管道独立 step（ArchiveShortcutStep），
        # search() 只做纯 API 调用。archive 命中/未命中由管道层处理。

        # API 不可达短路：若 API 处于不可达 TTL 内，
        # 跳过实际请求直接返回空结果（避免每次都等待 10s×3 重试拖垮同步流程）。
        # 注意：不写入缓存，TTL 到期后下一次调用仍会恢复探测。
        if self.is_api_unreachable():
            logger.warning("📚 Bangumi API 不可达（TTL 内），search 返回空结果")
            return [] if list_only else {"data": []}

        try:
            # 请求体构造与 async 版共用（air_date 过滤：任一日期为空不加该 filter，
            # 用于无日期兜底搜索；v0 search 已替代 legacy 接口）
            res = self._request_with_retry(
                "POST",
                self._req_not_auth,
                f"{self.host}/search/subjects",
                json=_search_request_payload(
                    title, start_date, end_date, subject_types
                ),
                params={"limit": limit},
            )
        except READ_FALLBACK_ERRORS as e:
            # 网络不可达/重试耗尽：_request_with_retry 已标记不可达并告警，
            # 这里直接返回空结果，保证 bgm_search 等调用方继续走 fallback。
            # 不进入下方 .json() 逻辑：res 此时为占位 dict 会触发 AttributeError，
            # 也会让"JSON解析失败"日志误导排查方向。
            logger.error(f"search API 请求失败（网络错误）: {e}")
            return [] if list_only else {"data": []}
        payload = _coerce_json(
            res,
            context="search",
            accept=dict,
            fallback={"data": []},
            type_label="非字典类型",
        )

        result = payload.get("data", []) if list_only else payload
        self._put_cache("search", cache_key, result)
        return result

    async def search_async(
        self,
        title: str,
        start_date: str = "",
        end_date: str = "",
        limit: int = 5,
        list_only: bool = True,
        subject_types: list[int] | None = None,
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """``search`` 的异步版（agent 等异步语境；与同步版共享缓存与解析口径）

        走异步请求层（``_request_async``：``acquire_async`` 与同步 ``acquire``
        共享同一进程级令牌桶）。语义与 :meth:`search` 一致：实例缓存命中直接
        返回、API 不可达 TTL 内降级空结果、网络错误降级空结果。
        """
        cache_key = _search_cache_key(
            title, start_date, end_date, limit, list_only, subject_types
        )
        if cache_key in self._cache["search"]:
            return self._cache["search"][cache_key]

        if self.is_api_unreachable():
            logger.warning("📚 Bangumi API 不可达（TTL 内），search_async 返回空结果")
            return [] if list_only else {"data": []}

        try:
            res = await self._request_async(
                "POST",
                f"{self.host}/search/subjects",
                auth=False,
                json=_search_request_payload(
                    title, start_date, end_date, subject_types
                ),
                params={"limit": limit},
            )
        except READ_FALLBACK_ERRORS as e:
            logger.error(f"search API 请求失败（网络错误）: {e}")
            return [] if list_only else {"data": []}

        payload = _coerce_json(
            res,
            context="search",
            accept=dict,
            fallback={"data": []},
            type_label="非字典类型",
        )
        result = payload.get("data", []) if list_only else payload
        self._put_cache("search", cache_key, result)
        return result

    def get_subject(
        self, subject_id: int | str, use_archive: bool = True
    ) -> dict[str, Any]:
        # 使用实例缓存避免内存泄漏。key 区分 use_archive：Archive 数据不含
        # images 字段，混用同一槽位会污染 API 结果的封面解析。
        cache_key = (subject_id, use_archive)
        if cache_key in self._cache["get_subject"]:
            return self._cache["get_subject"][cache_key]

        # Archive 短路：本地命中即返回，未命中降级到 API（保持原行为）。
        # 注意：Archive 数据不含 images 封面字段，需要封面图的调用方
        # （如 BgmPosterService）应传 use_archive=False 走 API。
        if use_archive:
            shortcut = self._archive.try_get_subject(subject_id)
            if shortcut.hit:
                self._put_cache("get_subject", cache_key, shortcut.data)
                return shortcut.data

        # API 不可达短路（同 search）
        if self.is_api_unreachable():
            logger.warning(
                f"📚 Bangumi API 不可达（TTL 内），get_subject({subject_id}) 返回空"
            )
            return {}

        try:
            res = self.get(f"subjects/{subject_id}")
        except READ_FALLBACK_ERRORS as e:
            # 网络错误直接返回空结果，不进入 .json() 逻辑（同 search）
            logger.error(f"get_subject API 请求失败（网络错误）: {e}")
            return {}
        res = _coerce_json(
            res,
            context="get_subject",
            accept=dict,
            fallback={},
            type_label="非字典类型",
        )

        self._put_cache("get_subject", cache_key, res)
        return res

    async def get_subject_async(
        self, subject_id: int | str, use_archive: bool = True
    ) -> dict[str, Any]:
        """``get_subject`` 的异步版（共享缓存键 / 归档短路 / 解析口径）

        与同步版一致：Archive 命中直接返回（不触网）；API 不可达 TTL 内返回空；
        网络错误降级返回空。
        """
        cache_key = (subject_id, use_archive)
        if cache_key in self._cache["get_subject"]:
            return self._cache["get_subject"][cache_key]

        if use_archive:
            shortcut = self._archive.try_get_subject(subject_id)
            if shortcut.hit:
                self._put_cache("get_subject", cache_key, shortcut.data)
                return shortcut.data

        if self.is_api_unreachable():
            logger.warning(
                f"📚 Bangumi API 不可达（TTL 内），"
                f"get_subject_async({subject_id}) 返回空"
            )
            return {}

        try:
            res = await self._request_async("GET", f"{self.host}/subjects/{subject_id}")
            self.mark_api_reachable()
            res = self._validate_response(res)
        except READ_FALLBACK_ERRORS as e:
            logger.error(f"get_subject API 请求失败（网络错误）: {e}")
            return {}

        res = _coerce_json(
            res,
            context="get_subject",
            accept=dict,
            fallback={},
            type_label="非字典类型",
        )
        self._put_cache("get_subject", cache_key, res)
        return res

    def get_related_subjects(
        self, subject_id: int | str
    ) -> list[dict[str, Any]] | dict[str, Any]:
        # 使用实例缓存避免内存泄漏
        if subject_id in self._cache["get_related_subjects"]:
            return self._cache["get_related_subjects"][subject_id]

        # Archive 短路：本地命中返回，未命中降级到 API
        shortcut = self._archive.try_get_related_subjects(subject_id)
        if shortcut.hit:
            self._put_cache("get_related_subjects", subject_id, shortcut.data)
            return shortcut.data

        # API 不可达短路（同 search）
        if self.is_api_unreachable():
            logger.warning(
                f"📚 Bangumi API 不可达（TTL 内），"
                f"get_related_subjects({subject_id}) 返回空"
            )
            return []

        try:
            res = self.get(f"subjects/{subject_id}/subjects")
        except READ_FALLBACK_ERRORS as e:
            # 网络错误直接返回空结果，不进入 .json() 逻辑（同 search）
            logger.error(f"get_related_subjects API 请求失败（网络错误）: {e}")
            return []
        # 可能返回列表或字典，都是正常的（解析口径与 async 版共用）
        res = _coerce_json(
            res,
            context="get_related_subjects",
            accept=(dict, list),
            fallback=[],
            type_label="异常类型",
        )

        self._put_cache("get_related_subjects", subject_id, res)
        return res

    async def get_related_subjects_async(
        self, subject_id: int | str
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """``get_related_subjects`` 的异步版（共享缓存 / 归档短路 / 解析口径）"""
        if subject_id in self._cache["get_related_subjects"]:
            return self._cache["get_related_subjects"][subject_id]

        shortcut = self._archive.try_get_related_subjects(subject_id)
        if shortcut.hit:
            self._put_cache("get_related_subjects", subject_id, shortcut.data)
            return shortcut.data

        if self.is_api_unreachable():
            logger.warning(
                f"📚 Bangumi API 不可达（TTL 内），"
                f"get_related_subjects_async({subject_id}) 返回空"
            )
            return []

        try:
            res = await self._request_async(
                "GET", f"{self.host}/subjects/{subject_id}/subjects"
            )
            self.mark_api_reachable()
            res = self._validate_response(res)
        except READ_FALLBACK_ERRORS as e:
            logger.error(f"get_related_subjects API 请求失败（网络错误）: {e}")
            return []

        res = _coerce_json(
            res,
            context="get_related_subjects",
            accept=(dict, list),
            fallback=[],
            type_label="异常类型",
        )
        self._put_cache("get_related_subjects", subject_id, res)
        return res

    def bgm_search(
        self,
        title: str,
        ori_title: str | None,
        premiere_date: str,
        is_movie: bool = False,
        subject_types: list[int] | None = None,
        trace: MatchTrace | None = None,
        out_meta: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]] | None:
        # 阶段二：bgm_search 拆为 4 个 step，本方法仅做薄包装：
        # 构建 ctx → 依次执行 step → 返回 ctx.bgm_data。
        # 命中变体方法通过 out_meta 回传（out_meta["variant_method"]），
        # 供 APISearchStep 设置 match_method_detail；不再写入本实例属性，
        # 避免并发同用户多任务时共享状态脏读。
        # utils 层局部 import services.matching 是过渡，阶段三迁移调用点后清理。
        # P1-4: trace 非 None 时，4 个子 step 的过程记录追加到主 trace，
        # 供同步记录详情展示子 step 过程（不更新 final_* 汇总字段）。
        from app.models.sync import CustomItem
        from app.services.matching.context import MatchContext
        from app.services.matching.steps.api_search import (
            DateExactSearchStep,
            SearchFinalizeStep,
            SearchResetStep,
            VariantFallbackSearchStep,
        )
        from app.services.sync_service.match_trace import MatchTrace

        ctx = MatchContext(
            item=CustomItem(
                title=title,
                ori_title=ori_title,
                season=0,
                episode=0,
                release_date=premiere_date,
                media_type="movie" if is_movie else "episode",
                user_name="bgm_search",  # 占位，step 仅读 title/ori_title/release_date/media_type
            ),
            bgm=self,
            trace=MatchTrace(),
            subject_types=subject_types,
        )

        # 子 step 依次执行，trace 非 None 时记录子 step 过程到主 trace
        sub_steps = [
            SearchResetStep(),
            DateExactSearchStep(),
            VariantFallbackSearchStep(),
            SearchFinalizeStep(),
        ]
        outcome = None
        for sub_step in sub_steps:
            outcome = sub_step.execute(ctx)
            if trace is not None:
                # parent="api_search"：把 4 个子 step 归入「API 搜索内部流程」，
                # 使同步详情可折叠分组（不再靠前端硬编码 stage 名集合）
                trace.record_step(sub_step.stage, outcome, parent="api_search")
            if outcome.is_terminal:
                break
        if outcome is None or outcome.status == "miss":
            # 回传空变体方法（调用方据此得知无变体命中）
            if out_meta is not None:
                out_meta["variant_method"] = ""
            return None

        logger.debug(
            f"搜索日期区间: {ctx.start_date_str} 至 {ctx.end_date_str} | 结果: {ctx.bgm_data[0].get('name')}"
        )
        if out_meta is not None:
            out_meta["variant_method"] = ctx.matched_variant_method
        return ctx.bgm_data

    @staticmethod
    def title_diff_ratio(
        title: str, ori_title: str | None, bgm_data: dict[str, Any]
    ) -> float:
        """计算搜索标题与 Bangumi 条目的相似度（0~1）。

        三维度评分：
        1. 原始 fuzz.ratio（保持向后兼容）
        2. 核心标题包含检查（剥离媒体后缀后，核心标题互相包含则给 0.9）
        3. fuzz.partial_ratio * 0.7（捕捉部分匹配，打折抑制误判）

        防误判机制：当搜索标题和候选标题都含有媒体后缀（如"动画版"）时，
        若核心标题不相关（fuzz.ratio < 0.4 且不互相包含），则将最终得分
        限制在 0.4 以下，防止共享后缀（如"X动画版" vs "Y动画版"）导致误匹配。

        归一化：比较前对标题做空格折叠与修饰词（年番/番外等）去除，
        使"斗破苍穹年番"与"斗破苍穹 年番"这类仅差空格/修饰词的差异
        被正确识别为等价，避免真实相似度被低估而误沉淀。
        """
        ori_title = ori_title or title
        # 归一化用于相似度比较（不改变入参语义，日志/其他用途仍用原值）
        norm_title = _normalize_title_for_match(title)
        norm_ori = _normalize_title_for_match(ori_title)
        cand_name = bgm_data.get("name") or None
        cand_name_cn = bgm_data.get("name_cn") or None

        # 提取 infobox 中的别名（实现统一在 app.utils.infobox）
        cand_aliases = extract_infobox_aliases(bgm_data.get("infobox"))

        # G2：统一委托给 bangumi_archive._title_normalize.fuse_title_similarity
        # （Archive 模糊打分已改用同一实现），保留 API 路径切点：
        # partial*0.7、无 token_set、核心包含 0.9、媒体后缀防误判开启。
        # 候选名/别名同样用 _normalize_title_for_match 归一化，与原 title_diff_ratio
        # 行为一致（原实现在循环内对候选做归一化）；fuse 假设入参已归一化。
        norm_name = _normalize_title_for_match(cand_name) if cand_name else ""
        norm_name_cn = (
            _normalize_title_for_match(cand_name_cn) if cand_name_cn else None
        )
        norm_aliases = [_normalize_title_for_match(a) for a in cand_aliases] or None
        RawScore = fuse_title_similarity(
            norm_title,
            norm_ori,
            norm_name,
            norm_name_cn,
            norm_aliases,
            partial_weight=0.7,
            token_set_weight=0.0,
            core_contains_weight=0.9,
            media_suffix_guard=True,
            substring_boost=False,
        )
        return SearchMixin._apply_season_penalty(RawScore, title, bgm_data)

    #: 季号不符时的扣分幅度。
    #
    # 取值依据（真实 archive 56,539 条目，191 对「同基础名不同季号」样本）：
    #   正确季分更低的 18 例，差值范围 [-0.111, -0.046]；
    #   要让这 18 例全部反超，扣分需 > 0.111。取 0.15 留出余量。
    #   同时该值远小于「不同作品」的典型差距，不会把无关候选抬上来。
    SEASON_MISMATCH_PENALTY = 0.15

    @classmethod
    def _apply_season_penalty(
        cls, score: float, title: str, bgm_data: dict[str, Any]
    ) -> float:
        """请求标题与候选条目的**季号不一致**时扣分。

        为什么需要：Bangumi 把每一季做成**独立条目**，且「第 N 季」这种显式
        季号经常**只有部分季填写**（实测 30,556 部动画中 2,635 部有季号，
        8.6%）。于是「水星领航员 第二季」这类查询会因字面相似度接近而命中的
        是**另一季**。真实数据（191 对同基础名样本）：**18 例被兄弟季抢走**，
        差值最大 -0.111；真实 sync_records 中 **38.4% 的标题带显式季号**。

        设计原则（避免误伤，均有实测依据）：
        - **仅当双方都有季号且不等时**才扣分。候选季号为 None 时无法判定
          （如「鬼滅の刃 遊郭編」本身不含季号，但它是 TV 第二季）→ 不扣分。
          真实记录中「请求有季号 & 条目无季号」有 10 例，全部属此类。
        - **请求标题含多个矛盾季号 → 不扣分**。真实媒体库会拼出
          ``"Marvel's Guardians of the Galaxy Season 1 第二季"`` 这种脏标题
          （英文原名 + 中文季名），首个匹配给出 2 而实际是第一季；此时季号
          不可信，扣分会误伤（golden L2-S3_季后缀-162 即此形态）。
        - 季号相等 → 不扣分（反而是强证据）。
        - 扣分对**所有分数一视同仁**（减固定值），保证「正确季」在任何分数
          段都能反超同基础名的错误季。

        Args:
            score: 融合后的相似度（0~1）
            title: 请求标题（媒体库推送，可能含「第二季」/「Season 2」）
            bgm_data: 候选条目（含 name / name_cn）

        Returns:
            扣分后的分数（0~1）
        """
        # 请求标题含多个矛盾季号 → 季号不可信，不判定
        req_seasons = extract_season_candidates(title or "")
        if len(req_seasons) != 1:
            return score
        req_season = next(iter(req_seasons))
        cand_season = extract_explicit_season(
            f"{bgm_data.get('name') or ''} {bgm_data.get('name_cn') or ''}"
        )
        if cand_season is None or cand_season == req_season:
            return score
        return max(0.0, score - cls.SEASON_MISMATCH_PENALTY)

"""
同步服务模块
"""

from __future__ import annotations

# time/asyncio 重新导出以兼容测试 patch（app.services.sync_service.time.sleep 等）
import asyncio  # noqa: F401
import copy
import json
import threading
import time  # noqa: F401
import traceback
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.plugins.builtin.bangumi_data.data import BangumiData, bangumi_data

from ...core.config import config_manager
from ...core.config_schema import DEFAULT_MATCH_CONFIDENCE_THRESHOLD
from ...core.database import database_manager
from ...core.logging import (
    batch_log_context,
    get_sync_run_id as get_sync_run_id,
    logger,
    new_batch_id,
    new_inline_sync_run_id,
    new_retry_sync_run_id,
    sync_log_context,
)
from ...models.sync import CustomItem, SyncResponse, sanitize_sync_source
from ...utils.bangumi_api import BangumiApi
from ...utils.bangumi_api.collection import _PendingSyncQueued, is_replay_enabled
from ...utils.bangumi_constants import (
    COLLECTION_TYPE_DONE,
    RELATION_ID_PARENT_STORY as RELATION_ID_PARENT_STORY,
    RELATIONS as RELATIONS,
    SUBJECT_TYPE_ANIME as SUBJECT_TYPE_ANIME,
    SUBJECT_TYPE_REAL as SUBJECT_TYPE_REAL,
)
from ...utils.infobox import extract_infobox_aliases
from ...utils.media_type_detector import detect_media_type as detect_media_type
from ..mapping_service import get_mapping_revision, mapping_service
from ..matching.identity import build_match_business_key
from ..notification_service import notification_service
from .errors import PendingCandidateContractError, PendingCandidatePersistError
from .match_trace import MatchCandidate as MatchCandidate, MatchTrace
from .retry import MARK_QUEUED, RetryMixin
from .season_info import SeasonInfoMixin
from .task_manager import TaskManagerMixin
from .title_normalize import TitleNormalizeMixin


def _build_error_detail(exc: Exception) -> dict[str, Any]:
    """构建 MatchStep.error_detail 字典（type/message/traceback）"""
    import traceback as _tb

    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": _tb.format_exc(),
    }


def _extract_infobox_aliases(cand: dict) -> list[str]:
    """从候选条目的 infobox 中提取别名列表（兼容多种历史数据格式）

    用于 infobox_aliases 字段，帮助理解 title_diff_ratio 为何给出该分数。
    实现统一在 ``app.utils.infobox``，此处仅保留调用点契约。
    """
    return extract_infobox_aliases(cand.get("infobox"))


def _detect_candidate_media_type(cand: dict) -> str:
    """检测**候选条目**的媒体类型（用于「候选与请求类型是否一致」的改选决策）。

    判定顺序：
    1. ``type=6``（Bangumi 三次元）→ ``real_action``
       结构化字段，不依赖标题 —— 覆盖「标题无日剧/真人关键词的真人剧」
    2. 标题关键词（``detect_media_type``）→ movie / ova / oad / episode

    **不读 ``platform``**（尽管它在数据上可得）。实测依据：
    把 ``platform=3`` 兜底为 ``movie`` 会让「请求 episode 但命中剧场版条目」
    被判为类型冲突 → 触发 ``_media_type_reselect`` → 走
    ``_pick_mainline_episode_candidate`` 跨季择优 → **反而选到集数更多的前作**。
    L2 黄金集实测命中率 98.8% → 91.7%（32 处错配），
    正是 ``api_search_main.py`` 中已记录的"宁可信任 top，宁可漏标"决策所规避的路径。

    换句话说：媒体库把短片/剧场版放进剧集库并推 episode 是**合法**的，
    此时"类型不一致"并不成立，不该改选。

    **不再从标题关键词推断 real_action**：实测「真人快打」（动画）等误判，
    且 real_action 会把搜索范围收窄到 type=6 导致漏标。
    三次元改由 ``sync.enable_real_action`` 配置控制搜索范围。
    """
    try:
        if cand.get("type") == SUBJECT_TYPE_REAL:
            return "real_action"
        return detect_media_type(
            title=cand.get("name_cn", ""),
            ori_title=cand.get("name", ""),
        )
    except Exception:
        return ""


# 匹配结果记忆化的容量与有效期。
# TTL 兜底数据源在进程内变更（archive 重建、映射文件热更新）却没引起
# 配置版本号变化的情况；256 条足以覆盖单批同步的全部作品。
_MATCH_CACHE_MAXSIZE = 256
_MATCH_CACHE_TTL_SECONDS = 300.0
# 命中缓存时需要回填的 trace 汇总字段。request_* 属于本次请求，不覆盖；
# _current_step/_trace_start 等内部计时也不覆盖，让本次耗时如实结算。
_CACHED_TRACE_FIELDS = (
    "normalized_title",
    "final_subject_id",
    "final_episode_id",
    "final_match_method",
    "final_match_method_detail",
    "final_episode_path_detail",
    "final_score",
    "final_status",
    "final_message",
    "final_action",
    "is_ambiguous",
    "mapping_is_explicit",
    "mapping_target_episode",
)


class SyncService(TaskManagerMixin, RetryMixin, SeasonInfoMixin, TitleNormalizeMixin):
    """同步服务"""

    def __init__(self):
        self._bangumi_data_cache: BangumiData | None = None
        self._cached_mappings: dict[str, str] = {}
        self._mapping_file_path: str | None = None
        self._last_modified_time: float = 0
        # 匹配结果记忆化：条目级匹配是 (标题, 季, 日期, 用户) 的纯函数，
        # 同标题的多集（真实库里「斗破苍穹年番」12 集）会重复跑完整的 5 步管线。
        # 键里带 episode 是为了让 trace 的 mapping_target_episode（分段映射
        # 按媒体集号换算）与真实重跑完全一致；不带 episode 会缓存错这个副作用。
        # 只缓存**成功**结果：失败可能来自网络/限流，缓存会把一次抖动固化。
        self._match_cache: dict[tuple, tuple] = {}
        # BangumiApi 实例缓存：user_name → (实例, 配置快照)
        # 配置快照变更时自动失效重建，避免每次同步都重新构造 httpx.Client
        self._bangumi_api_cache: dict[str, tuple[BangumiApi, dict]] = {}
        self._bangumi_api_cache_lock = threading.RLock()
        # 线程池大小从配置读取
        try:
            scheduler_cfg = config_manager.get_scheduler_config()
            max_workers = max(1, int(scheduler_cfg.get("max_concurrent_syncs", 3)))
        except (TypeError, ValueError, KeyError):
            max_workers = 3
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="sync_worker"
        )
        # 同步任务状态跟踪
        self._tasks_lock = threading.Lock()
        self._replay_lock = threading.RLock()
        self._sync_tasks = {}
        self._task_counter = 0
        # 同步编排器，接管 sync_custom_item 完整流程
        # （请求处理 → 匹配 → 集数解析 → 标记 → 持久化）
        from .orchestrator import SyncOrchestrator

        self._orchestrator = SyncOrchestrator(self)

    def shutdown(self, timeout: float = 10.0) -> bool:
        """关闭线程池并等待正在执行的任务完成。

        超时不阻塞无限等待：返回 False 并记录仍有任务未结束的告警。
        """
        executor = self._executor
        executor.shutdown(wait=False, cancel_futures=True)
        threads = list(getattr(executor, "_threads", ()))
        if not threads:
            return True
        deadline = time.monotonic() + timeout if timeout and timeout > 0 else None
        for thread in threads:
            if deadline is None:
                thread.join()
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                thread.join(timeout=remaining)
        alive = [t.name for t in threads if t.is_alive()]
        if alive:
            logger.warning(
                f"同步线程池关闭超时（{timeout}s），仍有任务未结束: {', '.join(alive)}"
            )
            return False
        return True

    # ------------------------------------------------------------------
    # 同步记录查询（API 层通过本服务访问数据库，避免跨层直访）
    # ------------------------------------------------------------------

    def get_sync_records(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
        user_name: str | None = None,
        source: str | None = None,
        source_prefix: str | None = None,
        match_method: str | None = None,
        match_platform: str | None = None,
        skip_count: bool = False,
    ) -> dict[str, Any]:
        """获取同步记录列表"""
        return database_manager.get_sync_records(
            limit=limit,
            offset=offset,
            status=status,
            user_name=user_name,
            source=source,
            source_prefix=source_prefix,
            match_method=match_method,
            match_platform=match_platform,
            skip_count=skip_count,
        )

    def get_sync_record_by_id(self, record_id: int) -> dict[str, Any] | None:
        """根据 ID 获取单个同步记录"""
        return database_manager.get_sync_record_by_id(record_id)

    def get_match_records(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        match_method: str | None = None,
        match_platform: str | None = None,
    ) -> dict[str, Any]:
        """获取匹配记录列表（含匹配追踪字段）"""
        return database_manager.get_match_records(
            limit=limit,
            offset=offset,
            status=status,
            match_method=match_method,
            match_platform=match_platform,
        )

    # ------------------------------------------------------------------
    # 待确认候选（候选沉淀）
    # ------------------------------------------------------------------

    def get_pending_candidates(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        """获取待确认候选列表"""
        return database_manager.get_pending_candidates(
            limit=limit, offset=offset, status=status
        )

    def get_pending_candidate_by_id(self, candidate_id: int) -> dict[str, Any] | None:
        """获取单条待确认候选详情"""
        return database_manager.get_pending_candidate_by_id(candidate_id)

    def get_pending_candidate_by_sync_record_id(
        self, sync_record_id: int
    ) -> dict[str, Any] | None:
        """按 sync_record_id 查询关联的候选记录"""
        return database_manager.get_pending_candidate_by_sync_record_id(sync_record_id)

    def confirm_pending_candidate(
        self, candidate_id: int, subject_id: str
    ) -> tuple[bool, str]:
        """确认待确认候选：写入自定义映射并标记为已确认

        返回 (success, message)。映射写入委托
        :meth:`MappingService.upsert_single_mapping`，由其内部完成
        读全量→合并→写回，避免覆盖已有映射。

        subject_id 有效性校验：优先走 archive 短路（无网络开销），
        archive 未命中时降级到 Bangumi API。校验失败（条目不存在或类型
        不是动画/三次元）时拒绝确认并返回原因，避免写入无效映射。
        """
        record = database_manager.get_pending_candidate_by_id(candidate_id)
        if not record:
            return False, "候选记录不存在"
        if record.get("status") != "pending":
            return False, f"候选已处理（状态：{record.get('status')}）"

        title = record.get("request_title", "")
        season = int(record.get("request_season") or 1)
        if not title or not subject_id:
            return False, "标题或 subject_id 为空"

        # subject_id 有效性校验：必须存在且类型为动画/三次元
        ok, reason = self._validate_subject_id(subject_id)
        if not ok:
            return False, f"subject_id 校验失败：{reason}"

        # 写入单条映射（读全量→合并→写回由 mapping_service 封装）
        if not mapping_service.upsert_single_mapping(title, subject_id, season):
            return False, "写入自定义映射失败"

        database_manager.update_pending_candidate_status(
            candidate_id, "confirmed", confirmed_subject_id=str(subject_id)
        )
        # 用户处理结果由 pending_candidates（status + resolved_at）承载，
        # agent_runs 回归通用框架，确认候选不再改写 run 状态。
        # 批量更新同业务身份的其它 pending 行，避免残留（去重后通常无额外行）。
        # 使用 business_key 对齐 agent_runs 去重语义（去 source / 归一化标题）。
        resolve_bk = build_match_business_key(
            record.get("user_name", ""),
            record.get("request_title", ""),
            int(record.get("request_season") or 1),
        )
        database_manager.resolve_similar_pending_candidates(
            request_title=title,
            request_season=season,
            user_name=record.get("user_name", ""),
            source=record.get("source", ""),
            status="confirmed",
            confirmed_subject_id=str(subject_id),
            exclude_id=candidate_id,
            business_key=resolve_bk,
        )

        # 候选确认即补发：若有关联的 sync_record_id，自动触发重试
        replay_msg = self._auto_replay_after_confirm(
            record.get("sync_record_id"), title
        )
        final_msg = f"已确认并写入映射：{title} → subject/{subject_id}"
        if replay_msg:
            final_msg = f"{final_msg}；{replay_msg}"
        return True, final_msg

    def _auto_replay_after_confirm(
        self,
        sync_record_id: int | None,
        title: str,
    ) -> str:
        """候选确认后自动补发原同步记录。

        仅当 pending_candidates.sync_record_id 存在且对应 sync_records 状态非 success
        时触发。补发复用 sync_custom_item 流程，结果回写 sync_records：
        - success/ignored → 状态改写为 retried，清理 pending_sync_queue
        - error → 保持原状态，返回错误原因供前端展示

        补发失败不影响 confirm 主流程（映射已写入，下次同步会自动命中）。
        返回补发结果描述字符串；未触发补发时返回空串。
        """
        if not sync_record_id:
            return ""

        try:
            record = database_manager.get_sync_record_by_id(int(sync_record_id))
        except Exception as e:
            logger.warning(
                f"候选确认后补发：查询 sync_record_id={sync_record_id} 失败: {e}"
            )
            return ""

        if not record:
            return ""

        if record.get("status") == "success":
            return ""

        # 构建重试 item（优先用 sync_record 的 match_trace 还原原始请求字段）
        retry_source = f"retry-{sanitize_sync_source(record.get('source'))}"
        try:
            retry_item = self._build_retry_item_from_record(record, retry_source)
        except Exception as e:
            logger.warning(
                f"候选确认后补发：构建重试 item 失败 (record={sync_record_id}): {e}"
            )
            return ""

        logger.info(
            f"候选确认触发补发: record_id={sync_record_id}, title={title}, "
            f"原状态={record.get('status')}"
        )
        try:
            with sync_log_context(new_retry_sync_run_id(int(sync_record_id))):
                result = self.sync_custom_item(
                    retry_item,
                    source=retry_source,
                )
        except Exception as e:
            logger.warning(f"候选确认后补发异常 (record={sync_record_id}): {e}")
            return f"补发异常: {e}"

        # 回写原 sync_records 状态
        original_status = record.get("status", "")
        if result.status == "success":
            database_manager.update_sync_record_status(
                record_id=int(sync_record_id),
                status="retried",
                message=f"候选确认后补发成功: {result.message}",
            )
            self._cleanup_pending_for_replay(int(sync_record_id), original_status)
            return "已自动补发成功"
        if result.status == "ignored":
            database_manager.update_sync_record_status(
                record_id=int(sync_record_id),
                status="retried",
                message=f"候选确认后补发被忽略: {result.message}",
            )
            self._cleanup_pending_for_replay(int(sync_record_id), original_status)
            return f"补发被忽略: {result.message}"
        # error
        return f"补发失败: {result.message}"

    def _cleanup_pending_for_replay(self, record_id: int, original_status: str) -> None:
        """补发成功后清理 pending_sync_queue 中对应的 pending 行。

        原 queued 记录背后通常有一条 pending_sync_queue 行等待补发，
        补发成功后必须清理，否则调度器仍会捞起该行重放，导致重复标记。
        非 queued 状态原记录无关联 pending 行，直接跳过。
        """
        if original_status != "queued":
            return
        try:
            affected = database_manager.mark_pending_sync_synced_by_sync_record_id(
                record_id
            )
            if affected > 0:
                logger.info(
                    f"补发后清理 pending_sync_queue (record={record_id}): "
                    f"删除 {affected} 条 pending 行"
                )
        except Exception as e:
            logger.warning(f"清理 pending_sync_queue (record={record_id}) 失败: {e}")

    def _build_retry_item_from_record(
        self, record: dict[str, Any], retry_source: str
    ) -> CustomItem:
        """从 sync_record 构建 retry 用的 CustomItem。

        优先从 match_trace 还原原始请求字段；trace 缺失时回退到 sync_records 列。
        与 app/api/sync.py._build_retry_item 行为一致，但下沉到 sync_service
        供候选确认即补发流程复用。
        """
        from ...models.sync import CustomItem as _CustomItem

        # 优先 match_trace，回退到 sync_records 字段
        trace_raw = record.get("match_trace")
        trace: dict[str, Any] | None = None
        if isinstance(trace_raw, dict):
            trace = trace_raw
        elif isinstance(trace_raw, str) and trace_raw:
            try:
                parsed = json.loads(trace_raw)
                if isinstance(parsed, dict):
                    trace = parsed
            except json.JSONDecodeError:
                trace = None

        # receive 步骤中的 processed_payload 含原始请求字段
        receive_step: dict[str, Any] | None = None
        if trace:
            for step in trace.get("steps") or []:
                if isinstance(step, dict) and step.get("stage") == "receive":
                    receive_step = step
                    break

        def _pick(trace_key: str, payload_key: str, fallback: Any) -> Any:
            if trace:
                v = trace.get(trace_key)
                if v not in (None, ""):
                    return v
            if receive_step:
                payload = receive_step.get("processed_payload") or {}
                if isinstance(payload, dict):
                    v = payload.get(payload_key)
                    if v not in (None, ""):
                        return v
            return fallback

        title = _pick("request_title", "title", record.get("title", ""))
        ori_title = _pick("request_ori_title", "ori_title", record.get("ori_title"))
        season = _pick("request_season", "season", record.get("season", 1))
        episode = _pick("request_episode", "episode", record.get("episode", 1))
        media_type = _pick(
            "request_media_type", "media_type", record.get("media_type") or "episode"
        )
        release_date = _pick("request_release_date", "release_date", "")
        user_name = _pick("request_user_name", "user_name", record.get("user_name", ""))
        sync_action = _pick("request_sync_action", "sync_action", None)
        raw_payload = receive_step.get("raw_payload") if receive_step else None

        retry_media = (media_type or "episode").lower()
        if retry_media not in ("episode", "movie", "ova", "oad", "real_action"):
            retry_media = "episode"

        return _CustomItem(
            media_type=retry_media,
            title=title or "",
            ori_title=ori_title or None,
            season=int(season) if season is not None else 1,
            episode=int(episode) if episode is not None else 1,
            release_date=release_date or "",
            user_name=user_name or "",
            source=retry_source,
            sync_action=sync_action or None,
            raw_payload=raw_payload,
        )

    def _validate_subject_id(self, subject_id: str) -> tuple[bool, str]:
        """校验 subject_id 是否有效：存在且类型为动画/三次元

        委托 ``app.utils.bangumi_api.subject_validation.validate_subject_id``
        执行，使「确认候选」与「映射页手动写入」两条路径共用同一实现，
        不再出现一处校验、另一处不校验的分叉。
        """
        from ...utils.bangumi_api.subject_validation import validate_subject_id

        return validate_subject_id(subject_id)

    def reject_pending_candidate(self, candidate_id: int) -> tuple[bool, str]:
        """拒绝待确认候选，并把候选的**标题**记入屏蔽关键词。

        历史行为是把被拒候选的 ``subject_id`` 记入 ``title_blacklist``，
        但该判定要求"先匹配才知道命中谁"，**永远无法在匹配前生效**。
        现改为记录**标题关键词**（方案 1 合并），与手填关键词同一张表、
        同一判定方式，因此能提前到匹配前拦截。

        取舍：不再精确到"同名作品中的某一部"，同名作品会被一起屏蔽。
        该表此前记录数为 0，无历史数据受影响。
        """
        if not database_manager.update_pending_candidate_status(
            candidate_id, "rejected"
        ):
            return False, "候选记录不存在或已处理"
        # 用户处理结果由 pending_candidates 承载，忽略候选不再改写 run 状态

        # 把被拒候选涉及的标题写入屏蔽关键词（容错：失败不影响 reject 主流程）
        try:
            record = database_manager.get_pending_candidate_by_id(candidate_id)
            if record:
                # 请求标题（媒体库推来的）与候选自身的标题都要记：
                # 前者保证"同一标题下次直接被拦"，后者覆盖候选条目的正式名。
                titles: list[str] = []
                req_title = (record.get("request_title") or "").strip()
                if req_title:
                    titles.append(req_title)
                ori_title = (record.get("request_ori_title") or "").strip()
                if ori_title:
                    titles.append(ori_title)

                candidates_json = record.get("candidates_json") or "[]"
                try:
                    candidates = json.loads(candidates_json)
                except (ValueError, TypeError):
                    candidates = []
                for c in candidates:
                    if not isinstance(c, dict):
                        continue
                    for key in ("name_cn", "name"):
                        v = (c.get(key) or "").strip()
                        if v:
                            titles.append(v)

                # 去重（大小写不敏感）后写入
                seen: set[str] = set()
                uniq: list[str] = []
                for t in titles:
                    k = t.lower()
                    if k and k not in seen:
                        seen.add(k)
                        uniq.append(t)

                if uniq:
                    added = database_manager.bulk_add_blocked_keywords(
                        keywords=uniq,
                        source="reject",
                        user_name=record.get("user_name", ""),
                    )
                    if added:
                        logger.info(
                            f"候选拒绝已记入屏蔽关键词: {uniq}（新增 {added} 条）"
                        )
        except Exception as e:
            logger.warning(f"写入屏蔽关键词失败（不影响 reject）: {e}")

        return True, "已忽略"

    def delete_pending_candidate(self, candidate_id: int) -> tuple[bool, str]:
        """删除待确认候选"""
        if not database_manager.delete_pending_candidate(candidate_id):
            return False, "候选记录不存在"
        return True, "已删除"

    @staticmethod
    def _get_blocked_keyword(*titles: str) -> str:
        """返回命中的屏蔽关键词（无命中返回空串，容错）。

        统一入口：合并了历史 ``[sync] blocked_keywords``（INI）与
        ``title_blacklist``（DB subject_id）两套机制，现全部走 DB 关键词判定，
        在**匹配前**生效（见 ``_is_title_blocked``）。

        防御性处理：契约上返回 str，但若底层返回非字符串（如测试中
        patch 成 MagicMock），一律按「未命中」处理 —— 屏蔽是"跳过同步"的
        破坏性动作，宁可漏拦也不可因类型异常误拦。
        """
        try:
            matched = database_manager.match_blocked_keyword(*titles)
        except Exception as e:  # noqa: BLE001 — 黑名单查询失败不应阻断同步
            logger.warning(f"查询屏蔽关键词失败（按未命中处理）: {e}")
            return ""
        if not isinstance(matched, str):
            return ""
        return matched.strip()

    @staticmethod
    def _collect_candidates_from_trace(trace: MatchTrace) -> list[dict[str, Any]]:
        """从 MatchTrace 各步骤中收集候选，去重并按 score 降序。

        注：此前有一个 ``exclude_subject_ids`` 参数用于按 subject_id 排除
        负样本黑名单。黑名单统一为**标题关键词**后（见
        ``app/core/database/blocked_rules.py``），排除改为比较**候选标题**，
        故该参数已无调用方并移除。
        """
        seen: set[str] = set()
        merged: list[dict[str, Any]] = []
        for step in trace.steps:
            for cand in step.candidates:
                if not cand.subject_id or cand.subject_id in seen:
                    continue
                seen.add(cand.subject_id)
                merged.append(cand.to_dict())
        merged.sort(key=lambda x: x.get("score", 0.0), reverse=True)
        return merged

    def _sediment_pending_candidate(
        self,
        item: CustomItem,
        actual_source: str,
        trace: MatchTrace,
        sync_record_id: int | None = None,
        *,
        decision: str,
    ) -> None:
        """匹配失败时沉淀候选，供用户手动确认。

        仅当 trace 中存在候选时才写入 pending_candidates 表，
        并触发 pending_candidate 通知提醒用户前往 WebUI 确认。

        sync_record_id：关联的 sync_records 行 id，用于候选确认后回写原记录状态。
        business_key：按 (user_name, normalize(title), season) 构造，对齐 agent_runs
        业务身份去重，跨 source 共享同一 pending 行。

        decision：``enqueue_match_run`` 的决策。只有 ``created`` / ``enqueue_failed``
        允许写候选；``in_flight`` / ``reuse_*`` / ``exhausted`` 表示同一业务键已有
        run 或候选，继续写会覆盖已有 AI 建议，属于编排契约违反，抛
        :class:`PendingCandidateContractError`。
        """
        bk = build_match_business_key(item.user_name, item.title, item.season)
        if decision not in ("created", "enqueue_failed"):
            logger.error(
                "违反写入契约: "
                f"decision={decision}, sync_record_id={sync_record_id}, "
                f"business_key={bk}"
            )
            raise PendingCandidateContractError(decision, sync_record_id)

        candidates = self._collect_candidates_from_trace(trace)
        # 过滤掉「候选自身标题命中屏蔽关键词」的条目，避免用户已屏蔽的作品
        # 反复出现在待确认列表里（原实现按 subject_id 黑名单过滤，
        # 黑名单统一为标题关键词后改为按候选标题判定）。
        if candidates:
            candidates = [
                c
                for c in candidates
                if not self._get_blocked_keyword(
                    c.get("name_cn") or "", c.get("name") or ""
                )
            ]
        if not candidates:
            return

        try:
            row_id = database_manager.log_pending_candidate(
                request_title=item.title,
                request_ori_title=item.ori_title or "",
                request_season=item.season,
                request_episode=item.episode,
                user_name=item.user_name,
                source=actual_source,
                candidates=candidates,
                trace=trace.to_dict(),
                sync_record_id=sync_record_id,
                business_key=bk,
            )
        except Exception as e:
            logger.error(
                f"候选沉淀异常: sync_record_id={sync_record_id}, business_key={bk}: {e}"
            )
            raise PendingCandidatePersistError(sync_record_id, str(e)) from e

        if row_id is None:
            logger.error(
                "候选沉淀失败（log_pending_candidate 返回 None）: "
                f"sync_record_id={sync_record_id}, business_key={bk}"
            )
            raise PendingCandidatePersistError(
                sync_record_id, "log_pending_candidate 返回 None"
            )

        # 沉淀成功后触发通知（不影响主流程）
        try:
            top = candidates[0] if candidates else {}
            notification_service.notify(
                "pending_candidate",
                item,
                actual_source,
                candidates_count=len(candidates),
                top_candidate_id=str(top.get("subject_id", "")),
                top_candidate_name=top.get("name_cn") or top.get("name") or "",
            )
        except Exception as e:
            logger.warning(f"发送候选待确认通知失败（不影响主流程）: {e}")

    def _maybe_notify_match_ambiguous(
        self,
        trace: MatchTrace,
        item: CustomItem,
        actual_source: str,
    ) -> None:
        """匹配歧义时触发 match_ambiguous 通知

        歧义检测已前移到 APISearchStep（设置 ctx.is_ambiguous → trace.is_ambiguous），
        本方法仅负责通知发送：当 trace.is_ambiguous 为 True 时，从 trace 收集
        top1/top2 候选信息并发送通知。

        Args:
            trace: 已 finish 的 MatchTrace（需含 is_ambiguous 标记）
            item: 当前同步条目
            actual_source: 实际来源
        """
        try:
            if not trace or not trace.is_ambiguous:
                return
            candidates = self._collect_candidates_from_trace(trace)
            # 过滤候选标题命中屏蔽关键词的条目（与 _sediment_pending_candidate 一致）
            candidates = [
                c
                for c in candidates
                if not self._get_blocked_keyword(
                    c.get("name_cn") or "", c.get("name") or ""
                )
            ]
            if len(candidates) < 2:
                return
            top1_score = float(candidates[0].get("score", 0.0))
            top2_score = float(candidates[1].get("score", 0.0))

            from ..notification_service import notification_service

            notification_service.notify(
                "match_ambiguous",
                item=item,
                source=actual_source,
                final_subject_id=trace.final_subject_id,
                top1_score=top1_score,
                top2_score=top2_score,
                top1_name=candidates[0].get("name_cn") or candidates[0].get("name", ""),
                top2_name=candidates[1].get("name_cn") or candidates[1].get("name", ""),
                top1_subject_id=candidates[0].get("subject_id"),
                top2_subject_id=candidates[1].get("subject_id"),
                score_diff=round(top1_score - top2_score, 4),
            )
        except Exception as e:
            logger.debug(f"发送 match_ambiguous 通知失败（可忽略）: {e}")

    def test_match(self, item: CustomItem) -> dict[str, Any]:
        """测试匹配过程，返回匹配追踪详情（不执行实际同步、不发通知、不写库）

        用于「匹配记录」页面的匹配测试面板，直观展示三段式匹配的完整过程。
        不写入 sync_records 表，避免污染 dashboard 统计与同步记录列表。
        """
        trace = MatchTrace(
            request_title=item.title,
            request_ori_title=item.ori_title or "",
            request_season=item.season,
            request_episode=item.episode,
            request_media_type=item.media_type,
            request_release_date=item.release_date or "",
            request_user_name=item.user_name,
            request_platform_hint=item.source or "test-match",
        )
        subject_id, is_season_matched_id, failure_detail = self._find_subject_id(
            item, trace=trace
        )
        trace.finish()

        return {
            "subject_id": subject_id,
            "is_season_matched_id": is_season_matched_id,
            "failure_detail": failure_detail,
            "trace": trace.to_dict(),
        }

    def update_sync_record_status(
        self, record_id: int, status: str, message: str = ""
    ) -> bool:
        """更新同步记录的状态"""
        return database_manager.update_sync_record_status(record_id, status, message)

    def update_sync_record_run_id(self, record_id: int, run_id: str) -> bool:
        """回写同步记录的 run_id，便于重试后详情页跳转对应日志。"""
        return database_manager.update_sync_record_run_id(record_id, run_id)

    def update_sync_record_match_fields(
        self,
        record_id: int,
        match_method: str | None = None,
        match_trace: dict | None = None,
        match_score: float | None = None,
        match_platform: str | None = None,
    ) -> bool:
        """回写同步记录的匹配字段，用于重试成功后覆盖原始失败记录的 match_method 等。"""
        return database_manager.update_sync_record_match_fields(
            record_id,
            match_method=match_method,
            match_trace=match_trace,
            match_score=match_score,
            match_platform=match_platform,
        )

    def mark_pending_sync_synced_by_sync_record_id(self, sync_record_id: int) -> int:
        """按 sync_record_id 清理 pending_sync_queue 中的 pending 行。

        用于手动重试 queued 同步记录成功后，避免补发调度器重复捞起导致重复标记。
        """
        return database_manager.mark_pending_sync_synced_by_sync_record_id(
            sync_record_id
        )

    def get_sync_stats(self) -> dict[str, Any]:
        """获取同步统计信息"""
        return database_manager.get_sync_stats()

    def get_heatmap_stats(self) -> list[dict[str, Any]]:
        """获取热力图数据（过去365天每天同步数）"""
        return database_manager.get_heatmap_stats()

    def sync_movie_watching(
        self, item: CustomItem, source: str = "custom"
    ) -> SyncResponse:
        """剧场版：仅将 Bangumi 条目收藏标为「在看」，不解析章节、不点单集。"""
        trace: MatchTrace | None = None
        try:
            actual_source = item.source if item.source else source
            logger.info(f"接收到剧场版在看请求：{item}")
            notification_service.notify("request_received", item, actual_source)

            user_prefs = self._resolve_user_sync_preferences(item.user_name)
            if not user_prefs.any_movie_playback_start:
                return SyncResponse(
                    status="ignored",
                    message="已在配置中关闭剧场版播放开始标记在看",
                )

            if item.media_type not in ("movie", "real_action"):
                return SyncResponse(
                    status="ignored", message="仅剧场版/真人电影支持播放开始标记在看"
                )

            if not item.title:
                logger.error("同步名称为空，跳过")
                return SyncResponse(status="error", message="同步名称为空")

            if not (
                perm_ok := self._check_user_permission(item.user_name, actual_source)
            )[0]:
                return SyncResponse(status="error", message=perm_ok[1])

            if self._is_title_blocked(
                item.title, item.ori_title, item.season, item.episode
            ):
                return SyncResponse(
                    status="ignored", message="番剧标题包含屏蔽关键词，跳过同步"
                )

            matched_subject_info: dict[str, Any] = {}
            subject_id, _, error_response, trace = self._find_matching_subject(
                item,
                actual_source,
                is_movie_watching=True,
                enable_real_action=user_prefs.any_enable_real_action,
                subject_info_out=matched_subject_info,
            )
            if not subject_id:
                return error_response or SyncResponse(
                    status="error", message="未找到匹配的番剧"
                )

            bgm = self._get_bangumi_api_for_user(item.user_name)
            if not bgm:
                logger.error(f"无法为用户 {item.user_name} 创建bangumi API实例")
                return SyncResponse(status="error", message="bangumi配置错误")

            eligible_targets, skipped_outcomes, filter_summary = (
                self._orchestrator._evaluate_subject_targets(
                    item,
                    str(subject_id),
                    trace,
                    user_prefs,
                    matched_subject_info or None,
                    bgm,
                    is_movie_watching=True,
                )
            )
            if filter_summary.get("filter_applied") and not eligible_targets:
                status_holder = ["ignored"]
                return self._orchestrator._handle_filtered_ignored(
                    item,
                    actual_source,
                    trace,
                    str(subject_id),
                    skipped_outcomes,
                    filter_summary,
                    status_holder,
                )

            lead_section: str | None = None
            lead_bgm = bgm
            if eligible_targets:
                lead_section, lead_bgm, _lead_prefs = eligible_targets[0]

            notification_service.notify(
                "bangumi_id_found", item, actual_source, subject_id=str(subject_id)
            )

            try:
                mark_st = lead_bgm.ensure_subject_watching(str(subject_id))
            except _PendingSyncQueued as e:
                # API 不可达：与剧集降级路径对称，入待同步队列而非报错
                if not is_replay_enabled():
                    # 未启用补发：让异常向上抛，由外层捕获为 error
                    raise
                self._enqueue_pending_sync(
                    subject_id=e.subject_id,
                    ep_id=e.ep_id,
                    reason=e.reason,
                    last_error=str(e.cause) if e.cause else e.reason,
                    payload=item.model_dump(),
                )
                queued_message = (
                    f"Bangumi API 不可达，已入待同步队列："
                    f"{item.title} → subject/{subject_id}"
                )
                logger.warning(queued_message)
                queued_record_id = database_manager.log_sync_record(
                    user_name=item.user_name,
                    title=item.title,
                    ori_title=item.ori_title or "",
                    season=item.season,
                    episode=item.episode,
                    subject_id=str(subject_id),
                    episode_id=None,
                    status="queued",
                    message=queued_message,
                    source=actual_source,
                    media_type=item.media_type,
                    match_method=trace.final_match_method if trace else "",
                    match_score=trace.final_score if trace else None,
                    match_platform=self._extract_matched_platform(trace, subject_id)
                    if trace
                    else "",
                    match_trace=trace.to_dict() if trace else None,
                )
                # 回填 sync_record_id 到刚入队的 pending_sync_queue 行
                if queued_record_id:
                    try:
                        database_manager.link_pending_sync_to_record(
                            user_name=item.user_name,
                            subject_id=str(subject_id),
                            episode_id=None,
                            source=actual_source,
                            sync_record_id=queued_record_id,
                        )
                    except Exception as link_err:
                        logger.warning(
                            f"回填 sync_record_id 失败（不影响入队）: {link_err}"
                        )
                try:
                    notification_service.notify(
                        "sync_queued",
                        item,
                        actual_source,
                        subject_id=str(subject_id),
                        episode_id="",
                    )
                except Exception as notify_err:
                    logger.warning(f"入队通知发送失败（不影响入队）: {notify_err}")
                return SyncResponse(
                    status="queued",
                    message=queued_message,
                    data={
                        "title": item.title,
                        "season": item.season,
                        "episode": item.episode,
                        "subject_id": str(subject_id),
                    },
                )
            except ValueError as ve:
                if "认证失败" in str(ve) or "access_token" in str(ve):
                    return SyncResponse(status="error", message=str(ve))
                raise ve

            # 其余 Bangumi 账号共享本次匹配结果，不再重复解析条目
            if filter_summary.get("filter_applied"):
                other_results = self._mark_movie_watching_for_other_accounts(
                    item,
                    lead_bgm,
                    str(subject_id),
                    target_accounts=eligible_targets[1:],
                )
            else:
                other_results = self._mark_movie_watching_for_other_accounts(
                    item, lead_bgm, str(subject_id)
                )

            if mark_st == 0:
                result_message = "条目已在看或已看过，无需变更"
            else:
                result_message = "播放开始：条目标记为在看"
            if filter_summary.get("filter_applied") or skipped_outcomes:
                account_outcomes = self._build_account_outcomes(
                    item,
                    lead_bgm,
                    other_results,
                    "success",
                    result_message,
                    lead_section=lead_section,
                    extra_outcomes=skipped_outcomes,
                    section_order=filter_summary.get("section_order"),
                )
            else:
                account_outcomes = self._build_account_outcomes(
                    item, lead_bgm, other_results, "success", result_message
                )

            logger.debug(
                f"bgm: {item.title} {result_message} https://bgm.tv/subject/{subject_id}"
            )

            database_manager.log_sync_record(
                user_name=item.user_name,
                title=item.title,
                ori_title=item.ori_title or "",
                season=item.season,
                episode=item.episode,
                subject_id=str(subject_id),
                episode_id=None,
                status="success",
                message=result_message,
                source=actual_source,
                media_type=item.media_type,
                match_method=trace.final_match_method if trace else "",
                match_score=trace.final_score if trace else None,
                match_platform=self._extract_matched_platform(trace, subject_id)
                if trace
                else "",
                match_trace=trace.to_dict() if trace else None,
                account_results=account_outcomes,
            )

            return SyncResponse(
                status="success",
                message=result_message,
                data={
                    "title": item.title,
                    "season": item.season,
                    "episode": item.episode,
                    "subject_id": str(subject_id),
                    "account_results": account_outcomes,
                },
            )
        except Exception as e:
            logger.error(f"剧场版在看处理出错: {e}")
            record_id = database_manager.log_sync_record(
                user_name=item.user_name if "item" in locals() else "unknown",
                title=item.title if "item" in locals() else "unknown",
                ori_title=item.ori_title if "item" in locals() else "",
                season=item.season if "item" in locals() else 0,
                episode=item.episode if "item" in locals() else 0,
                status="error",
                message=str(e),
                source=actual_source if "actual_source" in locals() else source,
                media_type=item.media_type if "item" in locals() else "movie",
                match_method=trace.final_match_method if trace else "",
                match_score=trace.final_score if trace else None,
                match_platform=self._extract_matched_platform(trace, None)
                if trace
                else "",
                match_trace=trace.to_dict() if trace else None,
            )
            notification_service.notify(
                "mark_failed",
                item if "item" in locals() else None,
                actual_source if "actual_source" in locals() else source,
                in_app_ref_id=record_id,
                error_message=str(e),
                error_type="sync_error",
                additional_info=f"完整错误信息: {traceback.format_exc()}",
            )
            return SyncResponse(status="error", message=f"处理失败: {str(e)}")

    def _normalize_custom_item_params(
        self, item: CustomItem, actual_source: str = ""
    ) -> SyncResponse | None:
        """校验自定义条目参数。返回 SyncResponse 表示应立即返回该响应；None 表示校验通过。"""
        # 基本验证
        # 支持的媒体类型：episode/movie（原有）+ ova/oad/real_action（扩展）
        if item.media_type not in ("episode", "movie", "ova", "oad", "real_action"):
            logger.error(f"同步类型{item.media_type}不支持，跳过")
            return SyncResponse(
                status="error", message=f"同步类型{item.media_type}不支持"
            )

        if not item.title:
            logger.error("同步名称为空，跳过")
            return SyncResponse(status="error", message="同步名称为空")

        # episode/ova/oad/real_action 走剧集同步路径，不允许 season=0
        if (
            item.media_type in ("episode", "ova", "oad", "real_action")
            and item.season == 0
        ):
            logger.error("不支持SP标记同步，跳过")
            return SyncResponse(status="error", message="不支持SP标记同步")

        if item.episode == 0:
            logger.error(f"集数{item.episode}不能为0，跳过")
            return SyncResponse(status="error", message=f"集数{item.episode}不能为0")

        # 检查用户权限
        if not (perm_ok := self._check_user_permission(item.user_name, actual_source))[
            0
        ]:
            return SyncResponse(status="error", message=perm_ok[1])

        # 检查是否包含屏蔽关键词
        if self._is_title_blocked(
            item.title, item.ori_title, item.season, item.episode
        ):
            return SyncResponse(
                status="ignored", message="番剧标题包含屏蔽关键词，跳过同步"
            )

        return None

    # _find_matching_subject 已迁入 SyncOrchestrator._match_subject
    # （请求处理 → 匹配 → 集数解析 → 标记 → 持久化 统一编排）
    # 保留委托方法供 sync_movie_watching 和测试调用
    def _find_matching_subject(
        self,
        item: CustomItem,
        actual_source: str,
        *,
        is_movie_watching: bool = False,
        enable_real_action: bool | None = None,
        subject_info_out: dict[str, Any] | None = None,
    ) -> tuple[str | None, bool, SyncResponse | None, MatchTrace]:
        """委托给编排器的匹配阶段"""
        return self._orchestrator._match_subject(
            item,
            actual_source,
            is_movie_watching=is_movie_watching,
            enable_real_action=enable_real_action,
            subject_info_out=subject_info_out,
        )

    @staticmethod
    def _extract_matched_platform(trace: MatchTrace, subject_id: str | None) -> str:
        """从匹配追踪的命中候选中提取 Bangumi 条目 platform（TV/OVA/剧场版/日剧等）。

        优先查找与 subject_id 匹配的候选；找不到则取最后命中阶段的第一个候选。
        """
        if not subject_id or not trace:
            return ""
        target_id = str(subject_id)
        # 优先在命中阶段的候选中查找与 subject_id 匹配的条目
        for step in trace.steps:
            if step.status != "hit" or not step.subject_id:
                continue
            for cand in step.candidates:
                if cand.subject_id == target_id:
                    return cand.platform
            # 命中阶段但候选中没有完全匹配的 ID，取该阶段首个候选的 platform
            if step.candidates:
                return step.candidates[0].platform
        return ""

    @staticmethod
    def _pick_mainline_episode_candidate(
        candidates: list[dict], request_title: str
    ) -> dict | None:
        """在多个 episode 类型的候选中，按"主线剧集优先级"择优。

        场景："完美世界"搜索结果有 542046 剧场版（detect=movie 排除）、
        175141 双食记（6 集衍生短番，detect=episode 误命中）、
        403251 第三季 / 345811 第二季 / 449355 第四季（主线剧集）。
        不能取第一个 episode 候选（会误选双食记），需要择优。

        优先级（从高到低）：
        1. 标题与请求标题精确相等（最直接的主线条目）
        2. 标题含"第N季"声明（明确是季番条目）
        3. 兜底取第一个候选

        历史变更：已移除「按 eps/total_episodes 最大选择候选」的旧策略（2026-09-08）。
        根因：跨季场景下该规则不安全。`凡人修仙传`（81 集）会盖过
        `凡人修仙传 新年番`（48 集）——实际查询带「新年番」字样时本意是后者。
        实测 240 条 L2 黄金集 NFKC 修复后此类误判占新增错配 7 条。
        决策：宁可取第一个（季番候选中按 API 返回顺序），不再按集数取最大。

        Args:
            candidates: detect_media_type 为 episode 的候选列表（已排除剧场版/电影）
            request_title: 请求侧标题（用于精确匹配判断）

        Returns:
            最佳候选；空输入返回 None（调用方应用 if candidates 守卫避免传入空列表）
        """
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        request_title = (request_title or "").strip()

        # 1) 标题精确等于请求标题
        if request_title:
            for cand in candidates:
                name = (cand.get("name") or "").strip()
                name_cn = (cand.get("name_cn") or "").strip()
                if name == request_title or name_cn == request_title:
                    return cand

        # 2) 标题含"第N季"声明（明确是季番条目，优先于衍生短番）。
        #    季番候选内部按 API 返回顺序取首条（不再按 eps 排序，见上方说明）。
        season_candidates = []
        for cand in candidates:
            name = cand.get("name") or ""
            name_cn = cand.get("name_cn") or ""
            combined = f"{name} {name_cn}"
            if "季" in combined or "期" in combined or "Season" in combined:
                season_candidates.append(cand)
        if season_candidates:
            return season_candidates[0]

        # 3) 兜底：取第一个候选
        return candidates[0]

    def _resolve_season_episode(
        self,
        bgm: BangumiApi,
        item: CustomItem,
        subject_id: str,
        is_season_matched_id: bool,
        target_episode: int | None = None,
        mapping_is_explicit: bool = False,
        has_movie_episode: bool = False,
    ) -> tuple[int | str | None, int | str | None]:
        """根据 media_type 解析 Bangumi 季度与集数 ID。

        返回 (bgm_se_id, bgm_ep_id)；可能抛出 ValueError（认证错误由调用方处理）。

        :param target_episode: 集数分段映射算出的**目标条目内集号**。非 None 时
            直接采用它（已由 offset/episodes_of 换算完毕），不再用
            ``item.episode``（那是媒体库集号，两者在有分段时并不相等）。
        :param mapping_is_explicit: 该请求是否来自**用户显式绑定条目**的自定义
            映射（季度感知格式 / 带 segments）。为 True 时禁止在条目内找不到
            该集后沿续集链改选到别的条目 —— 否则用户的明确指定会被程序猜测
            覆盖，且「改选」发生在这一步（早于 CrossSeasonStep 的守卫），
            会把 episode 静默标记到另一部番上（issue #267）。
        :param has_movie_episode: 媒体库推来的是剧场版**正片文件**（如 fongmi
            推电影时 season=1, episode=1）。此时 movie 分支返回
            ``(subject_id, None)`` —— 条目标记为「在看」、不点单集，
            与 ``sync_movie_watching`` 同一语义。见下方 movie 分派说明。

        真实返回类型随链路而异（movie 返回 str、剧集返回 int），且未命中时为 None，
        调用方（EpisodeResolveStep）已按可为 None 处理。
        """
        release_for_ep = None
        if item.release_date and len(item.release_date) >= 8:
            release_for_ep = item.release_date[:10]
        # 分段映射给出的目标集号优先；否则回落到请求携带的集号
        ep = target_episode if target_episode is not None else item.episode
        # 只有 movie 走「条目内首集」短路径。
        #
        # real_action（Bangumi type=6 三次元）**不走**这条路径：它在
        # _normalize_custom_item_params 中被明确归入剧集路径（不允许 season=0、
        # episode 不能为 0），因此其 episode 是真实集号，必须按季番解析。
        # 此前这里写的是 `if item.media_type == "movie"`，但在 mark_watching 的
        # 短路径上 real_action 与 movie 同被当作剧场版处理，两处口径不一致；
        # 若把 real_action 也塞进电影分支，它会用 episode 去当「章节定位」，
        # 导致剧集被解析到错误集。以剧集路径为准，与本函数下方的 season 解析
        # 及 _normalize_custom_item_params 保持一致。
        #
        # has_movie_episode：剧场版**正片文件**不点单集。曾经的实现无论有没有
        # 正片文件都拿 episode 当 target_sort 定位章节，推来 E01 时：
        # - 章节 sort 从 0 开始的条目（常见）定位失败 → 执行管线的
        #   CrossSeasonStep 视 ep_id 为空，再按 sort=1 跨季查找，失败即判
        #   「不存在或集数过多」，剧场版**永远同步不了**；
        # - 就算定位到，也会把一个正的 EP 章节点成「看过」。
        # 剧场版是整片观看，正确动作与 sync_movie_watching 一致：只把条目
        # 标为在看，不碰章节。sync_action=mark_watching 时上游已走
        # sync_movie_watching，不会到这里。
        if item.media_type == "movie":
            if has_movie_episode:
                return subject_id, None
            return bgm.get_movie_main_episode_id(subject_id, target_sort=ep)
        return bgm.get_target_season_episode_id(
            subject_id=subject_id,
            target_season=item.season,
            target_ep=ep,
            is_season_subject_id=is_season_matched_id,
            release_date=release_for_ep,
            # 显式映射：条目内找不到就报错，绝不改选
            allow_chain_fallback=not mapping_is_explicit,
        )

    def _format_mark_status_message(self, mark_status: int) -> str:
        """根据标记结果构建结果消息（纯函数，供 ResultStep 与 _apply_sync_status 复用）"""
        if mark_status == 0:
            return "已看过，不再重复标记"
        if mark_status == 1:
            return "已标记为看过"
        return "已添加到收藏并标记为看过"

    def _format_watching_status_message(self, watching_status: int) -> str:
        """根据剧场版收藏结果构建结果消息（供其余账号结果展示复用）

        剧场版链路只置条目收藏状态、不点单集，故取值与剧集不同：
        0 为无需变更（已在看或已看过），1 为新增收藏或设为在看。
        """
        if watching_status == 0:
            return "已在看或已看过，不再重复标记"
        return "已标记为在看"

    def _apply_sync_status(
        self,
        item: CustomItem,
        actual_source: str,
        bgm_se_id: str,
        bgm_ep_id: str,
        bgm_title: str,
        mark_status: int,
        bgm_username: str = "",
    ) -> str:
        """根据标记结果构建结果消息并发送通知。返回 result_message。

        ``bgm_username`` 为执行标记的 Bangumi 账号用户名，作为通知变量供
        模板区分多账号场景下各账号的结果。
        """
        result_message = self._format_mark_status_message(mark_status)
        if mark_status == 0:
            logger.debug(
                f"bgm: {bgm_title or item.title} S{item.season:02d}E{item.episode:02d} {result_message}"
            )

            notification_service.notify(
                "mark_skipped",
                item,
                actual_source,
                subject_id=bgm_se_id,
                episode_id=bgm_ep_id,
                bgm_title=bgm_title,
                bgm_username=bgm_username,
            )

        elif mark_status == 1:
            logger.debug(
                f"bgm: {bgm_title or item.title} S{item.season:02d}E{item.episode:02d} {result_message} https://bgm.tv/ep/{bgm_ep_id}"
            )

            notification_service.notify(
                "mark_success",
                item,
                actual_source,
                subject_id=bgm_se_id,
                episode_id=bgm_ep_id,
                bgm_title=bgm_title,
                bgm_username=bgm_username,
            )

        else:
            logger.debug(
                f"bgm: {bgm_title or item.title} 已添加到收藏 https://bgm.tv/subject/{bgm_se_id}"
            )
            logger.debug(
                f"bgm: {bgm_title or item.title} S{item.season:02d}E{item.episode:02d} 已标记为看过 https://bgm.tv/ep/{bgm_ep_id}"
            )

            notification_service.notify(
                "mark_success",
                item,
                actual_source,
                subject_id=bgm_se_id,
                episode_id=bgm_ep_id,
                bgm_title=bgm_title,
                bgm_username=bgm_username,
            )

        return result_message

    def _notify_account_outcomes(
        self,
        item: CustomItem,
        actual_source: str,
        bgm_se_id: str,
        bgm_ep_id: str,
        bgm_title: str,
        account_results: list[dict] | None,
    ) -> None:
        """按 Bangumi 账号发送各自的标记结果通知

        多账号场景下各账号结果可能不同（如 A 账号已看过跳过、B 账号标记失败），
        单条汇总通知无法按账号精确订阅，故为每个账号单独发送一条，并给出
        ``bgm_username`` 变量供模板引用账号用户名。

        首选账号的通知由 ``_apply_sync_status`` 随本次同步结果一并发出，
        此处只处理其余账号，避免重复通知。
        """
        for outcome in account_results or []:
            if outcome.get("primary"):
                continue
            if outcome.get("status") == "ignored":
                continue
            if outcome.get("status") == "success":
                notification_type = (
                    "mark_skipped"
                    if outcome.get("mark_status") == 0
                    else "mark_success"
                )
                extra = {"message": outcome.get("message", "")}
            else:
                notification_type = "mark_failed"
                extra = {"error_message": outcome.get("message", "")}
            notification_service.notify(
                notification_type,
                item,
                actual_source,
                subject_id=bgm_se_id,
                episode_id=bgm_ep_id,
                bgm_title=bgm_title,
                bgm_username=outcome.get("username", ""),
                **extra,
            )

    def _mark_subject_completed_if_needed(
        self,
        item: CustomItem,
        bgm: BangumiApi,
        bgm_se_id: str,
        bgm_title: str,
        prefs: Any = None,
    ) -> None:
        """根据配置在单集标记后尝试将条目归档为「看过」（仅副作用，无返回值）。"""
        movie_mark_completed = (
            bool(prefs.movie_mark_subject_completed)
            if prefs is not None
            else config_manager.get(
                "sync", "movie_mark_subject_completed", fallback=True
            )
        )
        anime_mark_completed = (
            bool(prefs.anime_mark_subject_completed)
            if prefs is not None
            else config_manager.get(
                "sync", "anime_mark_subject_completed", fallback=False
            )
        )
        if item.media_type == "movie" and movie_mark_completed:
            try:
                coll = bgm.get_subject_collection(str(bgm_se_id))
                if coll.get("type") == COLLECTION_TYPE_DONE:
                    logger.debug(
                        "剧场版条目收藏状态已为「看过」，跳过条目标记: "
                        f"subject_id={bgm_se_id}"
                    )
                else:
                    bgm.change_collection_state(
                        subject_id=str(bgm_se_id), state=COLLECTION_TYPE_DONE
                    )
            except Exception as e:
                logger.warning(
                    f"剧场版条目标记为看过失败（单集已处理）: subject_id={bgm_se_id} {e}"
                )

        if item.media_type != "movie" and anime_mark_completed:
            try:
                coll = bgm.get_subject_collection(str(bgm_se_id))
                if coll.get("type") == COLLECTION_TYPE_DONE:
                    logger.debug(
                        "TV条目收藏状态已为「看过」，跳过条目标记: "
                        f"subject_id={bgm_se_id}"
                    )
                else:
                    # 获取番剧的总集数，如果已看集数等于或多于总集数，则自动归档为「看过」。
                    # 优先取收藏接口响应内嵌的 subject.eps：该请求本就实时发出，无额外
                    # 开销，且不受 get_subject 实例缓存影响（连载中条目的 eps 常在开播后
                    # 才由 wiki 补全，长期运行进程缓存的旧值 eps=0 会永久跳过归档）。
                    # 内嵌字段缺失时回退 get_subject（含 Archive 补全）。
                    coll_subject = coll.get("subject")
                    total_eps = 0
                    if isinstance(coll_subject, dict):
                        total_eps = coll_subject.get("eps", 0) or 0
                    if total_eps <= 0:
                        subject_info = bgm.get_subject(bgm_se_id)
                        total_eps = subject_info.get("eps", 0) or 0
                    watched_eps = coll.get("ep_status", 0) or 0
                    logger.debug(
                        f"获取到Subject: {bgm_se_id}, 总ep: {total_eps}, 已观看: {watched_eps}, coll: {coll}"
                    )
                    if total_eps <= 0:
                        logger.debug(
                            f"条目总集数未知（eps={total_eps}），跳过自动归档: "
                            f"subject_id={bgm_se_id}"
                        )
                    else:
                        if watched_eps >= total_eps:
                            bgm.change_collection_state(
                                subject_id=str(bgm_se_id),
                                state=COLLECTION_TYPE_DONE,
                            )
                            logger.debug(
                                f"bgm: {bgm_title or item.title} 所有剧集已看完（已看 {watched_eps}/{total_eps} 集），已自动归档为「看过」"
                            )
            except Exception as e:
                logger.warning(
                    f"TV番剧自动归档为「看过」失败（单集已处理）: subject_id={bgm_se_id} {e}"
                )

    @staticmethod
    def _is_primary_account_target(api: BangumiApi, primary_bgm: BangumiApi) -> bool:
        """判断目标账号实例是否与主流程的首选账号为同一 Bangumi 账号。

        优先按对象身份匹配；当同步中途因 OAuth 令牌刷新等原因重建了首选账号的
        缓存实例时，退化为按非空 ``username`` 字符串比对，避免把同一账号误判为
        「其余账号」而重复标记或触发误报通知。
        """
        if api is primary_bgm:
            return True
        api_user = getattr(api, "username", None)
        primary_user = getattr(primary_bgm, "username", None)
        return (
            isinstance(api_user, str)
            and isinstance(primary_user, str)
            and bool(api_user)
            and api_user == primary_user
        )

    def _mark_episode_for_other_accounts(
        self,
        item: CustomItem,
        primary_bgm: BangumiApi,
        bgm_se_id: str,
        bgm_ep_id: str,
        bgm_title: str,
        *,
        target_accounts: list[tuple[str, BangumiApi, Any]] | None = None,
    ) -> list[dict]:
        """把已解析的单集标记到首选账号之外的其余 Bangumi 账号

        同一媒体服务器用户名可被多个 Bangumi 账号声明（一人多号、与亲友共享
        观看记录）。首选账号由执行阶段管线完成标记，其余账号共享同一次集数
        解析结果，在此逐个补标记，不重复解析集数。

        其余账号不传入队 payload：待同步队列按媒体服务器用户名补发，入队会
        与首选账号产生重复条目，故其余账号遇 API 不可达只记录日志。

        单个其余账号标记失败只记录日志，不改变本次同步结果（结果由首选账号
        的标记状态决定）。

        Returns:
            每个其余账号一条标记结果（配置段名、Bangumi 用户名、成功/失败、
            失败原因），供同步记录详情按账号展示。
        """
        results: list[dict] = []
        if target_accounts is not None:
            iter_targets: list[tuple[str, BangumiApi, Any]] = list(target_accounts)
        else:
            user_prefs = self._resolve_user_sync_preferences(item.user_name)
            iter_targets = [
                (sec, api, user_prefs.per_section.get(sec))
                for sec, api in self._get_bangumi_account_targets_for_user(
                    item.user_name
                )
            ]
        for section, bgm, acct_prefs in iter_targets:
            if self._is_primary_account_target(bgm, primary_bgm):
                continue
            username = str(getattr(bgm, "username", "") or "")
            try:
                mark_status = self._retry_mark_episode(
                    bgm, str(bgm_se_id), str(bgm_ep_id)
                )
                if acct_prefs is not None and getattr(acct_prefs, "overrides", None):
                    self._mark_subject_completed_if_needed(
                        item, bgm, bgm_se_id, bgm_title, prefs=acct_prefs
                    )
                else:
                    self._mark_subject_completed_if_needed(
                        item, bgm, bgm_se_id, bgm_title
                    )
            except Exception as e:
                logger.warning(
                    f"其余 Bangumi 账号标记或归档失败（首选账号已标记）: "
                    f"subject_id={bgm_se_id} ep={bgm_ep_id} {e}"
                )
                results.append(
                    {
                        "section": section,
                        "username": username,
                        "status": "failed",
                        "message": str(e),
                    }
                )
            else:
                results.append(
                    {
                        "section": section,
                        "username": username,
                        "status": "success",
                        "mark_status": mark_status,
                        "message": self._format_mark_status_message(mark_status),
                    }
                )
        return results

    def _build_account_outcomes(
        self,
        item: CustomItem,
        primary_bgm: BangumiApi,
        other_results: list[dict],
        status: str,
        primary_message: str = "",
        primary_mark_status: int | None = None,
        *,
        lead_section: str | None = None,
        extra_outcomes: list[dict] | None = None,
        section_order: list[str] | None = None,
    ) -> list[dict]:
        """组装本次同步各 Bangumi 账号的结果，按登记顺序、首选在前。

        首选账号的标记由执行阶段管线完成，其结果即本次同步结果，故状态直接
        取 ``status``、结果说明取 ``primary_message``；剧场版链路无单集
        ``mark_status``（只置条目在看），传 ``None`` 由展示层回退到 ``message``。
        其余账号结果由 ``_mark_episode_for_other_accounts`` 收集后原样拼接在后面。

        首选账号也携带 ``mark_status``（剧集链路），与其余账号结构对齐，
        便于前端在「同步动作/同步结果」中按账号统一展示标记状态。
        """
        if lead_section is not None:
            primary_section = lead_section
        else:
            primary_section = ""
            for section, api in self._get_bangumi_account_targets_for_user(
                item.user_name
            ):
                if self._is_primary_account_target(api, primary_bgm):
                    primary_section = section
                    break
        primary_outcome = {
            "section": primary_section,
            "username": str(getattr(primary_bgm, "username", "") or ""),
            "status": status,
            "message": primary_message,
            "primary": True,
        }
        if primary_mark_status is not None:
            primary_outcome["mark_status"] = primary_mark_status
        combined = [
            primary_outcome,
            *({**r, "primary": False} for r in other_results),
            *({**r, "primary": False} for r in (extra_outcomes or [])),
        ]
        if section_order:
            order_map = {sec: idx for idx, sec in enumerate(section_order)}
            combined.sort(
                key=lambda r: order_map.get(r.get("section", ""), len(order_map))
            )
        return combined

    def _mark_movie_watching_for_other_accounts(
        self,
        item: CustomItem,
        primary_bgm: BangumiApi,
        subject_id: str,
        *,
        target_accounts: list[tuple[str, BangumiApi, Any]] | None = None,
    ) -> list[dict]:
        """把已匹配的剧场版条目置为「在看」到首选账号之外的其余 Bangumi 账号

        与 ``_mark_episode_for_other_accounts`` 对称，沿用剧场版链路只置条目
        收藏状态、不点单集。失败只记录日志，不改变本次同步结果。

        Returns:
            每个其余账号一条标记结果（配置段名、Bangumi 用户名、成功/失败、
            失败原因），供同步记录详情按账号展示。
        """
        results: list[dict] = []
        iter_targets = (
            [(sec, api) for sec, api, _ in target_accounts]
            if target_accounts is not None
            else self._get_bangumi_account_targets_for_user(item.user_name)
        )
        for section, bgm in iter_targets:
            if self._is_primary_account_target(bgm, primary_bgm):
                continue
            username = str(getattr(bgm, "username", "") or "")
            try:
                watching_status = bgm.ensure_subject_watching(str(subject_id))
                results.append(
                    {
                        "section": section,
                        "username": username,
                        "status": "success",
                        "mark_status": watching_status,
                        "message": self._format_watching_status_message(
                            watching_status
                        ),
                    }
                )
            except Exception as e:
                logger.warning(
                    f"其余 Bangumi 账号标记剧场版在看失败（首选账号已标记）: "
                    f"subject_id={subject_id} {e}"
                )
                results.append(
                    {
                        "section": section,
                        "username": username,
                        "status": "failed",
                        "message": str(e),
                    }
                )
        return results

    def _allocate_inline_run_id(self) -> str:
        """直调 sync_custom_item 时分配 run_id。"""
        with self._tasks_lock:
            self._task_counter += 1
            counter = self._task_counter
        return new_inline_sync_run_id(counter)

    def sync_custom_item(
        self, item: CustomItem, source: str = "custom"
    ) -> SyncResponse:
        """同步自定义项目（委托给 SyncOrchestrator）"""
        return self._orchestrator.sync_custom_item(item, source)

    # _sync_custom_item_impl / _sync_custom_item_body 已迁入
    # SyncOrchestrator._sync_impl / _body，统一编排请求→匹配→标记→持久化。

    def _check_user_permission(
        self, user_name: str, source: str = ""
    ) -> tuple[bool, str]:
        """检查用户是否有权限同步。

        返回 (allowed, error_message)：
        - allowed=True 时 error_message 为空
        - allowed=False 时 error_message 为细粒化错误原因
        """
        # 测试来源跳过权限校验（由 sync.test_skip_permission_check 控制）
        is_test_source = source in ("test", "test-match")
        # fongmi 调试同步也视为测试来源
        if source and source.startswith("fongmi-debug"):
            is_test_source = True
        if is_test_source and config_manager.get(
            "sync", "test_skip_permission_check", fallback=False
        ):
            return True, ""

        # DB 为唯一真相源：按账号数量推导单/多用户语义（列表长度=1 即单用户）
        from app.core import accounts as _accounts

        accounts_list = _accounts.list_bangumi_accounts()
        if len(accounts_list) <= 1:
            # 单用户语义：检查 media_server_usernames 是否包含该用户
            allowed = _accounts.get_single_mode_media_usernames()
            if not allowed:
                logger.error(
                    "未设置 Bangumi 账号的 media_server_usernames（媒体服务器用户名），请检查配置"
                )
                return False, (
                    "未配置媒体服务器用户名（media_server_username），"
                    "请在配置页面填写后再同步"
                )
            if user_name not in allowed:
                logger.debug(f"非配置同步用户：{user_name}，跳过")
                return False, (
                    f"用户 {user_name} 不在允许同步的媒体服务器用户名列表中"
                    f"（当前配置: {', '.join(allowed)}）"
                )
            # 账号已停用：与多用户模式一致地短路，避免继续执行匹配流程
            if accounts_list and not accounts_list[0].get("enabled", True):
                logger.debug(f"账号已停用，跳过同步：{user_name}")
                return False, (
                    f"用户 {user_name} 对应的 Bangumi 账号已停用，不参与同步"
                )
        else:
            # 多用户语义：检查用户是否在映射中
            user_mappings = _accounts.get_user_mappings()
            if user_name not in user_mappings:
                logger.debug(f"多用户模式下用户 {user_name} 未配置映射，跳过")
                return False, (
                    f"用户 {user_name} 未在用户映射中配置（多用户模式下"
                    "需在 Bangumi 账号中填写 media_server_username）"
                )

            # 检查对应的bangumi配置是否存在且有效（账号已停用或缺少 username/令牌时缺失）
            bangumi_config = self._get_bangumi_config_for_user(user_name)
            if not bangumi_config:
                logger.error(
                    f"多用户模式下用户 {user_name} 无可用 Bangumi 账号"
                    "（已停用或配置无效），跳过同步"
                )
                return False, (
                    f"用户 {user_name} 对应的 Bangumi 账号已停用，"
                    "或配置无效（缺少 username / access_token）"
                )

        return True, ""

    def _is_title_blocked(
        self,
        title: str,
        ori_title: str | None = None,
        season: int = 1,
        episode: int = 0,
    ) -> bool:
        """检查番剧标题是否命中屏蔽关键词（DB 统一入口）

        **自定义映射优先**：命中自定义映射时直接放行，即使标题含屏蔽词。
        理由是自定义映射代表用户**显式指定**的意图（"我就要同步这一部"），
        优先级高于"屏蔽某类标题"的粗粒度规则 —— 否则用户将无法为含屏蔽词的
        作品建立映射。

        生效时机：**匹配前**（与历史 ``[sync] blocked_keywords`` 一致）。

        ``season`` / ``episode`` 参与「自定义映射优先」的判定：高级格式映射
        只在 season 相符时才算命中，集数分段映射还要求 episode 落在某个区间内，
        因此必须由调用方传入真实值；否则第 2 季请求会被第 1 季的映射放行，
        绕过屏蔽词。

        判定统一委托 ``mapping_service.matches_any``，**不再自行解包
        find_mapping 的返回值** —— 曾经因此在该函数签名变更后静默失效
        （异常被下面的 except 吞掉，表现为映射不再豁免屏蔽词）。
        """
        # 自定义映射优先：显式意图压过屏蔽规则
        try:
            hit = mapping_service.matches_any(
                title=title or "",
                ori_title=ori_title or "",
                season=season,
                episode=episode,
            )
            # 严格归一为 bool：mapping_service 在测试中常被整体 mock，
            # MagicMock 的返回值恒为真值，会让「未命中」被当成命中而误豁免屏蔽。
            if hit is True:
                logger.debug(f"标题 {title!r} 命中自定义映射，跳过屏蔽关键词判定")
                return False
        except Exception as e:  # noqa: BLE001 — 映射查询失败不阻断判定
            logger.debug(f"查询自定义映射失败（继续按屏蔽词判定）: {e}")

        matched = self._get_blocked_keyword(title or "", ori_title or "")
        if matched:
            logger.info(f'番剧标题 "{title}" 命中屏蔽关键词 "{matched}"，跳过同步')
            return True
        return False

    def _format_subject_not_found_message(self, item: CustomItem, detail: str) -> str:
        """同步记录用：未找到条目时的说明（与日志语义对齐）。"""
        parts = ["未查询到番剧信息，跳过"]
        if detail:
            parts.append(detail)
        if item.release_date and len(item.release_date) >= 8:
            parts.append(f"premiere_date={item.release_date[:10]}")
        return "；".join(parts)

    def _get_match_confidence_threshold(self) -> float:
        """读取同步配置 `match_confidence_threshold`（模糊匹配自动采用阈值）。

        低于该相似度的 Bangumi API 匹配不会自动采用，而是沉淀到待审队列。
        默认值见 ``DEFAULT_MATCH_CONFIDENCE_THRESHOLD``；配置缺失或非法时回退到它。
        """
        try:
            val = config_manager.get(
                "sync",
                "match_confidence_threshold",
                fallback=DEFAULT_MATCH_CONFIDENCE_THRESHOLD,
            )
            return float(val)
        except (TypeError, ValueError):
            return DEFAULT_MATCH_CONFIDENCE_THRESHOLD

    # ------------------------------------------------------------------
    # 账号偏好与匹配缓存管理
    # ------------------------------------------------------------------

    def invalidate_match_cache(self) -> None:
        """清空匹配缓存（如人工纠正条目制作地区后立即生效）。"""
        self._match_cache.clear()

    def _resolve_user_sync_preferences(self, user_name: str):
        """一次性免解密解析某媒体服务器用户名下全部启用账号的偏好快照。"""
        from app.core import accounts as _accounts

        return _accounts.resolve_user_sync_preferences(
            user_name, cfg_manager=config_manager
        )

    def _is_real_action_enabled_for_user(self, user_name: str) -> bool:
        """该用户下是否至少有一个启用账号开启了三次元同步。"""
        return bool(
            self._resolve_user_sync_preferences(user_name).any_enable_real_action
        )

    # ------------------------------------------------------------------
    # 匹配结果记忆化
    # ------------------------------------------------------------------

    @staticmethod
    def _match_cache_key(
        item: CustomItem,
        wildcard_episode: bool = False,
        enable_real_action: bool | None = None,
    ) -> tuple:
        """匹配缓存键：覆盖所有会改变匹配结果的输入

        - config_version：配置重载后自增，旧键自然不再命中，无需订阅回调
        - mapping_revision：bangumi_mapping.json 的 ``(路径, mtime_ns, size)``。
          自定义映射是**按文件 mtime 热读**的，改映射不会抬升 config_version，
          若键里不带这一维，命中缓存会跳过整个 MatchPipeline（含
          CustomMapping），刚改的映射要等 TTL 到期才生效。
          取 mtime 而非内容哈希：与 ``load_custom_mappings`` 的热重载判据同源，
          且只多一次 stat。
        - user_name：API 凭据按用户区分（映射本身是全局的，不区分用户）
        - episode：条目选择与集号无关，但分段映射会按媒体集号算出
          ``mapping_target_episode``。因此额外维护一个 episode 置零的
          「集无关键」，只在换算结果为 None 时写入——这样同标题不同集
          能共享条目级结果，而按集换算过的结果绝不会被跨集复用。
        - enable_real_action：多账号聚合后的三次元开关（不同账号差异影响召回集合）。
        """
        return (
            config_manager.get_config_version(),
            get_mapping_revision(),
            (getattr(item, "title", None) or "").strip(),
            (getattr(item, "ori_title", None) or "").strip(),
            int(getattr(item, "season", None) or 1),
            0 if wildcard_episode else int(getattr(item, "episode", None) or 0),
            getattr(item, "media_type", None) or "",
            (getattr(item, "release_date", None) or "")[:10],
            getattr(item, "user_name", None) or "",
            bool(enable_real_action) if enable_real_action is not None else None,
        )

    def _load_cached_match(
        self,
        key: tuple,
        wildcard_key: tuple,
        trace: MatchTrace | None,
        subject_info_out: dict[str, Any] | None = None,
    ) -> tuple[str | None, bool, str] | None:
        """命中则回填 trace 并返回结果三元组；未命中或已过期返回 None

        先查精确键（含 episode），再查集无关键。后者只在换算结果与集号无关
        时写入，因此不会把「按集换算过的目标集号」跨集复用。
        """
        entry = self._match_cache.get(key)
        if entry is None:
            entry = self._match_cache.get(wildcard_key)
        if entry is None:
            return None
        result, snapshot, stored_at = entry
        if time.monotonic() - stored_at > _MATCH_CACHE_TTL_SECONDS:
            self._match_cache.pop(key, None)
            self._match_cache.pop(wildcard_key, None)
            return None
        if trace is not None:
            # deepcopy：MatchStep / MatchCandidate 都是可变 dataclass，
            # 共享实例会让两次请求的 trace 互相污染。
            trace.steps.extend(copy.deepcopy(snapshot["steps"]))
            for name, value in snapshot["fields"].items():
                setattr(trace, name, value)
        if subject_info_out is not None and snapshot.get("subject_meta"):
            subject_info_out.update(copy.deepcopy(snapshot["subject_meta"]))
        return result

    def _store_cached_match(
        self,
        keys: tuple[tuple, ...],
        result: tuple,
        trace: MatchTrace,
        subject_meta: dict[str, Any] | None = None,
    ) -> None:
        """写入缓存（FIFO 淘汰）。调用方保证只传成功结果。

        多个键共享同一份 snapshot：读取侧先 deepcopy 再消费，共享安全，
        避免为「精确键 + 集无关键」重复复制 trace。
        仅存储精简后的 subject_meta（不含 manual_override，人工纠正始终实时查 Layer 0）。
        """
        snapshot = {
            "steps": copy.deepcopy(trace.steps),
            "fields": {name: getattr(trace, name) for name in _CACHED_TRACE_FIELDS},
            "subject_meta": copy.deepcopy(subject_meta) if subject_meta else None,
        }
        stored_at = time.monotonic()
        for key in dict.fromkeys(keys):
            if len(self._match_cache) >= _MATCH_CACHE_MAXSIZE:
                self._match_cache.pop(next(iter(self._match_cache)), None)
            self._match_cache[key] = (result, snapshot, stored_at)

    def _find_subject_id(
        self,
        item: CustomItem,
        trace: MatchTrace | None = None,
        *,
        enable_real_action: bool | None = None,
        subject_info_out: dict[str, Any] | None = None,
    ) -> tuple[str | None, bool, str]:
        """根据标题和日期查找番剧ID。

        返回 (subject_id, is_season_matched_id, failure_detail)。
        成功时 failure_detail 为空字符串；失败时为简短原因，供同步记录与日志使用。

        当传入 trace 时，会记录每个匹配阶段的详细过程。

        通过 MatchPipeline 编排 4 个 step（Normalize/CustomMapping/
        BangumiData/APISearch），trace 填充收敛到 _record_trace 单一入口。
        """
        cache_key = self._match_cache_key(item, enable_real_action=enable_real_action)
        wildcard_key = self._match_cache_key(
            item, wildcard_episode=True, enable_real_action=enable_real_action
        )
        cached = self._load_cached_match(
            cache_key, wildcard_key, trace, subject_info_out=subject_info_out
        )
        if cached is not None:
            return cached

        # 构建管道上下文
        from app.services.matching.context import MatchContext
        from app.services.matching.pipeline import MatchPipeline
        from app.services.matching.steps.api_search_main import APISearchStep
        from app.services.matching.steps.custom_mapping import CustomMappingStep
        from app.services.matching.steps.normalize import NormalizeStep

        actual_trace = trace or MatchTrace()
        # bgm 延迟到 ArchiveShortcutStep/APISearchStep 内部获取：
        # custom_mapping/bangumi_data 不需要 bgm
        ctx = MatchContext(
            item=item,
            bgm=None,  # ArchiveShortcutStep/APISearchStep 内部通过 service 获取
            trace=actual_trace,
            service=self,
            enable_real_action=enable_real_action,
        )

        extra_steps = []
        try:
            from app.plugins.hooks import plugin_hooks

            extra_steps = list(plugin_hooks.extra_match_steps())
        except Exception:
            extra_steps = []
        if not extra_steps:
            from app.plugins.builtin.bangumi_archive.step import ArchiveShortcutStep
            from app.plugins.builtin.bangumi_data.step import BangumiDataStep

            extra_steps = [BangumiDataStep(), ArchiveShortcutStep()]

        # 构建管道：Normalize → CustomMapping → [匹配插件 Step] → APISearch
        # ArchiveShortcut 与 APISearchStep 同级：archive 开启且命中时设置 ctx.bgm_data，
        # APISearchStep 检测到已有数据后跳过 bgm_search()，直接走候选排序 + post_search 改选。
        # archive 关闭/未命中时 APISearchStep 正常走 API 搜索（托底）。
        pipeline = MatchPipeline(
            [
                NormalizeStep(),
                CustomMappingStep(),
                *extra_steps,
                APISearchStep(),
            ]
        )

        result = pipeline.run(ctx)

        # 传播 ctx.is_ambiguous 到 trace，编排器据此发 match_ambiguous 通知
        actual_trace.is_ambiguous = ctx.is_ambiguous
        # 自定义映射的显式性与分段目标集号同样经 trace 传给执行阶段：
        # _find_subject_id 的 3 元组返回值被大量调用方依赖，不扩签名。
        actual_trace.mapping_is_explicit = ctx.mapping_is_explicit
        actual_trace.mapping_target_episode = ctx.mapping_target_episode
        if subject_info_out is not None and result.matched_subject_info:
            subject_info_out.update(copy.deepcopy(result.matched_subject_info))

        # 注：此处原有一个「负样本黑名单 veto」——匹配命中后按 subject_id 比对
        # title_blacklist，命中则清空 result.subject_id 转为漏标。
        # 该逻辑已随黑名单统一（方案 1）**移除**：屏蔽规则现在全部是标题关键词，
        # 已在匹配前的参数校验阶段拦截（见 _is_title_blocked），无需事后否决。
        # 移除同时消除了原实现的一处不一致：veto 只清 result 字段、
        # 不清 trace.final_subject_id，会让「已拦截」的记录看起来像匹配成功过。

        # 匹配歧义检测已前移到 APISearchStep（设置 ctx.is_ambiguous），
        # 通知职责由编排器统一发送，_find_subject_id 不再直接发通知。

        final_result = (
            result.subject_id,
            result.is_season_matched_id,
            result.failure_detail,
        )
        # 只缓存成功结果：失败可能来自网络抖动/限流，缓存会把一次偶发
        # 故障固化 5 分钟，与「宁可漏标也不写错」的方向相反。
        if result.subject_id:
            # 集号换算结果为空时，匹配与集号无关，额外写一条集无关键，
            # 让同标题的后续集直接命中条目级结果。
            cache_keys = [cache_key]
            if actual_trace.mapping_target_episode is None:
                cache_keys.append(wildcard_key)
            self._store_cached_match(
                tuple(cache_keys),
                final_result,
                actual_trace,
                subject_meta=result.matched_subject_info,
            )
        return final_result

    # 入口幂等窗口（秒）。只挡「刚刚成功过又被重推」的请求：
    # 客户端在网络抖动时的自动重推通常集中在几分钟内。
    _IDEMPOTENT_WINDOW_SECONDS = 600

    def _check_idempotent_skip(
        self, item: CustomItem, actual_source: str
    ) -> SyncResponse | None:
        """窗口内已成功同步过的同一集直接短路，返回既成响应

        放行规则：
        - ``retry-*`` 来源：重试器/用户显式要求重跑，必须放行
        - ``test*`` 来源：用例与调试不参与幂等，避免相互干扰
        - 剧场版（episode<=0）：没有集号语义，走各自标记路径

        只认 ``status='success'`` 的历史记录。失败不在幂等范围内——
        失败重试是有效补偿，挡住它等于让一次网络抖动永久生效。
        """
        source = actual_source or ""
        if source.startswith("retry") or source.startswith("test"):
            return None
        if not item.title or int(item.episode or 0) <= 0:
            return None

        hit = database_manager.find_recent_success(
            user_name=item.user_name or "",
            title=item.title,
            season=int(item.season or 1),
            episode=int(item.episode or 0),
            media_type=item.media_type or "episode",
            within_seconds=self._IDEMPOTENT_WINDOW_SECONDS,
        )
        # 严格校验返回形状：Mock/异常实现可能返回非 None 的哨兵对象，
        # 只判 is None 会把它们误当成「有历史成功记录」而错误短路。
        if not isinstance(hit, dict) or hit.get("id") is None:
            return None

        logger.info(
            f"幂等命中，跳过重复同步: {item.title} S{int(item.season or 1):02d}"
            f"E{int(item.episode or 0):02d} -> 记录 #{hit['id']}"
            f"（{hit['timestamp']}, subject={hit['subject_id']}）"
        )
        return SyncResponse(
            status="success",
            message=(
                f"幂等命中：该集已于 {hit['timestamp']} 同步成功，本次跳过重复处理"
            ),
            data={
                "idempotent": True,
                "original_record_id": hit["id"],
                "subject_id": hit["subject_id"],
            },
        )

    def _get_bangumi_config_for_user(self, user_name: str) -> dict[str, str] | None:
        """根据媒体服务器用户名获取对应的bangumi配置（DB 为唯一真相源）"""
        from app.core import accounts as _accounts

        return _accounts.get_bangumi_config_for_user(user_name)

    def _resolve_bangumi_section_for_user(self, user_name: str) -> str | None:
        """解析媒体服务器用户名当前对应的首选有效 Bangumi 账号段名。"""
        from app.core import accounts as _accounts

        try:
            sections = _accounts.get_bangumi_sections_for_user(user_name)
        except Exception as e:
            logger.debug(f"解析用户 {user_name} 的 Bangumi 账号段失败: {e}")
            return None
        for section in sections:
            try:
                if _accounts.get_bangumi_config_by_section(section) is not None:
                    return section
            except Exception as e:
                logger.debug(f"读取 Bangumi 账号段 {section} 配置失败: {e}")
        return None

    def _maybe_refresh_bangumi_config(
        self,
        bangumi_config: dict[str, Any],
        resolve_section,
        reload_config,
    ) -> dict[str, Any]:
        """OAuth 令牌临近过期时按 section 刷新并返回最新账号配置。

        正常同步只会执行一次纯内存判断，不查库也不发请求；仅当本地配置显示
        OAuth 令牌临近过期时才解析 section 并触发刷新，并发去重由
        ``BangumiAuthService`` 的 per-section 锁负责。
        """
        try:
            from ..bangumi.auth import bangumi_auth_service
        except Exception as e:
            logger.debug(f"加载 Bangumi 认证服务失败，跳过令牌续期检查: {e}")
            return bangumi_config
        if not bangumi_auth_service.needs_refresh(bangumi_config):
            return bangumi_config
        section = resolve_section()
        if not section:
            return bangumi_config
        try:
            refreshed = bangumi_auth_service.refresh_primary_token_if_needed(section)
        except Exception as e:
            logger.warning(
                f"自动刷新 Bangumi OAuth 令牌失败（{section}）: {e}，将读取最新配置"
            )
            refreshed = False
        # 即使本线程持锁后 double-check 发现已被其他线程刷新（返回 False），也要
        # 重读最新配置，避免把调用前读到的旧 access_token 继续用于本次同步。
        try:
            latest = reload_config()
        except Exception as e:
            logger.warning(
                f"刷新 Bangumi OAuth 令牌后重读账号配置失败（{section}）: {e}"
            )
            return bangumi_config
        if (
            isinstance(latest, dict)
            and latest.get("username")
            and latest.get("access_token")
        ):
            return latest
        if refreshed:
            logger.debug(f"Bangumi OAuth 令牌已刷新（{section}），但重读配置不完整")
        return bangumi_config

    def _get_or_create_bangumi_api(
        self, cache_key: str, bangumi_config: dict[str, Any]
    ) -> BangumiApi:
        """按缓存键复用已有的 BangumiApi 实例，配置变更时失效重建

        复用实例可避免每次同步都重新构造 httpx.Client（含连接池建立），
        同时让 BangumiApi 内部的 OrderedDict 实例缓存跨调用点生效，
        显著降低单次同步耗时（特别是跨季遍历场景）。

        缓存键由调用方加命名空间前缀：按用户名取用 ``u:`` 前缀、按配置段取用
        ``s:`` 前缀，避免两个命名空间共用同一扁平 dict 键时互相覆盖。

        线程安全：通过 ``_bangumi_api_cache_lock`` 串行化缓存查询与实例重建，
        防止并发同步在冷缓存或令牌刷新时各自构造不同实例互相覆盖，进而导致
        下游按对象身份识别首选账号时误判。
        """
        # 组装配置快照：bangumi section + dev section 中影响 API 行为的字段
        dev_snapshot = config_manager.get_dev_http_snapshot()
        config_snapshot = {
            "username": bangumi_config["username"],
            "access_token": bangumi_config["access_token"],
            "private": bangumi_config["private"],
            "http_proxy": dev_snapshot["script_proxy"],
            "ssl_verify": dev_snapshot["ssl_verify"],
            "bgm_api_proxy": dev_snapshot["bgm_api_proxy"],
            "bgm_next_proxy": dev_snapshot["bgm_next_proxy"],
            "ech_mode": dev_snapshot["ech_mode"],
        }

        with self._bangumi_api_cache_lock:
            # 缓存命中：实例存在且配置快照未变化
            cached = self._bangumi_api_cache.get(cache_key)
            if cached is not None and cached[1] == config_snapshot:
                return cached[0]

            # 未命中或配置变更：创建新实例
            api = BangumiApi(
                username=config_snapshot["username"],
                access_token=config_snapshot["access_token"],
                private=config_snapshot["private"],
                http_proxy=config_snapshot["http_proxy"],
                ssl_verify=config_snapshot["ssl_verify"],
                bgm_api_proxy=config_snapshot["bgm_api_proxy"],
                bgm_next_proxy=config_snapshot["bgm_next_proxy"],
                ech_mode=config_snapshot["ech_mode"],
            )
            self._bangumi_api_cache[cache_key] = (api, config_snapshot)
            return api

    def _get_bangumi_api_by_section(self, section_name: str) -> BangumiApi | None:
        """根据配置段名获取对应的BangumiApi实例

        按配置段缓存实例，让同一媒体服务器用户名下的多个 Bangumi 账号各自
        持有实例，互不覆盖。
        """
        from app.core import accounts as _accounts

        bangumi_config = _accounts.get_bangumi_config_by_section(section_name)
        if not bangumi_config:
            return None

        bangumi_config = self._maybe_refresh_bangumi_config(
            bangumi_config,
            lambda: section_name,
            lambda: _accounts.get_bangumi_config_by_section(section_name),
        )

        if not bangumi_config["username"] or not bangumi_config["access_token"]:
            logger.error(f"配置段 {section_name} 的bangumi配置不完整")
            return None

        return self._get_or_create_bangumi_api("s:" + section_name, bangumi_config)

    def _get_bangumi_api_for_user(self, user_name: str) -> BangumiApi | None:
        """根据用户名获取对应的BangumiApi实例（首选账号）

        同一媒体服务器用户名绑定多个 Bangumi 账号时返回首选（首个配置完整的）
        账号实例；需要对全部账号各执行一次标记时使用
        ``_get_bangumi_account_targets_for_user``。

        按用户缓存实例，配置变更时自动失效重建。
        """
        bangumi_config = self._get_bangumi_config_for_user(user_name)
        if not bangumi_config:
            return None

        bangumi_config = self._maybe_refresh_bangumi_config(
            bangumi_config,
            lambda: self._resolve_bangumi_section_for_user(user_name),
            lambda: self._get_bangumi_config_for_user(user_name),
        )

        if not bangumi_config["username"] or not bangumi_config["access_token"]:
            logger.error(f"用户 {user_name} 的bangumi配置不完整")
            return None

        return self._get_or_create_bangumi_api("u:" + user_name, bangumi_config)

    def _get_bangumi_account_targets_for_user(
        self, user_name: str
    ) -> list[tuple[str, BangumiApi]]:
        """返回该用户名下全部 Bangumi 账号的（配置段名, 实例），按登记顺序。

        同一媒体服务器用户名可被多个 Bangumi 账号声明时返回全部账号（按账号
        登记顺序），供一人多号或与亲友共享观看记录的场景对每个账号各执行一次
        标记，并按配置段名区分各账号的标记结果。未绑定任何账号时返回空列表。

        首选（首个配置完整的）账号沿用 ``_get_bangumi_api_for_user`` 的实例，
        与主流程持有同一对象；其余账号按配置段缓存，互不覆盖。
        """
        from app.core import accounts as _accounts

        sections = _accounts.get_bangumi_sections_for_user(user_name)
        primary_index = next(
            (
                index
                for index, section in enumerate(sections)
                if _accounts.get_bangumi_config_by_section(section) is not None
            ),
            None,
        )
        if primary_index is None:
            return []

        targets: list[tuple[str, BangumiApi]] = []
        for index, section in enumerate(sections):
            if index == primary_index:
                api = self._get_bangumi_api_for_user(user_name)
            else:
                api = self._get_bangumi_api_by_section(section)
            if api is not None:
                targets.append((section, api))
        return targets

    def _get_bangumi_data(self) -> BangumiData:
        """获取BangumiData实例（使用实例缓存避免内存泄漏）"""
        if self._bangumi_data_cache is None:
            self._bangumi_data_cache = bangumi_data
        return self._bangumi_data_cache

    def reset_all_api_unreachable_flags(self) -> int:
        """批量复位所有缓存 BangumiApi 实例的不可达标记，返回复位数量。

        补发调度器批量探测成功（_probe_api）后调用：一次探测通过即统一恢复
        全部账号实例（含其余 Bangumi 账号），避免每个实例各自等 TTL 到期、
        每条同步任务各探一次的「无用重试」堆积。探测失败时不调用，
        维持不可达状态。
        """
        count = 0
        with self._bangumi_api_cache_lock:
            cached_items = list(self._bangumi_api_cache.items())
        for _cache_key, (api, _snapshot) in cached_items:
            if api.is_api_unreachable():
                api.mark_api_reachable()
                count += 1
        if count:
            logger.info(f"已统一复位 {count} 个 BangumiApi 实例的不可达标记")
        return count

    # ------------------------------------------------------------------
    # 待同步队列补发：API 恢复后由调度器或手动 API 触发
    # ------------------------------------------------------------------

    def replay_pending_item(self, record: dict) -> dict[str, Any]:
        """补发单条待同步任务（与批量补发共享可重入锁，避免并发重复标记）。"""
        with self._replay_lock:
            return self._replay_pending_item_locked(record)

    def _replay_pending_item_locked(self, record: dict) -> dict[str, Any]:
        """补发单条待同步任务，返回 {success, message, should_mark_synced, sync_record_id}

        从 pending_sync_queue 表读取一条记录，反序列化 payload：
        - 剧场版（media_type 为 movie/real_action）：走 ensure_subject_watching 链路
        - 剧集：走完整的 mark_episode_watched 链路
        成功时 should_mark_synced=True；仍然不可达时 should_mark_synced=False
        （不入队，因为已在队列里，只累加 attempts）；
        业务错误时 should_mark_synced=True（标记 abandoned）。

        返回值中 sync_record_id 为关联的 sync_records 行 id（可能为 None，旧数据无此字段），
        供调用方在补发成功/放弃时回写 sync_records.status 形成状态闭环。
        """
        record_id = int(record.get("id", 0))
        user_name = record.get("user_name", "")
        subject_id = str(record.get("subject_id", ""))
        episode_id = record.get("episode_id") or ""
        payload_json = record.get("payload_json") or "{}"
        # pending_sync_queue.sync_record_id（旧数据为 NULL）
        sync_record_id_raw = record.get("sync_record_id")
        sync_record_id: int | None = None
        if sync_record_id_raw is not None:
            try:
                sync_record_id = int(sync_record_id_raw)
            except (TypeError, ValueError):
                sync_record_id = None

        try:
            payload = json.loads(payload_json)
        except Exception:
            payload = {}

        # 反序列化为 CustomItem 以复用同步逻辑
        try:
            item = CustomItem(**payload)
        except Exception as e:
            logger.error(
                f"补发失败：payload 反序列化异常 record_id={record_id} error={e}"
            )
            return {
                "success": False,
                "message": f"payload 反序列化失败: {e}",
                "should_mark_synced": True,  # 数据损坏，标记为已处理避免无限重试
                "sync_record_id": sync_record_id,
            }

        bgm = self._get_bangumi_api_for_user(user_name)
        if not bgm:
            return {
                "success": False,
                "message": f"用户 {user_name} 的 bangumi 配置不可用",
                "should_mark_synced": False,  # 配置问题，不标记，等用户修复
                "sync_record_id": sync_record_id,
            }

        # 补发场景下，调度器已通过 _probe_api 确认 API 可达；
        # 但缓存的 BangumiApi 实例可能仍带着上一轮失败的 _api_unreachable 标记（TTL 未过期）。
        # 强制清除标记，避免 mark_episode_watched/ensure_subject_watching 第一步就被短路返回 _PendingSyncQueued。
        bgm.mark_api_reachable()

        # 未匹配条目（API 不可达熔断窗口内入队）：走完整同步链路完成匹配与标记
        if not subject_id.strip():
            replay_source = record.get("source", "") or item.source or "replay"
            return self._replay_unmatched_pending_item(
                record_id=record_id,
                item=item,
                bgm=bgm,
                replay_source=replay_source,
                sync_record_id=sync_record_id,
            )

        # 优先按队列里存的 subject_id + episode_id 直接标记
        # （比走完整匹配链路快且避免重复消耗 API 调用）
        try:
            bgm_se_id = str(subject_id)
            bgm_ep_id = str(episode_id) if episode_id else ""
        except Exception as e:
            return {
                "success": False,
                "message": f"subject_id/episode_id 解析失败: {e}",
                "should_mark_synced": True,
                "sync_record_id": sync_record_id,
            }

        # 剧场版场景：仅标记条目为在看，不点单集
        is_movie = payload.get("media_type") in ("movie", "real_action")

        try:
            if is_movie:
                mark_status = bgm.ensure_subject_watching(bgm_se_id)
            else:
                mark_status = self._retry_mark_episode(
                    bgm,
                    bgm_se_id,
                    bgm_ep_id,
                    queue_payload=item.model_dump(),
                )
        except _PendingSyncQueued:
            # 仍然不可达，不累加 attempts（避免 TTL 期内频繁重试时累加无意义次数）
            return {
                "success": False,
                "message": "API 仍不可达，已重新入队（不累加 attempts）",
                "should_mark_synced": False,
                "sync_record_id": sync_record_id,
            }
        except Exception as e:
            if is_movie:
                logger.error(
                    f"补发标记失败 record_id={record_id} subject={bgm_se_id}: {e}"
                )
            else:
                logger.error(
                    f"补发标记失败 record_id={record_id} "
                    f"subject={bgm_se_id} ep={bgm_ep_id}: {e}"
                )
            return {
                "success": False,
                "message": f"标记失败: {e}",
                "should_mark_synced": False,  # 业务异常暂不放弃，由 attempts 累加控制
                "sync_record_id": sync_record_id,
            }

        if mark_status == MARK_QUEUED:
            # 仍然不可达，已重新入队（去重逻辑会刷新原记录的 created_at）
            return {
                "success": False,
                "message": "API 仍不可达，已重新入队",
                "should_mark_synced": False,
                "sync_record_id": sync_record_id,
            }

        # 补发成功：其余 Bangumi 账号共享本次补发结果（入队只记首选账号）
        if is_movie:
            self._mark_movie_watching_for_other_accounts(item, bgm, bgm_se_id)
        else:
            self._mark_episode_for_other_accounts(item, bgm, bgm_se_id, bgm_ep_id, "")

        # 补发成功，发通知（可选）
        try:
            notification_service.notify(
                "sync_replayed",
                item,
                record.get("source", "") or "replay",
                subject_id=bgm_se_id,
                episode_id=bgm_ep_id,
                mark_status=mark_status,
            )
        except Exception as notify_err:
            logger.warning(f"补发通知发送失败（不影响补发结果）: {notify_err}")

        return {
            "success": True,
            "message": f"补发成功 mark_status={mark_status}",
            "should_mark_synced": True,
            "mark_status": mark_status,
            "sync_record_id": sync_record_id,
        }

    def _replay_unmatched_pending_item(
        self,
        *,
        record_id: int,
        item: CustomItem,
        bgm: BangumiApi,
        replay_source: str,
        sync_record_id: int | None,
    ) -> dict[str, Any]:
        """补发未匹配（subject_id 为空）的待同步任务：执行完整匹配+同步流程。"""
        try:
            resp = self.sync_custom_item(item, source=replay_source)
        except Exception as e:
            logger.error(f"未匹配任务补发异常 record_id={record_id}: {e}")
            return {
                "success": False,
                "message": f"补发失败: {e}",
                "should_mark_synced": False,
                "sync_record_id": sync_record_id,
            }

        if resp.status == "success":
            return {
                "success": True,
                "message": f"补发成功（{resp.message}）",
                "should_mark_synced": True,
                "sync_record_id": sync_record_id,
            }
        if resp.status == "ignored":
            return {
                "success": True,
                "message": f"补发跳过（{resp.message}）",
                "should_mark_synced": True,
                "sync_record_id": sync_record_id,
            }
        if resp.status == "queued":
            # 若本轮已完成匹配并生成了新的已匹配待同步行，则标记当前旧的未匹配行完成，
            # 避免队列中残留重复任务。
            matched_sid = str((resp.data or {}).get("subject_id") or "").strip()
            if matched_sid and record_id:
                database_manager.mark_pending_sync_synced(record_id)
            return {
                "success": False,
                "message": "API 仍不可达，等待下次补发",
                "should_mark_synced": False,
                "sync_record_id": sync_record_id,
            }

        # resp.status == "error"：若因执行期间 API 再次不可达导致失败，保留在队列待下次补发
        if bgm.is_api_unreachable():
            return {
                "success": False,
                "message": "API 仍不可达，等待下次补发",
                "should_mark_synced": False,
                "sync_record_id": sync_record_id,
            }
        # API 可达但匹配/执行失败：sync_custom_item 已写入 error 记录与候选，
        # 标记本条队列任务终结（abandoned）以避免反复重试刷屏
        return {
            "success": False,
            "message": resp.message or "未匹配任务补发失败",
            "should_mark_synced": True,
            "sync_record_id": sync_record_id,
        }

    def replay_pending_batch(
        self, limit: int = 20, user_name: str | None = None
    ) -> dict[str, Any]:
        """批量补发待同步任务（进程内串行化，避免手动与定时重复补发同一批）。"""
        with self._replay_lock:
            return self._replay_pending_batch_locked(limit, user_name)

    def _replay_pending_batch_locked(
        self, limit: int = 20, user_name: str | None = None
    ) -> dict[str, Any]:
        """批量补发待同步任务，返回统计 {total, success, failed, still_unreachable}

        user_name 非 None 时仅补发该用户的任务（多用户隔离）。
        """
        max_attempts = int(
            config_manager.get("bangumi-replay", "max_attempts", fallback=50)
        )
        records = database_manager.fetch_pending_sync(
            limit=limit, max_attempts=max_attempts, user_name=user_name
        )
        if not records:
            return {"total": 0, "success": 0, "failed": 0, "still_unreachable": 0}

        total = len(records)
        success = 0
        failed = 0
        still_unreachable = 0
        threshold = int(
            config_manager.get(
                "bangumi-replay", "replay_unreachable_threshold", fallback=3
            )
        )
        consecutive_unreachable = 0

        for record in self._iter_batch(records):
            record_id = int(record.get("id", 0))
            result = self.replay_pending_item(record)
            sync_record_id = result.get("sync_record_id")
            if result["success"]:
                success += 1
                consecutive_unreachable = 0
                if result.get("should_mark_synced"):
                    database_manager.mark_pending_sync_synced(record_id)
                    # 回写 sync_records：queued → retried（补发成功统一为 retried，
                    # 与手动重试/候选确认补发路径一致，避免统计分裂）
                    if sync_record_id:
                        try:
                            database_manager.update_sync_record_status(
                                sync_record_id,
                                "retried",
                                f"补发成功（{result.get('message', '')}）",
                            )
                        except Exception as e:
                            logger.warning(
                                f"回写 sync_records 状态失败 "
                                f"sync_record_id={sync_record_id}: {e}"
                            )
            else:
                # 检查消息判断是否仍然不可达
                msg = (result.get("message") or "").lower()
                if "不可达" in msg or "unreachable" in msg:
                    still_unreachable += 1
                    consecutive_unreachable += 1
                    # 连续 N 条不可达才中止，避免单条瞬时故障阻断后续
                    if consecutive_unreachable >= threshold:
                        logger.info(f"连续 {threshold} 条任务不可达，中止本轮补发")
                        break
                else:
                    failed += 1
                    consecutive_unreachable = 0
                    # 不可恢复错误（如 payload 损坏、或未匹配任务已移交 error/候选）：
                    # 直接标记 abandoned，避免反复重试刷屏
                    if result.get("should_mark_synced"):
                        database_manager.mark_pending_sync_abandoned(
                            record_id,
                            reason=result.get("message", "") or "unrecoverable error",
                        )
                        if sync_record_id:
                            try:
                                database_manager.update_sync_record_status(
                                    sync_record_id,
                                    "error",
                                    f"补发失败：{result.get('message', '')}",
                                )
                            except Exception as e:
                                logger.warning(
                                    f"回写 sync_records 状态失败 "
                                    f"sync_record_id={sync_record_id}: {e}"
                                )
                        continue
                    database_manager.increment_pending_sync_attempts(
                        record_id, result.get("message", "")
                    )
                    # 超过最大重试次数则放弃
                    attempts = int(record.get("attempts", 0)) + 1
                    if attempts >= max_attempts:
                        database_manager.mark_pending_sync_abandoned(
                            record_id,
                            reason=f"exceeded max attempts ({max_attempts})",
                        )
                        # 回写 sync_records：queued → error（补发放弃）
                        if sync_record_id:
                            try:
                                database_manager.update_sync_record_status(
                                    sync_record_id,
                                    "error",
                                    f"补发放弃：超过最大重试次数 "
                                    f"({max_attempts})，最后错误："
                                    f"{result.get('message', '')}",
                                )
                            except Exception as e:
                                logger.warning(
                                    f"回写 sync_records 状态失败 "
                                    f"sync_record_id={sync_record_id}: {e}"
                                )

        return {
            "total": total,
            "success": success,
            "failed": failed,
            "still_unreachable": still_unreachable,
        }

    def _iter_batch(self, records: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        """逐条产出补发记录，期间持有批次上下文（[batch:...] 与 batch_id 落库）。

        生成器形式：循环体无需整体缩进，break/提前退出时生成器关闭，
        finally 自动复位批次上下文。
        """
        with batch_log_context(new_batch_id()):
            yield from records

    def _load_custom_mappings(self) -> dict[str, str]:
        """从外部JSON文件读取自定义映射配置"""
        return mapping_service.load_custom_mappings()


# 全局同步服务实例（懒加载：首次访问 sync_service 时才创建实例与线程池）
_sync_service: SyncService | None = None


def get_sync_service() -> SyncService:
    """获取全局同步服务单例（惰性创建）。"""
    global _sync_service
    if _sync_service is None:
        _sync_service = SyncService()
    return _sync_service


def set_sync_service(instance: SyncService) -> None:
    """替换同步服务实例（测试/DI 注入）。"""
    global _sync_service
    _sync_service = instance


def reset_sync_service() -> None:
    """复位同步服务单例，下次访问时重建。"""
    global _sync_service
    _sync_service = None


def __getattr__(name: str) -> Any:
    """模块级懒加载，避免 import 时即创建 ThreadPoolExecutor。"""
    if name == "sync_service":
        return get_sync_service()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

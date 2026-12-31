"""同步编排器

统一编排：请求处理 → 匹配 → 集数解析 → 标记 → 持久化。

剥离原 sync_service._find_matching_subject / _sync_custom_item_body 的耦合：
- DB 写入、通知、调度器触发统一收口到本编排器
- trace→DB 的 finish+to_dict+log 样板统一收口到 _persist_sync_record
- 匹配阶段由 MatchPipeline 编排（matching/pipeline.py）；集数解析 / 跨季回退 /
  标记 / 结果结算由 SyncPipeline（本文件 _run_execution_pipeline 装配）编排，
  step 实现见 steps/ 子包。episode_resolve / cross_season / sync_action / result
  每步的进出数据与耗时由 SyncPipeline._record_trace 统一记录，final_* 由
  ResultStep 统一结算（跨季改选覆写也在其中），编排器只负责终态分支与副作用
  （通知 / 收藏归档 / 持久化）。
- bgm 对象生命周期：编排器创建并注入匹配管道（只读），标记阶段用完整实例（写）
"""

from __future__ import annotations

import traceback
import uuid
from typing import TYPE_CHECKING, Any

from ...core.config import to_bool
from ...core.logging import get_sync_run_id, logger, sync_log_context
from ...models.sync import CustomItem, SyncResponse
from ...utils.bangumi_constants import SUBJECT_TYPE_REAL
from ...utils.region_detector import (
    detect_subject_regions,
    evaluate_region_filter,
    format_region_names,
    project_subject_for_region,
)
from ..matching.contracts import STATUS_ERROR, STATUS_MISS
from .context import ExecutionContext
from .errors import PendingCandidateContractError, PendingCandidatePersistError
from .match_trace import MatchTrace
from .retry import MARK_QUEUED

if TYPE_CHECKING:
    from . import SyncService

# 匹配增强入队决策策略参数（配置类参数，禁止默认值兜底，调用处显式传入）
MATCH_ASSIST_REUSE_WINDOW_DAYS = 30  # rejected 候选复用窗口（天）
MATCH_ASSIST_MAX_TOTAL_ATTEMPTS = 10  # 同键累计失败上限（达上限不再新建 run）


class SyncOrchestrator:
    """同步编排器：请求处理 → 匹配 → 集数解析 → 标记 → 持久化"""

    def __init__(self, sync_service: SyncService) -> None:
        self._sync = sync_service

    # ------------------------------------------------------------------
    # 入口（保留原 sync_custom_item 的 run_id 上下文管理）
    # ------------------------------------------------------------------

    def sync_custom_item(
        self, item: CustomItem, source: str = "custom"
    ) -> SyncResponse:
        """同步自定义项目（编排器入口）"""
        existing_run_id = get_sync_run_id()
        if existing_run_id:
            return self._sync_impl(item, source)
        inline_id = self._sync._allocate_inline_run_id()
        with sync_log_context(inline_id):
            return self._sync_impl(item, source)

    def _sync_impl(self, item: CustomItem, source: str = "custom") -> SyncResponse:
        actual_source = item.source if item.source else source
        status_holder: list[str] = ["error"]
        try:
            logger.info(
                f"同步开始: {item.title} S{item.season:02d}E{item.episode:02d} ({actual_source})"
            )
            return self._body(item, source, actual_source, status_holder)
        finally:
            logger.info(f"同步结束: status={status_holder[0]}")

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------

    def _body(
        self,
        item: CustomItem,
        source: str,
        actual_source: str,
        status_holder: list[str],
    ) -> SyncResponse:
        try:
            trace: MatchTrace | None = None
            sync_action = (item.sync_action or "").strip().lower()

            # 1. mark_watching 短路径：movie / real_action 走剧场版标记
            if sync_action == "mark_watching":
                if item.media_type in ("movie", "real_action"):
                    result = self._sync.sync_movie_watching(item, source)
                    status_holder[0] = result.status
                    return result
                result = SyncResponse(
                    status="ignored",
                    message="仅支持剧场版标记在看",
                )
                status_holder[0] = result.status
                return result

            logger.info(f"接收到同步请求：{item}")
            from . import notification_service

            notification_service.notify("request_received", item, actual_source)

            # 2. 参数校验
            validation_error = self._sync._normalize_custom_item_params(
                item, actual_source
            )
            if validation_error is not None:
                status_holder[0] = validation_error.status
                return validation_error

            # 2.5 入口幂等：窗口内已成功同步过的同一集直接短路。
            # 放在参数校验之后（此时 title/season/episode 已归一化），
            # 匹配之前（避免重复跑完整管线与标记请求）。
            idempotent_response = self._sync._check_idempotent_skip(item, actual_source)
            if idempotent_response is not None:
                status_holder[0] = idempotent_response.status
                return idempotent_response

            # 2.8 一次性免解密解析该用户下全部启用账号的同步偏好
            user_prefs = self._sync._resolve_user_sync_preferences(item.user_name)

            # 3-6. 匹配（构建 trace + receive step + API 不可达短路 + 管道 + 失败处理）
            matched_subject_info: dict[str, Any] = {}
            subject_id, is_season_matched_id, error_response, trace = (
                self._match_subject(
                    item,
                    actual_source,
                    enable_real_action=user_prefs.any_enable_real_action,
                    subject_info_out=matched_subject_info,
                )
            )
            if error_response is not None:
                status_holder[0] = error_response.status
                return error_response

            # _match_subject 契约：失败/不可达时返回非空 error_response；
            # 能走到此处即匹配成功，subject_id 必为真值（此处仅做类型收窄）。
            assert subject_id is not None, "匹配成功但 subject_id 为空"

            # 7. bgm 实例校验（匹配成功但 bgm 缺失，标记阶段无法继续）
            bgm = self._sync._get_bangumi_api_for_user(item.user_name)
            if not bgm:
                logger.error(f"无法为用户 {item.user_name} 创建bangumi API实例")
                status_holder[0] = "error"
                return SyncResponse(status="error", message="bangumi配置错误")

            # 7.5 制作地区过滤与按账号偏好路由（无过滤且无三次元差异时直接跳过）
            eligible_targets, skipped_outcomes, filter_summary = (
                self._evaluate_subject_targets(
                    item,
                    subject_id,
                    trace,
                    user_prefs,
                    matched_subject_info or None,
                    bgm,
                )
            )
            if filter_summary.get("filter_applied") and not eligible_targets:
                return self._handle_filtered_ignored(
                    item,
                    actual_source,
                    trace,
                    subject_id,
                    skipped_outcomes,
                    filter_summary,
                    status_holder,
                )

            lead_section: str | None = None
            lead_bgm = bgm
            lead_prefs = None
            if eligible_targets:
                lead_section, lead_bgm, lead_prefs = eligible_targets[0]
            elif user_prefs.per_section:
                if len(user_prefs.per_section) == 1:
                    lead_prefs = next(iter(user_prefs.per_section.values()))
                else:
                    try:
                        primary_sec = self._sync._resolve_bangumi_section_for_user(
                            item.user_name
                        )
                        lead_prefs = user_prefs.per_section.get(primary_sec)
                    except Exception:
                        lead_prefs = None
            if lead_prefs is not None and not getattr(lead_prefs, "overrides", None):
                lead_prefs = None

            # 8. 匹配歧义通知（trace.is_ambiguous 由 APISearchStep 设置，编排器据此发通知）
            self._sync._maybe_notify_match_ambiguous(trace, item, actual_source)

            # 9. 集数解析 → 跨季回退 → 标记 → 结果结算（执行阶段管线）
            exec_ctx = self._run_execution_pipeline(
                lead_bgm, item, actual_source, subject_id, is_season_matched_id, trace
            )

            # 10. 终态分支（error / miss 短路；queued / success 继续收尾）
            terminal = exec_ctx.terminal
            if terminal is not None:
                stage, outcome = terminal
                if stage == "episode_resolve" and outcome.status == STATUS_ERROR:
                    # 认证失败等：走统一异常处理（保持原 raise 语义）
                    err = ValueError(
                        (outcome.error_detail or {}).get("message", outcome.reason)
                    )
                    return self._handle_sync_exception(
                        item, actual_source, trace, err, status_holder
                    )
                if stage == "cross_season" and outcome.status == STATUS_MISS:
                    # 集数不存在：不发 bangumi_id_found（旧实现 resolve 成功后
                    # 才通知，避免"已找到"与失败通知的矛盾序列）
                    #
                    # 显式映射下这一步是「按配置不回退改选」导致的失败，病因是
                    # 映射本身（条目/集数/偏移写错），而不是「集数过多」。把
                    # step 给出的具体原因透传给用户，否则只会看到笼统的
                    # 「不存在或集数过多」，无从下手排查自己的映射。
                    outputs = outcome.outputs or {}
                    detail = (
                        str(outputs.get("error", "") or "")
                        if outputs.get("mapping_explicit_no_reselect")
                        else ""
                    )
                    return self._handle_episode_not_found(
                        item,
                        actual_source,
                        trace,
                        subject_id,
                        status_holder,
                        detail=detail,
                    )
                if stage == "sync_action" and outcome.status == STATUS_ERROR:
                    status_holder[0] = "error"
                    return SyncResponse(
                        status="error",
                        message=(outcome.error_detail or {}).get(
                            "message", outcome.reason
                        ),
                    )

            # 11. bangumi_id_found 通知：使用解析后的正确季度 ID（cross_season
            #     改选后 current_outputs 的 subject_id 可能是跨季条目，subject_id
            #     仅为匹配阶段结果）。取值来源：结果链（SyncPipeline 统一回填）。
            bgm_se_id = str(exec_ctx.current_outputs.get("subject_id") or subject_id)
            bgm_ep_id = str(exec_ctx.current_outputs.get("episode_id") or "")
            bgm_title = exec_ctx.current_outputs.get(
                "bgm_title"
            ) or self._fetch_bgm_title(lead_bgm, str(bgm_se_id))
            notification_service.notify(
                "bangumi_id_found",
                item,
                actual_source,
                subject_id=bgm_se_id,
                bgm_title=bgm_title,
            )

            logger.debug(
                f"bgm: 查询到 {bgm_title or item.title} (https://bgm.tv/subject/{bgm_se_id}) "
                f"S{item.season:02d}E{item.episode:02d} (https://bgm.tv/ep/{bgm_ep_id})"
            )

            # 12. API 不可达已入队：queued 收尾（无 result step）
            mark_status = exec_ctx.current_outputs.get("mark_status")
            if mark_status == MARK_QUEUED:
                return self._handle_queued(
                    item,
                    actual_source,
                    bgm_se_id,
                    bgm_ep_id,
                    bgm_title,
                    trace,
                    status_holder,
                )

            # 成功路径的 mark_status 由 ResultStep 结算（缺失会抛错），
            # queued(-1) 已在上方 return；此处仅做类型收窄。
            assert mark_status is not None, (
                "成功路径缺少通过 ResultStep 结算的 mark_status"
            )

            # 13. 其余 Bangumi 账号补标记（同一媒体服务器用户名绑定多个账号）
            # 剧场版正片无单集：走「在看」补标，与首选账号语义一致 ——
            # 按空 ep_id 点单集在其余账号上必然失败。
            filter_applied = bool(filter_summary.get("filter_applied"))
            if bgm_ep_id:
                if filter_applied:
                    other_results = self._sync._mark_episode_for_other_accounts(
                        item,
                        lead_bgm,
                        bgm_se_id,
                        bgm_ep_id,
                        bgm_title,
                        target_accounts=eligible_targets[1:],
                    )
                else:
                    other_results = self._sync._mark_episode_for_other_accounts(
                        item, lead_bgm, bgm_se_id, bgm_ep_id, bgm_title
                    )
            else:
                if filter_applied:
                    other_results = self._sync._mark_movie_watching_for_other_accounts(
                        item,
                        lead_bgm,
                        bgm_se_id,
                        target_accounts=eligible_targets[1:],
                    )
                else:
                    other_results = self._sync._mark_movie_watching_for_other_accounts(
                        item, lead_bgm, bgm_se_id
                    )
            # 无单集（剧场版正片）时 mark_status 是「在看」语义，文案随之切换
            primary_msg = (
                self._sync._format_mark_status_message(mark_status)
                if bgm_ep_id
                else self._sync._format_watching_status_message(mark_status)
            )
            if filter_applied or skipped_outcomes:
                account_outcomes = self._sync._build_account_outcomes(
                    item,
                    lead_bgm,
                    other_results,
                    "success",
                    primary_msg,
                    primary_mark_status=mark_status,
                    lead_section=lead_section,
                    extra_outcomes=skipped_outcomes,
                    section_order=filter_summary.get("section_order"),
                )
            else:
                account_outcomes = self._sync._build_account_outcomes(
                    item,
                    lead_bgm,
                    other_results,
                    "success",
                    primary_msg,
                    primary_mark_status=mark_status,
                )

            # 14. 标记成功收尾：通知 + 收藏归档 + 持久化
            return self._finalize_success(
                item,
                actual_source,
                lead_bgm,
                bgm_se_id,
                bgm_ep_id,
                bgm_title,
                mark_status,
                exec_ctx.current_outputs.get("message", ""),
                trace,
                status_holder,
                account_results=account_outcomes,
                lead_prefs=lead_prefs,
            )
        except Exception as e:
            logger.error(f"自定义同步处理出错: {e}")
            return self._handle_sync_exception(
                item, actual_source, trace, e, status_holder
            )

    # ------------------------------------------------------------------
    # 匹配阶段（供 _body 和 sync_movie_watching 复用）
    # ------------------------------------------------------------------

    def _match_subject(
        self,
        item: CustomItem,
        actual_source: str,
        *,
        is_movie_watching: bool = False,
        enable_real_action: bool | None = None,
        subject_info_out: dict[str, Any] | None = None,
    ) -> tuple[str | None, bool, SyncResponse | None, MatchTrace]:
        """运行匹配管道并处理失败。

        返回 (subject_id, is_season_matched_id, error_response, trace)：
        - 成功：(id, flag, None, trace)
        - 失败：(None, False, 应立即返回的 SyncResponse, trace)
        - API 不可达：(None, False, SyncResponse(queued), trace)

        trace 始终非 None，包含匹配过程。
        """
        # 构建匹配追踪 + receive step
        trace = MatchTrace(
            request_title=item.title,
            request_ori_title=item.ori_title or "",
            request_season=item.season,
            request_episode=item.episode,
            request_media_type=item.media_type,
            request_release_date=item.release_date or "",
            request_sync_action=(item.sync_action or "").strip(),
            request_user_name=item.user_name,
            request_platform_hint=item.source or actual_source,
        )
        self._record_receive_step(trace, item, actual_source)

        # API 不可达短路（补发模式开启时先入待同步队列，待恢复后重新匹配补发）
        bgm = self._sync._get_bangumi_api_for_user(item.user_name)
        unreachable_resp = self._check_api_unreachable(
            item,
            actual_source,
            bgm,
            trace,
            is_movie_watching=is_movie_watching,
        )
        if unreachable_resp is not None:
            return None, False, unreachable_resp, trace

        # 运行匹配管道（Normalize → CustomMapping → BangumiData → APISearch）
        subject_id, is_season_matched_id, subject_find_error = (
            self._sync._find_subject_id(
                item,
                trace=trace,
                enable_real_action=enable_real_action,
                subject_info_out=subject_info_out,
            )
        )

        if subject_id:
            return subject_id, is_season_matched_id, None, trace

        # 匹配失败处理
        dummy_holder: list[str] = ["error"]
        error_resp = self._handle_match_failure(
            item, actual_source, trace, subject_find_error, dummy_holder
        )
        return None, False, error_resp, trace

    # ------------------------------------------------------------------
    # receive step 记录
    # ------------------------------------------------------------------

    @staticmethod
    def _record_receive_step(
        trace: MatchTrace, item: CustomItem, actual_source: str
    ) -> None:
        receive_step = trace.start_step("receive")
        receive_step.status = "hit"
        receive_step.reason = (
            f"{actual_source} 推送：{item.title} S{item.season:02d}E{item.episode:02d}"
        )
        receive_step.processed_payload = {
            "source": item.source or actual_source,
            "user_name": item.user_name,
            "title": item.title,
            "ori_title": item.ori_title,
            "season": item.season,
            "episode": item.episode,
            "media_type": item.media_type,
            "release_date": item.release_date,
            "sync_action": item.sync_action or "",
        }
        receive_step.raw_payload = item.raw_payload

    # ------------------------------------------------------------------
    # API 不可达短路
    # ------------------------------------------------------------------

    def _check_api_unreachable(
        self,
        item: CustomItem,
        actual_source: str,
        bgm: Any,
        trace: MatchTrace,
        *,
        is_movie_watching: bool = False,
    ) -> SyncResponse | None:
        """API 不可达（TTL 内）时暂存到待同步队列，等待补发调度器恢复后重新匹配补发。

        仅补发模式（bangumi-replay enabled）开启时生效，关闭时保持原行为。
        相比直接返回 ignored 丢弃，入队可避免 Webhook 推送源（Emby/Plex/Jellyfin）
        在熔断窗口内永久漏集。
        """
        from . import is_replay_enabled, notification_service

        if not (is_replay_enabled() and bgm and bgm.is_api_unreachable()):
            return None

        ep_label = (
            f" S{item.season:02d}E{item.episode:02d}"
            if item.media_type not in ("movie", "real_action")
            else ""
        )
        queued_message = (
            f"Bangumi API 不可达，已入待同步队列（待恢复后匹配补发）："
            f"{item.title}{ep_label}"
        )
        logger.warning(queued_message)

        trace.final_action = "queued"
        trace.final_status = "queued"
        trace.final_message = "API 不可达，已入待同步队列（待恢复后匹配补发）"
        trace.finish()

        queued_record_id = self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="queued",
            subject_id=None,
            episode_id=None,
            message=queued_message,
        )

        queue_payload = item.model_dump()
        if not queue_payload.get("source"):
            queue_payload["source"] = actual_source
        if is_movie_watching and not (queue_payload.get("sync_action") or "").strip():
            queue_payload["sync_action"] = "mark_watching"

        self._sync._enqueue_pending_sync(
            subject_id="",
            ep_id=None,
            reason="api_unreachable_unmatched",
            last_error="Bangumi API 不可达，等待恢复后匹配补发",
            payload=queue_payload,
            sync_record_id=queued_record_id,
        )

        try:
            notification_service.notify(
                "sync_queued",
                item,
                actual_source,
                subject_id="",
                episode_id="",
                bgm_title="",
            )
        except Exception:
            pass

        return SyncResponse(
            status="queued",
            message=queued_message,
            data={
                "title": item.title,
                "season": item.season,
                "episode": item.episode,
                "subject_id": "",
                "episode_id": "",
            },
        )

    # ------------------------------------------------------------------
    # 匹配失败处理（原 _find_matching_subject L1014-1071）
    # ------------------------------------------------------------------

    @staticmethod
    def _record_terminal_result_step(
        trace: MatchTrace,
        item: CustomItem,
        *,
        reason: str,
        message: str,
        subject_id: str = "",
        only_if_missing: bool = False,
        final_message: str | None = None,
    ) -> None:
        """补一个终态 result step（匹配/集数失败时 SyncPipeline 从未启动，故手工补）

        为什么需要补：``result`` step 由处理成功路径的 ``ResultStep`` 产出，
        但匹配失败（管线未启动）与集数失败（管线在 result 之前终止）时都不存在，
        而前端详情页依赖 result 的 ``processed_payload`` 展示失败原因。

        Args:
            reason: 写入 step.reason（详情页摘要行）
            message: 面向用户的消息（写入 processed_payload.message）
            subject_id: 已确定的条目 ID（匹配失败时为空）
            only_if_missing: True 时仅在 trace 末尾尚无 result step 时补
                （匹配失败路径可能已由其他分支补过，避免重复）
            final_message: 写入 trace.final_message；默认与 ``message`` 相同。
                匹配失败路径历史上用较短文案（"未找到匹配的番剧"）而 payload
                用完整文案，故保留独立参数以免改变既有行为。
        """
        if only_if_missing and trace.steps and trace.steps[-1].stage == "result":
            return
        result_step = trace.start_step("result")
        result_step.status = "miss"
        if subject_id:
            result_step.subject_id = str(subject_id)
        result_step.reason = reason
        result_step.processed_payload = {
            "status": "error",
            "episode": f"S{item.season:02d}E{item.episode:02d}",
            "subject_id": str(subject_id) if subject_id else "",
            "episode_id": "",
            "subject_url": f"https://bgm.tv/subject/{subject_id}" if subject_id else "",
            "episode_url": "",
            "bgm_title": "",
            "message": message,
        }
        trace.final_status = "error"
        trace.final_message = message if final_message is None else final_message

    def _handle_match_failure(
        self,
        item: CustomItem,
        actual_source: str,
        trace: MatchTrace,
        subject_find_error: str,
        status_holder: list[str],
    ) -> SyncResponse:
        """统一处理匹配失败：补 result step → 写 DB → 发通知 → 沉淀候选"""
        # 补 result step 供前端展示（_find_subject_id 已 finish trace，但未追加 result step）
        self._record_terminal_result_step(
            trace,
            item,
            reason=f"同步失败：未找到匹配的番剧 · {subject_find_error or '无候选'}",
            message=self._sync._format_subject_not_found_message(
                item, subject_find_error
            ),
            only_if_missing=True,
            final_message="未找到匹配的番剧",
        )

        # ===== 匹配增强接入：开关开 + LLM 可用时提交 AI 评估任务 =====
        # 顺序契约：入队决策前移到 trace 写入之前，trace 记录的 run_id 必须等于
        # 实际承担本次评估的 run（新建 or 复用在途/历史 run）。
        # 幂等：同一 trace 已含 llm_assist step（异常重入）则跳过整个增强。
        assist_configured = self._match_assist_enabled()
        assist_enabled = assist_configured and not any(
            s.stage == "llm_assist" for s in trace.steps
        )

        actual_run_id: str | None = None
        decision = ""
        if assist_enabled:
            from ..matching.identity import build_match_business_key
            from . import database_manager

            business_key = build_match_business_key(
                user_name=item.user_name,
                title=item.title,
                season=item.season,
            )
            new_run_id = str(uuid.uuid4())
            try:
                # 决策策略参数显式传入（配置类参数，禁止默认值兜底）；
                # reuse_*/in_flight 仅刷新关联与主指针，不重跑 LLM、不重写候选展示。
                result = database_manager.agent_runs.enqueue_match_run(
                    run_id=new_run_id,
                    business_key=business_key,
                    sync_record_id=None,
                    reuse_window_days=MATCH_ASSIST_REUSE_WINDOW_DAYS,
                    max_total_attempts=MATCH_ASSIST_MAX_TOTAL_ATTEMPTS,
                    accepted_mapping_valid=self._accepted_mapping_valid(item),
                )
                decision = result.get("decision", "")
                actual_run_id = result.get("run_id", new_run_id)
                logger.info(
                    f"匹配增强任务入队: decision={decision}, run_id={actual_run_id}, "
                    f"business_key={business_key}"
                )
            except Exception as e:
                # 降级：入队失败不阻塞主匹配流程，trace 仍记录失败决策便于排查
                decision = "enqueue_failed"
                actual_run_id = new_run_id
                logger.warning(f"匹配增强任务入队失败（不影响主流程）: {e}")
            llm_step = trace.start_step("llm_assist")
            llm_step.status = "pending"
            # reason 与 decision 语义保持一致：降级（enqueue_failed）时不得谎报已提交
            llm_step.reason = (
                "评估任务入队失败" if decision == "enqueue_failed" else "已提交 AI 评估"
            )
            llm_step.processed_payload = {
                "run_id": actual_run_id,
                "decision": decision,
            }

        # llm_assist step 已在 finish 前挂入；to_dict 与 finish 会自动收尾当前 step
        trace.finish()

        not_found_message = (
            "未找到匹配的番剧（已启用 AI 匹配评估，稍后可在「待确认」页查看建议）"
            if assist_configured
            else "未找到匹配的番剧"
        )

        sync_record_id = self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="error",
            subject_id=None,
            episode_id=None,
            message=self._sync._format_subject_not_found_message(
                item, subject_find_error
            ),
        )

        # persist 后关联落库：created 为回填主指针，in_flight/复用为刷新主指针
        if (
            assist_enabled
            and decision != "enqueue_failed"
            and actual_run_id
            and sync_record_id is not None
        ):
            self._link_run_sync_record(actual_run_id, sync_record_id, decision)

        from . import notification_service

        notification_service.notify(
            "anime_not_found",
            item,
            actual_source,
            in_app_ref_id=sync_record_id,
            error_message=not_found_message,
        )
        # 匹配失败且有候选时，沉淀到 pending_candidates 供用户手动确认。
        # decision 来自 enqueue_match_run：只有 created/enqueue_failed 允许写；
        # 其他决策说明同一业务键已有 run/候选，写入会覆盖 AI 建议。
        try:
            self._sync._sediment_pending_candidate(
                item,
                actual_source,
                trace,
                sync_record_id=sync_record_id,
                decision=decision,
            )
        except PendingCandidateContractError as e:
            logger.error(f"跳过候选沉淀（契约校验）: {e}")
        except PendingCandidatePersistError as e:
            logger.error(f"候选沉淀失败: {e}")
            not_found_message = "未找到匹配的番剧，且候选保存失败，请查看日志"
        status_holder[0] = "error"
        return SyncResponse(status="error", message=not_found_message)

    # ------------------------------------------------------------------
    # 匹配增强接入辅助：开关/配置判定 + 任务去重落库
    # ------------------------------------------------------------------

    def _match_assist_enabled(self) -> bool:
        """判定是否启用 LLM 匹配增强。

        开关关或 LLM 配置（api_key）缺失时返回 False 并给出说明日志，
        原失败逻辑不受影响。
        """
        try:
            from . import config_manager

            # 统一走 config_manager.get_sync_llm_match_config()，与保存校验、
            # 调度器读取同一口径；非 dict（如测试 mock）按未启用处理。
            cfg = config_manager.get_sync_llm_match_config()
            raw = cfg.get("llm_match_assist", False) if isinstance(cfg, dict) else False
            enabled = to_bool(raw)
            if not enabled:
                return False
            llm_cfg = config_manager.get_llm_config() or {}
            api_key = llm_cfg.get("api_key", "")
        except Exception as e:
            logger.warning(f"读取匹配增强配置失败（按未启用处理）: {e}")
            return False
        if not api_key:
            logger.info("LLM 配置缺失，匹配增强已禁用")
            return False
        return True

    def _link_run_sync_record(
        self, run_id: str, sync_record_id: int, decision: str
    ) -> None:
        """persist 后回填 run↔sync_record 关联与调度主指针（失败不阻塞主流程）。

        - created：run 入库时无 sync_record_id，此处回填主指针
        - in_flight / reuse_*：刷新主指针，并补一条关联（多对一，幂等）
        """
        from . import database_manager

        try:
            database_manager.agent_runs.add_run_sync_record_link(
                run_id, sync_record_id, decision
            )
            database_manager.agent_runs.update_run_sync_record_id(
                run_id, sync_record_id
            )
        except Exception as e:
            logger.warning(f"写入 run↔sync_record 关联失败（不影响主流程）: {e}")

    def _accepted_mapping_valid(self, item: CustomItem) -> bool:
        """校验 accepted（候选已确认）的映射是否仍有效（能查到 subject_id）。

        accepted 候选复用判定用：映射有效 → 复用历史成功结果（不限时间）；
        已被删除 → 重新评估。查询异常返回 False（重新评估更安全）并记录告警。
        """
        try:
            from ..mapping_service import mapping_service

            subject_id, _, _ = mapping_service.find_mapping(
                item.title, item.ori_title or "", int(item.season)
            )
            return bool(subject_id)
        except Exception as e:
            logger.warning(
                f"校验 accepted 映射有效性失败（按无效处理，将重新评估）: {e}"
            )
            return False

    # ------------------------------------------------------------------
    # 执行阶段管线（episode_resolve → cross_season → sync_action → result）
    # ------------------------------------------------------------------

    def _run_execution_pipeline(
        self,
        bgm: Any,
        item: CustomItem,
        actual_source: str,
        subject_id: str,
        is_season_matched_id: bool,
        trace: MatchTrace,
    ) -> ExecutionContext:
        """装配并运行执行阶段管线，返回携带终态信息的 ExecutionContext

        terminal = (stage, outcome)：提前终止（error / miss / queued）。
        None 表示全部 step 执行完（含 result step）。
        """
        from .pipeline import SyncPipeline
        from .steps import (
            CrossSeasonStep,
            EpisodeResolveStep,
            ResultStep,
            SyncActionStep,
        )

        exec_ctx = ExecutionContext(
            item=item,
            bgm=bgm,
            trace=trace,
            service=self._sync,
            actual_source=actual_source,
            subject_id=subject_id,
            is_season_matched_id=is_season_matched_id,
            mapping_is_explicit=trace.mapping_is_explicit,
            mapping_target_episode=trace.mapping_target_episode,
        )
        pipeline = SyncPipeline(
            [
                EpisodeResolveStep(),
                CrossSeasonStep(),
                SyncActionStep(),
                ResultStep(),
            ]
        )
        exec_ctx.terminal = pipeline.run(exec_ctx)
        return exec_ctx

    @staticmethod
    def _fetch_bgm_title(bgm: Any, bgm_se_id: str) -> str:
        """获取条目标题（queued 分支 ResultStep 未执行时由编排器补取）"""
        try:
            subject_info = bgm.get_subject(bgm_se_id)
            if subject_info:
                return subject_info.get("name_cn") or subject_info.get("name") or ""
        except Exception as e:
            # 自定义 Logger.debug 不支持 exc_info（传了会 TypeError），
            # 故将异常信息并入 message，保持可排查性。
            logger.debug(f"获取条目标题失败: {bgm_se_id} ({type(e).__name__}: {e})")
        return ""

    # ------------------------------------------------------------------
    # 集数未找到处理（原 L1508-1559）
    # ------------------------------------------------------------------

    def _handle_episode_not_found(
        self,
        item: CustomItem,
        actual_source: str,
        trace: MatchTrace,
        subject_id: str,
        status_holder: list[str],
        detail: str = "",
    ) -> SyncResponse:
        """集数解析失败：写 error 记录 + 发 episode_not_found 通知

        ``detail`` 非空时（显式映射的集数对不上）作为更具体的病因替换默认文案。
        """
        message = detail or "未找到对应的剧集（不存在或集数过多）"
        self._record_terminal_result_step(
            trace,
            item,
            reason=f"同步失败：{message} · https://bgm.tv/subject/{subject_id}",
            message=message,
            subject_id=str(subject_id),
        )
        trace.finish()

        record_id = self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="error",
            subject_id=str(subject_id),
            episode_id=None,
            message=message,
        )

        from . import notification_service

        notification_service.notify(
            "episode_not_found",
            item,
            actual_source,
            in_app_ref_id=record_id,
            subject_id=subject_id,
            error_message=detail or "不存在或集数过多",
        )
        status_holder[0] = "error"
        return SyncResponse(status="error", message=message)

    # ------------------------------------------------------------------
    # 条目级过滤（制作地区 + 多账号偏好路由）
    # ------------------------------------------------------------------

    def _evaluate_subject_targets(
        self,
        item: CustomItem,
        subject_id: str,
        trace: MatchTrace,
        user_prefs: Any,
        matched_subject_info: dict[str, Any] | None,
        primary_bgm: Any,
        *,
        is_movie_watching: bool = False,
    ) -> tuple[list[tuple[str, Any, Any]], list[dict[str, Any]], dict[str, Any]]:
        """按账号逐个评估三次元、剧场版在看开关与制作地区过滤。

        无地区过滤且各账号三次元/在看开关无差异时直接走快路径，不做地区识别或额外查询。
        """
        needs_movie_start_filter = bool(
            is_movie_watching
            and user_prefs.per_section
            and any(
                not p.movie_playback_start_mark_watching
                for p in user_prefs.per_section.values()
            )
        )
        if not user_prefs.needs_subject_filter and not needs_movie_start_filter:
            return [], [], {"filter_applied": False}

        from . import database_manager

        targets: list[tuple[str, Any]] = []
        try:
            raw_targets = self._sync._get_bangumi_account_targets_for_user(
                item.user_name
            )
            if isinstance(raw_targets, list):
                targets = raw_targets
        except Exception as e:
            logger.warning(f"获取用户目标账号列表失败，回退主账号: {e}")

        if not targets:
            targets = [("", primary_bgm)]

        target_prefs: list[tuple[str, Any, Any]] = []
        for section, api in targets:
            prefs = user_prefs.per_section.get(section, user_prefs.global_prefs)
            target_prefs.append((section, api, prefs))

        is_custom_mapping = trace.final_match_method == "custom_mapping"
        need_region = (
            any(bool(p.allowed_regions) for _, _, p in target_prefs)
            and not is_custom_mapping
        )
        need_type = any(
            (not p.enable_real_action)
            and (
                user_prefs.any_enable_real_action or "enable_real_action" in p.overrides
            )
            for _, _, p in target_prefs
        )

        # 若只需在看开关过滤，直接完成分发，不查地区或条目详情
        subject_info = (
            dict(matched_subject_info) if isinstance(matched_subject_info, dict) else {}
        )
        override_region: str | None = None
        bgm_data_lang = str(subject_info.get("bangumi_data_lang") or "").strip().lower()
        fetched_detail = False

        if need_region:
            try:
                raw_override = database_manager.get_subject_region_override(subject_id)
                if isinstance(raw_override, str) and raw_override.strip():
                    override_region = raw_override.strip().lower()
            except Exception as e:
                logger.warning(f"读取制作地区人工纠正失败: {e}")

            if not override_region and not bgm_data_lang:
                try:
                    from app.plugins.builtin.bangumi_data.data import bangumi_data

                    raw_lang = bangumi_data.get_lang_by_bangumi_id(subject_id)
                    if isinstance(raw_lang, str) and raw_lang.strip():
                        bgm_data_lang = raw_lang.strip().lower()
                except Exception as e:
                    logger.warning(f"读取 bangumi-data 语言索引失败: {e}")

        def _fetch_detail_once() -> None:
            nonlocal fetched_detail, subject_info
            if fetched_detail or primary_bgm is None:
                return
            fetched_detail = True
            try:
                detail = primary_bgm.get_subject(str(subject_id))
                if isinstance(detail, dict) and detail:
                    projected = project_subject_for_region(detail)
                    merged = dict(projected)
                    for k, v in subject_info.items():
                        if k not in merged or merged[k] in (None, "", []):
                            merged[k] = v
                    subject_info = merged
            except Exception as e:
                logger.warning(f"获取条目详情补齐地区信息失败: {subject_id} ({e})")

        detected = None
        if need_region or override_region:
            detected = detect_subject_regions(
                subject_info,
                manual_override=override_region,
                source_country=item.origin_country,
                source_language=item.origin_language,
                bangumi_data_lang=bgm_data_lang,
            )
            if (
                need_region
                and not override_region
                and detected.source == "unknown"
                and not subject_info.get("meta_tags")
                and not subject_info.get("infobox")
                and not subject_info.get("tags")
            ):
                _fetch_detail_once()
                detected = detect_subject_regions(
                    subject_info,
                    manual_override=override_region,
                    source_country=item.origin_country,
                    source_language=item.origin_language,
                    bangumi_data_lang=bgm_data_lang,
                )

        if need_type and subject_info.get("type") is None:
            _fetch_detail_once()

        subject_type = subject_info.get("type")
        is_real_subject = False
        try:
            is_real_subject = (
                subject_type is not None and int(subject_type) == SUBJECT_TYPE_REAL
            )
        except (TypeError, ValueError):
            is_real_subject = False

        bgm_title = str(
            subject_info.get("name_cn") or subject_info.get("name") or ""
        ).strip()

        eligible_targets: list[tuple[str, Any, Any]] = []
        skipped_outcomes: list[dict[str, Any]] = []
        section_order = [section for section, _, _ in target_prefs]

        for section, api, prefs in target_prefs:
            username = str(getattr(api, "username", "") or "")
            skip_reason = ""
            if is_movie_watching and not prefs.movie_playback_start_mark_watching:
                skip_reason = "当前账号已关闭剧场版播放开始标记在看，跳过同步"
            elif is_real_subject and not prefs.enable_real_action:
                skip_reason = "当前账号未开启三次元同步，跳过同步"
            elif prefs.allowed_regions:
                if detected is None:
                    detected = detect_subject_regions(
                        subject_info,
                        manual_override=override_region,
                        source_country=item.origin_country,
                        source_language=item.origin_language,
                        bangumi_data_lang=bgm_data_lang,
                    )
                decision = evaluate_region_filter(
                    prefs.allowed_regions,
                    detected,
                    custom_mapping_exempt=is_custom_mapping,
                )
                if not decision.allowed:
                    skip_reason = decision.reason

            if skip_reason:
                skipped_outcomes.append(
                    {
                        "section": section,
                        "username": username,
                        "status": "ignored",
                        "message": skip_reason,
                        "primary": False,
                    }
                )
            else:
                eligible_targets.append((section, api, prefs))

        # 汇总 trace 步骤
        detected_regions = (
            list(detected.to_dict()["regions"]) if detected and detected.regions else []
        )
        detected_region_labels = (
            format_region_names(detected_regions) if detected_regions else ""
        )
        if not eligible_targets:
            filter_reason = (
                skipped_outcomes[0]["message"]
                if skipped_outcomes
                else "全部账号已跳过同步"
            )
        elif skipped_outcomes:
            filter_reason = (
                f"已放行 {len(eligible_targets)} 个账号，"
                f"跳过 {len(skipped_outcomes)} 个账号"
            )
        elif is_custom_mapping and any(
            bool(p.allowed_regions) for _, _, p in target_prefs
        ):
            filter_reason = "命中自定义映射，豁免制作地区过滤"
        elif detected and detected.regions:
            filter_reason = f"制作地区（{detected_region_labels}）符合要求，已放行"
        elif detected is not None:
            filter_reason = "无法识别制作地区，默认放行"
        else:
            filter_reason = "条目符合账号偏好，已放行"

        sf_step = trace.start_step("subject_filter")
        sf_step.status = "hit" if eligible_targets else "skipped"
        sf_step.subject_id = str(subject_id)
        sf_step.reason = filter_reason
        sf_step.inputs = {
            "subject_id": str(subject_id),
            "subject_type": subject_type,
            "detected_regions": detected_regions,
            "detected_region_labels": detected_region_labels,
            "detection_source": detected.source if detected else "",
            "detection_evidence": list(detected.evidence) if detected else [],
            "custom_mapping_exempt": is_custom_mapping,
        }
        sf_step.outputs = {
            "eligible_count": len(eligible_targets),
            "skipped_count": len(skipped_outcomes),
            "skipped_accounts": [
                {
                    "section": o.get("section", ""),
                    "username": o.get("username", ""),
                    "reason": o.get("message", ""),
                }
                for o in skipped_outcomes
            ],
        }
        trace._finish_current_step()

        summary = {
            "filter_applied": True,
            "reason": filter_reason,
            "bgm_title": bgm_title,
            "detected_regions": detected_regions,
            "detected_region_labels": detected_region_labels,
            "detection_source": detected.source if detected else "",
            "section_order": section_order,
        }
        return eligible_targets, skipped_outcomes, summary

    def _handle_filtered_ignored(
        self,
        item: CustomItem,
        actual_source: str,
        trace: MatchTrace,
        subject_id: str,
        skipped_outcomes: list[dict[str, Any]],
        filter_summary: dict[str, Any],
        status_holder: list[str],
    ) -> SyncResponse:
        """全部账号被过滤跳过：写入 ignored 同步记录，不发通知。"""
        message = str(filter_summary.get("reason") or "条目不符合过滤条件，跳过同步")
        bgm_title = str(filter_summary.get("bgm_title") or "")
        result_step = trace.start_step("result")
        result_step.status = "skipped"
        result_step.subject_id = str(subject_id)
        result_step.reason = message
        result_step.processed_payload = {
            "status": "ignored",
            "episode": f"S{item.season:02d}E{item.episode:02d}",
            "subject_id": str(subject_id),
            "episode_id": "",
            "subject_url": f"https://bgm.tv/subject/{subject_id}",
            "episode_url": "",
            "bgm_title": bgm_title,
            "message": message,
        }
        trace._finish_current_step()
        trace.final_subject_id = str(subject_id)
        trace.final_status = "ignored"
        trace.final_action = "ignored"
        trace.final_message = message
        trace.finish()

        self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="ignored",
            subject_id=str(subject_id),
            episode_id=None,
            message=message,
            bgm_title=bgm_title,
            account_results=skipped_outcomes or None,
        )
        status_holder[0] = "ignored"
        return SyncResponse(
            status="ignored",
            message=message,
            data={
                "title": item.title,
                "bgm_title": bgm_title,
                "season": item.season,
                "episode": item.episode,
                "subject_id": str(subject_id),
                "account_results": skipped_outcomes,
            },
        )

    # ------------------------------------------------------------------
    # 标记成功收尾（ResultStep 已结算 final_*，此处只做副作用与持久化）
    # ------------------------------------------------------------------

    def _finalize_success(
        self,
        item: CustomItem,
        actual_source: str,
        bgm: Any,
        bgm_se_id: str,
        bgm_ep_id: str,
        bgm_title: str,
        mark_status: int,
        result_message: str,
        trace: MatchTrace,
        status_holder: list[str],
        account_results: list[dict] | None = None,
        lead_prefs: Any = None,
    ) -> SyncResponse:
        """标记成功：通知 + 收藏归档 + 持久化 + 组装 SyncResponse"""
        # 通知 mark_success/mark_skipped（result_message 已由 ResultStep 结算）
        self._sync._apply_sync_status(
            item,
            actual_source,
            bgm_se_id,
            bgm_ep_id,
            bgm_title,
            mark_status,
            bgm_username=str(getattr(bgm, "username", "") or ""),
        )
        # 其余账号结果可能与首选不同（已看过跳过/标记失败），逐账号发送通知
        self._sync._notify_account_outcomes(
            item, actual_source, bgm_se_id, bgm_ep_id, bgm_title, account_results
        )

        if lead_prefs is not None:
            self._sync._mark_subject_completed_if_needed(
                item, bgm, bgm_se_id, bgm_title, prefs=lead_prefs
            )
        else:
            self._sync._mark_subject_completed_if_needed(
                item, bgm, bgm_se_id, bgm_title
            )

        trace.finish()

        self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="success",
            subject_id=bgm_se_id,
            episode_id=bgm_ep_id,
            message=result_message,
            bgm_title=bgm_title,
            account_results=account_results,
        )

        result = SyncResponse(
            status="success",
            message=result_message,
            data={
                "title": item.title,
                "bgm_title": bgm_title,
                "season": item.season,
                "episode": item.episode,
                "subject_id": bgm_se_id,
                "episode_id": bgm_ep_id,
                "match_method": trace.final_match_method,
                "match_trace": trace.to_dict(),
                "match_score": trace.final_score,
                "match_platform": self._sync._extract_matched_platform(
                    trace, bgm_se_id
                ),
                "account_results": account_results,
            },
        )
        status_holder[0] = result.status
        return result

    # ------------------------------------------------------------------
    # queued 处理（原 L1605-1683）
    # ------------------------------------------------------------------

    def _handle_queued(
        self,
        item: CustomItem,
        actual_source: str,
        bgm_se_id: str,
        bgm_ep_id: str,
        bgm_title: str,
        trace: MatchTrace,
        status_holder: list[str],
    ) -> SyncResponse:
        """API 不可达已入队：记录为 queued + 发 sync_queued 通知

        sync_action step 已由 SyncPipeline 记录（hit），此处收口 final_*。
        """
        from . import notification_service

        trace.final_action = "queued"
        trace.final_status = "queued"
        trace.final_message = "API 不可达，已入待同步队列"
        trace.finish()

        queued_message = (
            f"Bangumi API 不可达，已入待同步队列："
            f"{item.title} S{item.season:02d}E{item.episode:02d} → "
            f"subject/{bgm_se_id}" + (f" · ep/{bgm_ep_id}" if bgm_ep_id else "")
        )
        queued_record_id = self._persist_sync_record(
            trace,
            item,
            actual_source,
            status="queued",
            subject_id=bgm_se_id,
            episode_id=bgm_ep_id,
            message=queued_message,
            bgm_title=bgm_title,
        )
        # 回填 sync_record_id 到 pending_sync_queue 行
        if queued_record_id:
            try:
                from . import database_manager

                database_manager.link_pending_sync_to_record(
                    user_name=item.user_name,
                    subject_id=bgm_se_id,
                    episode_id=bgm_ep_id or None,
                    source=actual_source,
                    sync_record_id=queued_record_id,
                )
            except Exception as link_err:
                logger.warning(f"回填 sync_record_id 失败（不影响入队）: {link_err}")
        try:
            notification_service.notify(
                "sync_queued",
                item,
                actual_source,
                subject_id=str(bgm_se_id),
                episode_id=str(bgm_ep_id) if bgm_ep_id else "",
                bgm_title=bgm_title,
            )
        except Exception as notify_err:
            logger.warning(f"入队通知发送失败（不影响入队）: {notify_err}")
        status_holder[0] = "queued"
        return SyncResponse(
            status="queued",
            message=queued_message,
            data={
                "title": item.title,
                "bgm_title": bgm_title,
                "season": item.season,
                "episode": item.episode,
                "subject_id": bgm_se_id,
                "episode_id": bgm_ep_id,
            },
        )

    # ------------------------------------------------------------------
    # 异常处理（原 L1778-1811）
    # ------------------------------------------------------------------

    def _handle_sync_exception(
        self,
        item: CustomItem,
        actual_source: str,
        trace: MatchTrace | None,
        e: Exception,
        status_holder: list[str],
    ) -> SyncResponse:
        """同步异常：写 error 记录 + 发 mark_failed 通知"""
        from . import database_manager, notification_service

        record_id = database_manager.log_sync_record(
            user_name=item.user_name,
            title=item.title,
            ori_title=item.ori_title or "",
            season=item.season,
            episode=item.episode,
            status="error",
            message=str(e),
            source=actual_source,
            media_type=item.media_type,
            match_method=trace.final_match_method if trace else "",
            match_score=trace.final_score if trace else None,
            match_platform=self._sync._extract_matched_platform(trace, None)
            if trace
            else "",
            match_trace=trace.to_dict() if trace else None,
        )

        notification_service.notify(
            "mark_failed",
            item,
            actual_source,
            in_app_ref_id=record_id,
            error_message=str(e),
            error_type="sync_error",
            additional_info=f"完整错误信息: {traceback.format_exc()}",
        )

        status_holder[0] = "error"
        return SyncResponse(status="error", message=f"处理失败: {str(e)}")

    # ------------------------------------------------------------------
    # 统一持久化（收口 trace→DB 的 finish+to_dict+log 样板）
    # ------------------------------------------------------------------

    def _persist_sync_record(
        self,
        trace: MatchTrace,
        item: CustomItem,
        actual_source: str,
        *,
        status: str,
        subject_id: str | None,
        episode_id: str | None,
        message: str,
        bgm_title: str = "",
        account_results: list[dict] | None = None,
    ) -> int | None:
        """统一收口 trace→DB 的 finish+to_dict+log 样板（原 5 处重复）

        trace 已由调用方 finish，此处仅负责 to_dict + log_sync_record。
        返回 sync_record_id（供通知 in_app_ref_id 与候选沉淀使用）；
        落库失败时返回 None（由调用方按可选值处理）。
        """
        from . import database_manager

        match_platform = self._sync._extract_matched_platform(trace, subject_id)
        return database_manager.log_sync_record(
            user_name=item.user_name,
            title=item.title,
            ori_title=item.ori_title or "",
            season=item.season,
            episode=item.episode,
            subject_id=subject_id,
            episode_id=episode_id,
            status=status,
            message=message,
            source=actual_source,
            media_type=item.media_type,
            bgm_title=bgm_title,
            match_method=trace.final_match_method,
            match_score=trace.final_score,
            match_platform=match_platform,
            match_trace=trace.to_dict(),
            account_results=account_results,
        )

"""Summary 生成服务 —— 编排数据库查询、LLM 调用和通知发送。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from uuid import uuid4

from app.core.config import config_manager
from app.core.database import database_manager
from app.core.logging import logger
from app.models.memory import MemoryEntry

from ..llm import ChatResponse, Message, collect, get_llm_client
from ..llm.models import StreamAggregator, StreamChunk, Usage
from ..memory.service import MemoryService
from ..notification_service import notification_service
from .models import SummaryJobConfig, SummaryRecord, SummaryResult
from .report_fields import (
    build_local_fallback_summary,
    build_report_fields,
    resolve_calendar_bounds,
)

# 内部常量 —— 用户可自定义的 prompt 结构，不暴露到 config.ini
_USER_PROMPT_TEMPLATE = (
    "{date_from} 至 {date_to} 观影记录（共 {record_count} 条）：\n\n{records}"
)

_MEMORY_SECTION = "## 历史执行上下文"

# 执行阶段（execute_job 出错时用于定位失败环节；任何阶段失败都会通知，文案按阶段区分）
_STAGE_QUERY = "query"  # 查询明细 + 注入记忆 + 构建消息
_STAGE_CHAT = "chat"  # LLM 调用
_STAGE_STORE = "store"  # 记忆写入（含消费标记）
_STAGE_NOTIFY = "notify"  # 通知投递


def _utc_to_local_date(created_at: str, tz: tzinfo | None = None) -> str | None:
    """把 agent_working_memory.created_at（SQLite datetime('now')，UTC）转成本地日期。

    ``created_at`` 形如 "YYYY-MM-DD HH:MM:SS"（按 UTC 解释）；``tz`` 为目标时区，
    None 表示系统本地时区。返回 "YYYY-MM-DD"；空值或格式非法时返回 None，
    由调用方回退 lookback_days，避免 date_from 变成非法/倒置的窗口。
    """
    if not created_at:
        return None
    try:
        dt_utc = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        # 防御分支：脏数据格式异常，记录后可观测，由调用方回退 lookback
        logger.warning(
            f"无法解析 Agent 记忆创建时间 created_at={created_at!r}，回退到 lookback_days"
        )
        return None
    return dt_utc.astimezone(tz).strftime("%Y-%m-%d")


_STAGE_FAILURE_META = {
    _STAGE_QUERY: {
        "inbox_type": "summary_job_failed",
        "inbox_title": "追番总结异常：{name}",
        "inbox_body": "执行异常，请检查任务配置（Cron 表达式、回溯天数等）是否正确",
        "summary_prefix": "追番总结任务执行异常（查询/构建阶段）",
    },
    _STAGE_CHAT: {
        "inbox_type": "summary_llm_failed",
        "inbox_title": "追番总结失败：{name}",
        "inbox_body": "LLM 调用失败，请检查 API 地址和密钥",
        "summary_prefix": "AI 追番总结生成失败（LLM 调用阶段）",
    },
    _STAGE_STORE: {
        "inbox_type": "summary_job_failed",
        "inbox_title": "追番总结异常：{name}",
        "inbox_body": "记忆写入失败，本次执行未记录，下一次将重新总结",
        "summary_prefix": "追番总结任务异常（记忆写入阶段）",
    },
}


@dataclass
class SummaryStreamResult:
    """流式试生成的终态元数据（生成器耗尽后由调用方读取）。

    纯业务 DTO：全部字段由 SummaryService 在消费事件流过程中自行收集
    （model 取事件真实值/回退配置、usage 取 usage 事件、latency 业务计时），
    任何 LLM client 侧代码都不得引用或回填本类型（client 已无
    私有状态容器协议）。
    """

    model: str = ""
    latency_ms: int = 0
    usage: Usage | None = None
    record_count: int = 0


def _configured_model() -> str:
    """当前 LLM 配置的 model（流式事件未携带真实模型名时的展示回退）。"""
    try:
        return config_manager.get_llm_config().get("model", "")
    except Exception as e:  # noqa: BLE001 - 配置不可读仅影响展示，不阻断业务
        # 防御分支：配置异常时回退空串并留日志，避免静默
        logger.warning(f"读取 LLM 配置 model 失败，回退空串: {e}")
        return ""


class SummaryService:
    """生成 AI 驱动的追番观影总结。"""

    def __init__(self):
        # 记忆统一入口（extractor/retriever 是其内部组件，业务层不直接碰 repository）
        self.memory = MemoryService(database_manager.memory)
        # 正在执行的任务名集合：进程内任务级互斥。手动 trigger 不经调度器
        # max_instances=1 限制，可能与 cron 执行或自身连点并发重叠，这里兜底。
        self._running: set[str] = set()

    @property
    def llm_client(self):
        """每次取模块级单例——LLM 配置保存会 reset_llm_client()，缓存实例会失效。"""
        return get_llm_client()

    # ------------------------------------------------------------------
    # 查询与构建（Phase 2.0.2 拆解，execute_job / generate_summary 共用）
    # ------------------------------------------------------------------

    def _query_records(
        self, job_config: SummaryJobConfig, incremental: bool = False
    ) -> tuple[list[SummaryRecord], str, str]:
        """计算日期范围并查询记录，返回 (records, date_from, date_to)。

        增量窗口（incremental=True，execute_job 使用）：记忆开启
        （memory_limit>0）且本任务存在历史记忆时，date_from = 本任务最后一条
        记忆的 created_at（UTC）转本地时区的日期（只总结上次总结点之后的增量
        记录）；无历史记忆、created_at 无法解析或 preview（generate_summary，
        incremental=False）时回退 lookback_days。
        """
        now = datetime.now()
        calendar_window = resolve_calendar_bounds(job_config.report_period, now=now)
        if calendar_window is not None:
            date_from, date_to = calendar_window
        else:
            date_to = now.strftime("%Y-%m-%d")
            date_from = (now - timedelta(days=job_config.lookback_days)).strftime(
                "%Y-%m-%d"
            )
            # 增量窗口：记忆开启 + 有历史 → 起点 = 上次总结点（created_at 日期）
            if incremental and job_config.memory_limit > 0:
                task_id = f"summary-{job_config.name}"
                last = self.memory.recent("summary", task_id, limit=1)
                if last and last[0].created_at:
                    # created_at 是 SQLite 的 UTC 时间，须转本地日期后再与本地
                    # timestamp/date_to 对齐；转换失败（None）保持 lookback 默认
                    last_date = _utc_to_local_date(last[0].created_at)
                    if last_date:
                        date_from = last_date

        # 防御：时钟回拨等异常导致记忆 created_at 落在未来时，增量起点会晚于终点；
        # 夹紧为单日窗口，避免倒置区间静默返回空结果
        if date_from > date_to:
            logger.warning(
                "增量总结时间窗口倒置（可能是时钟回拨）: "
                f"date_from={date_from} > date_to={date_to}，已收紧到 {date_to}"
            )
            date_from = date_to

        # 查询记录（仅记忆开启时携带消费标记做排除，避免无条件加重查询）
        records = database_manager.get_records_in_date_range(
            date_from=date_from,
            date_to=date_to,
            limit=job_config.max_records,
            user_name=job_config.user_name.strip() or None,
            include_consumed=(job_config.memory_limit > 0),
        )
        converted = [
            SummaryRecord(
                id=r["id"],
                timestamp=r["timestamp"],
                user_name=r["user_name"],
                title=r["title"],
                bgm_title=r.get("bgm_title") or "",
                season=r["season"],
                episode=r["episode"],
                media_type=r.get("media_type") or "episode",
                source=r["source"],
                status=r["status"],
                consumed_run_ids=r.get("consumed_run_ids") or set(),
                subject_id=str(r.get("subject_id") or ""),
                episode_id=str(r.get("episode_id") or ""),
            )
            for r in records
        ]
        return converted, date_from, date_to

    def _build_messages(
        self,
        records: list[SummaryRecord],
        system_prompt: str,
        date_from: str,
        date_to: str,
    ) -> list[Message]:
        """格式化记录并构建 system + user 两条消息。"""
        records_text = self._format_records(records)
        user_content = _USER_PROMPT_TEMPLATE.format(
            date_from=date_from,
            date_to=date_to,
            records=records_text,
            record_count=len(records),
        )
        return [
            Message(role="system", content=system_prompt),
            Message(role="user", content=user_content),
        ]

    def _build_memory_context(
        self, job_config: SummaryJobConfig, task_id: str, records: list[SummaryRecord]
    ) -> str:
        """注入文本：recent（最近 N 条摘要）+ related（同剧关联）合并去重。

        合并/去重/排序在 service 层完成（MemoryRetriever 保持通用方法）：
        recent 在前（连续性优先），related 随后（跨窗口回忆）冠 [同剧历史] 前缀；
        按 run_id 去重防双路径命中。
        """
        merged: list[tuple[MemoryEntry, bool]] = []  # (entry, is_related)
        seen: set[str] = set()

        # 1. 最近 N 条摘要（连续性）
        if job_config.memory_limit > 0:
            for e in self.memory.recent(
                "summary", task_id, limit=job_config.memory_limit
            ):
                if e.run_id not in seen:
                    seen.add(e.run_id)
                    merged.append((e, False))

        # 2. 同剧关联（跨窗口回忆；日期倒序最近 N 条，不占 memory_limit 额度）
        if job_config.related_limit > 0:
            titles = list(
                dict.fromkeys(r.bgm_title for r in records if r.bgm_title)
            )  # 去重且保序
            if titles:
                for e in self.memory.related(
                    "summary", task_id, titles, limit=job_config.related_limit
                ):
                    if e.run_id not in seen:
                        seen.add(e.run_id)
                        merged.append((e, True))

        lines = []
        for e, is_related in merged:
            # 摘要失败占位行（summary=""）不注入：它只用于承载消费标记，
            # 注入会产生裸 "- " 空条目（读取侧适配）
            if not e.summary:
                continue
            prefix = "[同剧历史] " if is_related else ""
            lines.append(f"- {prefix}{e.summary}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def _build_preview_context(
        self, job_config: SummaryJobConfig
    ) -> tuple[list[Message], int, str, str]:
        """试生成共用路径：查询记录 → 解析 system prompt → 构建消息。

        返回 ``(messages, record_count, date_from, date_to)``。聚合路径
        （``generate_summary``）与流式路径（``generate_summary_stream``）共用，
        保证两条预览路径的消息与统计口径一致。
        """
        records, date_from, date_to = self._query_records(job_config)
        system_prompt = job_config.system_prompt.strip()
        if not system_prompt:
            system_prompt = SummaryJobConfig.system_prompt
        messages = self._build_messages(records, system_prompt, date_from, date_to)
        return messages, len(records), date_from, date_to

    async def _call_llm(
        self, messages: list[Message], job_config: SummaryJobConfig
    ) -> ChatResponse:
        """流式为唯一形态：消费 ``stream_chat`` 聚合为 ``ChatResponse``。

        与 ``generate_summary_stream`` 同源（均直连 ``stream_chat``），差别只是
        此处一次性聚合；latency 由业务侧墙钟计时（client 不再回填容器）。
        ``job_name`` 经参数显式传入，保证 LLM 用量归属正确落库。
        """
        t0 = time.monotonic()
        response = await collect(
            self.llm_client.stream_chat(
                messages,
                job_name=job_config.name,
                thinking_level=job_config.thinking_level,
            )
        )
        response.latency = int((time.monotonic() - t0) * 1000)
        return response

    async def generate_summary(self, job_config: SummaryJobConfig) -> SummaryResult:
        """查询数据库，格式化记录，调用 LLM（预览用，不含记忆注入）。

        返回 :class:`SummaryResult`（summary_text、model、usage、latency_ms、
        record_count、date_from、date_to）。
        """
        messages, record_count, date_from, date_to = self._build_preview_context(
            job_config
        )

        response = await self._call_llm(messages, job_config)

        return SummaryResult(
            summary_text=response.content,
            model=response.model,
            usage=response.usage,
            latency_ms=response.latency,
            record_count=record_count,
            date_from=date_from,
            date_to=date_to,
        )

    async def generate_summary_stream(
        self,
        job_config: SummaryJobConfig,
        result: SummaryStreamResult | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """流式试生成：逐条透传 ``stream_chat`` 事件，终态元数据由业务收集。

        与 ``generate_summary`` 共用消息构造与配置解析（``_build_preview_context``），
        差别仅在底层走流式；预览语义（不含记忆注入、不写记忆、不发通知）保持一致。

        元数据来源（不依赖任何 client 私有协议）：
        - ``model``：事件 ``chunk.model`` 非空即取，全程缺失时回退配置 model；
        - ``usage``：``usage`` 事件聚合；
        - ``latency_ms``：业务侧 ``time.monotonic()`` 包住整个消费过程。

        ``result`` 传入时承载上述元数据；异常（如 ``LLMCallError``）向上透传，
        由调用方（SSE 端点）转 error 事件。
        """
        holder = result if result is not None else SummaryStreamResult()
        messages, record_count, _date_from, _date_to = self._build_preview_context(
            job_config
        )
        aggregator = StreamAggregator()
        t0 = time.monotonic()
        async for chunk in self.llm_client.stream_chat(
            messages,
            job_name=job_config.name,
            thinking_level=job_config.thinking_level,
        ):
            aggregator.feed(chunk)
            yield chunk
        # 生成器耗尽：聚合终态元数据回填到业务 DTO
        aggregated = aggregator.finalize()
        holder.model = aggregated.model or _configured_model()
        holder.usage = aggregated.usage
        holder.latency_ms = int((time.monotonic() - t0) * 1000)
        holder.record_count = record_count

    async def execute_job(self, job_config: SummaryJobConfig) -> bool:
        """完整执行入口：任务级互斥守卫 + 实际执行。

        返回值语义：``True``=本次实际执行；``False``=该任务已在执行（手动 trigger
        不经调度器 ``max_instances=1`` 限制，可能与 cron 执行或连点并发重叠）被跳过。

        守卫在检查→登记之间不含 await（单事件循环内保持原子），因此并发同任务
        只有一次能进入；被跳过的一次不查库、不调 LLM、不写记忆、不通知。
        ``CancelledError``（超时取消）不被 inner 的 ``except Exception`` 捕获，
        会直接传播到 ``finally`` 正确释放登记。
        """
        name = job_config.name
        if name in self._running:
            logger.warning(f"追番总结任务 '{name}' 正在执行中，本次触发已跳过")
            return False

        self._running.add(name)
        try:
            await self._execute_job_inner(job_config)
        finally:
            self._running.discard(name)
        return True

    async def _execute_job_inner(self, job_config: SummaryJobConfig) -> None:
        """完整执行：查询 → 注入记忆 → 调 LLM → 提取记忆 → 发送通知。

        错误处理策略：**总结过程任何阶段出错都向用户发送失败通知**，
        不静默吞掉——只是按失败阶段（_STAGE_*）区分通知类型与文案，
        方便用户定位问题环节。唯一例外：通知投递本身失败（stage=notify）
        时不再二次通知——投递层问题走通知重试/告警兜底，重发可能重复失败。
        """
        task_id = f"summary-{job_config.name}"
        stage = _STAGE_QUERY
        try:
            # 1. 查询明细（增量窗口：记忆开启时起点=上次总结点）
            records, date_from, date_to = self._query_records(
                job_config, incremental=True
            )

            # 记忆开启（memory_limit>0）时：本任务已消费记录不进 prompt（信息由摘要
            # 承继，避免重复总结、提升连贯性）；消费排除**按任务隔离**——仅当记录的
            # consumed_run_ids 与【当前任务】的 run_id 集合有交集才剔除；被其他任务
            # 消费（如年度总结被每日总结消费过的记录）仍保留，跨任务互斥解除。
            # 消费标记只标新记录（extract_and_store 用过滤后的 records 列表）
            memory_enabled = job_config.memory_limit > 0
            if memory_enabled:
                my_run_ids = self.memory.get_task_run_ids("summary", task_id)
                records = [r for r in records if not (r.consumed_run_ids & my_run_ids)]

            # 注入历史上下文：recent（memory_limit>0）与 related（related_limit>0）
            # 各自独立生效（related 不受 memory_limit 门控）；两者皆 0 时短路
            memory_context = ""
            if job_config.memory_limit > 0 or job_config.related_limit > 0:
                memory_context = self._build_memory_context(
                    job_config, task_id, records
                )

            # 历史上下文拼进 system prompt（多 system message 对 OpenAI 兼容端点不安全）
            system_prompt = job_config.system_prompt.strip()
            if not system_prompt:
                system_prompt = SummaryJobConfig.system_prompt
            if memory_context:
                system_prompt = (
                    f"{_MEMORY_SECTION}\n{memory_context}\n\n{system_prompt}"
                )
            messages = self._build_messages(records, system_prompt, date_from, date_to)

            # 2. 调 LLM 生成总结（流式唯一形态：collect(stream_chat)）
            stage = _STAGE_CHAT
            used_fallback = False
            try:
                response = await self._call_llm(messages, job_config)
            except Exception as llm_err:
                if not job_config.llm_fallback:
                    raise
                logger.warning(
                    f"追番总结任务 '{job_config.name}' LLM 调用失败，已启用本地记录降级: {llm_err}"
                )
                response = ChatResponse(
                    content=build_local_fallback_summary(
                        records, date_from, date_to, job_config.name
                    ),
                    model="local-fallback",
                )
                used_fallback = True

            if not response.content and job_config.llm_fallback:
                logger.warning(
                    f"追番总结任务 '{job_config.name}' LLM 返回空内容，已启用本地记录降级"
                )
                response = ChatResponse(
                    content=build_local_fallback_summary(
                        records, date_from, date_to, job_config.name
                    ),
                    model="local-fallback",
                )
                used_fallback = True

            # 3. 提取记忆（读写同开关：memory_limit=0 或 LLM 降级时不提取写入）
            if memory_enabled and not used_fallback:
                stage = _STAGE_STORE
                run_id = str(uuid4())  # 单次执行的唯一标识（记忆写入与消费标记共用）
                await self.memory.extract_and_store(
                    task_type="summary",
                    task_id=task_id,
                    run_id=run_id,
                    messages=messages,  # 完整上下文：缓存前缀 + 摘要来源
                    response=response,  # 响应：summary 生成 + full_text 存储
                    outcome="success",
                    tokens_used=response.usage.total_tokens if response.usage else 0,
                    record_ids=[r.id for r in records],  # 同一事务标记消费（仅新记录）
                    job_name=job_config.name,  # 摘要调用用量归属 llm_usage
                )

            # 4. 通知
            stage = _STAGE_NOTIFY
            await asyncio.to_thread(
                self._dispatch_notification,
                job_config,
                response,
                records,
                date_from,
                date_to,
            )
        except Exception as e:
            if stage == _STAGE_NOTIFY:
                # 通知投递失败：总结/记忆已成功，消费标记已写，不二次通知
                # （投递层问题走通知重试/告警兜底）。
                logger.error(f"追番总结任务 '{job_config.name}' 发送通知失败: {e}")
                return
            logger.error(
                f"追番总结任务 '{job_config.name}' 在 stage={stage} 阶段失败: {e}"
            )
            await asyncio.to_thread(
                self._send_stage_failure_notification, job_config, stage, e
            )

    def _send_stage_failure_notification(
        self, job_config: SummaryJobConfig, stage: str, error: Exception
    ) -> None:
        """按失败阶段发送差异化失败通知（统一错误出口，便于用户定位环节）。"""
        meta = _STAGE_FAILURE_META[stage]
        self._send_failure_notification(
            job_config,
            f"{meta['summary_prefix']}：{error}",
            inbox_type=meta["inbox_type"],
            inbox_title=meta["inbox_title"].format(name=job_config.name),
            inbox_body=meta["inbox_body"],
        )

    def _dispatch_notification(
        self,
        job_config: SummaryJobConfig,
        response,
        records: list[SummaryRecord],
        date_from: str,
        date_to: str,
    ) -> None:
        """空内容→失败通知 / 正常→成功通知（保持既有失败语义）。"""
        # provider 空内容时 model 可能仍非空，仅以 content 判定失败
        # （空 choices + model 名 会误走成功分支、吞掉失败通知）
        if not response.content:
            summary_text = (
                "AI 追番总结生成失败：LLM 返回空内容（所有重试已耗尽）。\n"
                "请检查 LLM 配置中的 api_base、api_key 是否正确，"
                "以及网络连通性。"
            )
            logger.error(
                f"追番总结任务 '{job_config.name}' LLM 返回空内容，发送失败提示通知"
            )
            self._send_failure_notification(
                job_config,
                summary_text,
                inbox_type="summary_llm_failed",
                inbox_title=f"追番总结失败：{job_config.name}",
                inbox_body="LLM 返回空内容，请检查 API 地址和密钥",
            )
            return

        try:
            report_fields = build_report_fields(
                records,
                date_from,
                date_to,
                job_config.name,
                resolve_covers=True,
            )
        except Exception as e:
            logger.warning(f"构建追番报告扩展统计字段失败（可忽略）: {e}")
            report_fields = {}

        result = SummaryResult(
            summary_text=response.content,
            model=response.model,
            usage=response.usage,
            latency_ms=response.latency,
            record_count=len(records),
            date_from=date_from,
            date_to=date_to,
            report_fields=report_fields,
        )
        self._send_success_notification(job_config, result)

    def _send_success_notification(
        self, job_config: SummaryJobConfig, result: SummaryResult
    ) -> None:
        """发送成功通知（webhook + 邮件）。

        通过 notification_service.notify() 统一入口发送，仅走 webhook/email 渠道，
        不写站内信（write_in_app=False）。
        """
        user_name = job_config.user_name.strip() if job_config.user_name else ""
        usage = result.usage
        notification_service.notify(
            f"watching_summary_{job_config.name}",
            source="summary",
            skip_cooldown=True,
            write_in_app=False,
            job_name=job_config.name,
            user_name=user_name,
            summary_text=result.summary_text,
            date_range=f"{result.date_from} ~ {result.date_to}",
            record_count=result.record_count,
            lookback_days=job_config.lookback_days,
            model=result.model,
            tokens_used=usage.total_tokens if usage else 0,
            **(result.report_fields or {}),
        )

    def _send_failure_notification(
        self,
        job_config: SummaryJobConfig,
        summary_text: str,
        *,
        inbox_type: str,
        inbox_title: str,
        inbox_body: str = "",
    ) -> None:
        """发送失败通知（webhook + 邮件 + 收件箱）。

        通过 notification_service.notify() 统一入口发送。webhook/email 类型为
        watching_summary_{name}（按 job 配置段），站内信 type 由 inbox_type
        显式指定（按失败原因），两者解耦。
        """
        notification_service.notify(
            f"watching_summary_{job_config.name}",
            source="summary",
            skip_cooldown=True,
            in_app_type=inbox_type,
            in_app_title=inbox_title,
            in_app_body=inbox_body or summary_text,
            job_name=job_config.name,
            user_name=job_config.user_name.strip() or "",
            summary_text=summary_text,
            date_range="",
            record_count=0,
            lookback_days=job_config.lookback_days,
            model="",
            tokens_used=0,
        )

    def _format_records(self, records: list[SummaryRecord]) -> str:
        """将同步记录格式化为紧凑的文本表格。"""
        if not records:
            return "（无记录）"
        lines = []
        for r in records:
            ts = str(r.timestamp)[:16]
            user = r.user_name
            title = r.title
            bgm = r.bgm_title
            display_title = f"{title}（{bgm}）" if bgm and bgm != title else title
            if r.media_type == "movie":
                ep_label = "剧场版"
            else:
                ep_label = f"S{r.season}E{r.episode}"
            line = f"[{ts}] {user} | {display_title} | {ep_label} | {r.source} | {r.status}"
            lines.append(line)
        return "\n".join(lines)


# 单例
summary_service = SummaryService()

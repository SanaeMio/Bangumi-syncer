"""
数据库管理模块（facade）

将原 ``database.py`` God Class 拆分为 ``database/`` 子包：
- :mod:`connection`   : :class:`DatabaseConnection`（连接、锁、schema 迁移）
- :mod:`sync_records` : :class:`SyncRecordsRepository`
- Trakt / 飞牛仓储由对应内置插件提供（:class:`TraktRepository` / :class:`FeiniuRepository`）
- :mod:`inbox`        : :class:`InboxRepository`

:class:`DatabaseManager` 作为 facade，持有 connection + 各 repository 实例，
将所有方法转发到对应 repository，保持完全向后兼容。
"""

# 重新导出 sqlite3 / logger，便于测试 ``patch("app.core.database.sqlite3.connect")``
# 与 ``patch("app.core.database.logger")`` 继续生效
import sqlite3
from typing import Any

from app.plugins.builtin.feiniu.database import FeiniuRepository
from app.plugins.builtin.trakt.database import TraktRepository

from ..logging import logger as logger
from .accounts import BangumiAccountRepository, OAuthStateRepository
from .agent_memory import AgentMemoryRepository
from .agent_runs import AgentRunsRepository
from .blocked_rules import BlockedRuleRepository
from .connection import (
    FEINIU_MIN_UPDATE_WATERMARK_META_KEY as FEINIU_MIN_UPDATE_WATERMARK_META_KEY,
    INBOX_ERROR_BACKFILL_META_KEY as INBOX_ERROR_BACKFILL_META_KEY,
    DatabaseConnection,
)
from .inbox import InboxRepository
from .llm_usage import LLMUsageRepository
from .pending_candidates import PendingCandidatesRepository
from .pending_sync_queue import PendingSyncQueueRepository
from .plugins import (
    PluginRepository,
    register_schema_hook as register_schema_hook,
    run_schema_hooks as run_schema_hooks,
    unregister_schema_hook as unregister_schema_hook,
)
from .region_overrides import SubjectRegionOverrideRepository
from .sync_records import SyncRecordsRepository


class DatabaseManager:
    """数据库管理器（facade）

    持有 :class:`DatabaseConnection` 与各 Repository 实例，
    转发调用以保持与原 ``database.py`` 完全向后兼容。
    """

    def __init__(self, db_path: str | None = None):
        self._connection = DatabaseConnection(db_path)
        # 保持 db_path 作为实例属性（原 DatabaseManager 行为），
        # 便于测试 ``patch("app.core.database.database_manager.db_path", ...)``
        self.db_path = self._connection.db_path
        # 按依赖顺序创建各 repository：
        # - feiniu 无跨仓库依赖
        # - inbox 依赖 feiniu（backfill 需读取 feiniu_meta）
        # - sync 依赖 inbox（update_sync_record_status 需标记通知已读）
        # - trakt 无跨仓库依赖
        self._feiniu = FeiniuRepository(self._connection)
        self._inbox = InboxRepository(self._connection, self._feiniu)
        self._sync = SyncRecordsRepository(self._connection, self._inbox)
        self._trakt = TraktRepository(self._connection)
        self._bangumi_accounts = BangumiAccountRepository(self._connection)
        self._oauth_state = OAuthStateRepository(self._connection)
        self.llm_usage = LLMUsageRepository(self._connection)
        self.memory = AgentMemoryRepository(self._connection)
        self.agent_runs = AgentRunsRepository(self._connection)
        self._pending = PendingCandidatesRepository(self._connection)
        self._pending_sync = PendingSyncQueueRepository(self._connection)
        # 屏蔽关键词（统一黑名单入口）：合并了历史 [sync] blocked_keywords
        # 与 title_blacklist 的职责，全部按标题关键词判定、匹配前生效
        self._blocked_rules = BlockedRuleRepository(self._connection)
        # 条目制作地区手动纠正（Layer 0 覆写，内存缓存 O(1) 读取）
        self._region_overrides = SubjectRegionOverrideRepository(self._connection)
        self.plugins = PluginRepository(self._connection)
        # 公开别名（消费标记写/清归 memory 域，业务层经此只读访问同步记录）
        self.sync_records = self._sync
        # 原 ``_init_database`` 末尾的 backfill 调用移到此处：
        # 需要先创建 inbox_repository（及其 feiniu 依赖）才能执行回填
        self._inbox.backfill_historical_error_notifications()
        # 清理超出保留期的旧 LLM 用量日志
        from ..config import config_manager

        retention_days = int(config_manager.get_llm_config().get("retention_days", 365))
        self.llm_usage.cleanup_old(retention_days)

    # ------------------------------------------------------------------
    # 连接相关属性（保持与原 DatabaseManager 内部结构兼容）
    # ------------------------------------------------------------------

    @property
    def _conn(self):
        """底层 sqlite3 连接（与原 ``self._conn`` 语义一致，可被测试置 None 触发重连）"""
        return self._connection._conn

    @_conn.setter
    def _conn(self, value):
        self._connection._conn = value

    # ------------------------------------------------------------------
    # DatabaseConnection 转发
    # ------------------------------------------------------------------

    def close(self) -> None:
        """关闭数据库连接"""
        self._connection.close()

    def replace_database_file(self, source_path) -> None:
        """用给定 SQLite 快照替换当前数据库并重新初始化连接。"""
        self._connection.replace_database_file(source_path)
        # blocked_rules / llm_usage / region_overrides 的表在 repository 构造时创建，
        # 不经过 connection._init_database；替换旧版本快照后需要重新确保表存在。
        for repo in (
            self._blocked_rules,
            self.llm_usage,
            self._region_overrides,
            self.plugins,
        ):
            ensure = getattr(repo, "_ensure_table", None)
            if callable(ensure):
                try:
                    ensure()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"替换数据库后确保表结构失败（可忽略）: {e}")
        try:
            run_schema_hooks()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"替换数据库后执行插件表钩子失败（可忽略）: {e}")
        self._region_overrides.invalidate_cache()

    def _get_connection(self) -> sqlite3.Connection:
        """获取持久化数据库连接（线程安全），自动重连"""
        return self._connection._get_connection()

    def _execute_with_lock(self, fn):
        """在锁保护下执行数据库操作"""
        return self._connection._execute_with_lock(fn)

    def _ensure_sync_records_media_type(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 media_type（历史数据为 episode）。"""
        self._connection._ensure_sync_records_media_type(cursor)

    def _ensure_sync_records_bgm_title(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 bgm_title（Bangumi 平台标题）。"""
        self._connection._ensure_sync_records_bgm_title(cursor)

    def _ensure_trakt_config_sync_filter(self, cursor) -> None:
        """旧库迁移：为 trakt_config 增加 sync_filter_enabled（默认开启）。"""
        self._connection._ensure_trakt_config_sync_filter(cursor)

    def _init_database(self) -> None:
        """初始化数据库"""
        self._connection._init_database()

    # ------------------------------------------------------------------
    # SyncRecordsRepository 转发
    # ------------------------------------------------------------------

    def log_sync_record(
        self,
        user_name: str,
        title: str,
        ori_title: str | None,
        season: int,
        episode: int,
        subject_id: str | None = None,
        episode_id: str | None = None,
        status: str = "success",
        message: str = "",
        source: str = "custom",
        media_type: str = "episode",
        bgm_title: str = "",
        match_method: str = "",
        match_score: float | None = None,
        match_platform: str = "",
        match_trace: dict | None = None,
        account_results: list | None = None,
    ) -> int | None:
        """记录同步日志到数据库，返回新记录 id（失败时 None）

        匹配追踪相关字段会一并写入 sync_records 表的 match_* 列，
        并将完整 trace 序列化为 JSON 存入 match_trace 列。account_results
        为各 Bangumi 账号的标记结果列表，序列化后存入 account_results 列。
        """
        return self._sync.log_sync_record(
            user_name=user_name,
            title=title,
            ori_title=ori_title,
            season=season,
            episode=episode,
            subject_id=subject_id,
            episode_id=episode_id,
            status=status,
            message=message,
            source=source,
            media_type=media_type,
            bgm_title=bgm_title,
            match_method=match_method,
            match_score=match_score,
            match_platform=match_platform,
            match_trace=match_trace,
            account_results=account_results,
        )

    def find_recent_success(
        self,
        user_name: str,
        title: str,
        season: int,
        episode: int,
        media_type: str = "episode",
        within_seconds: int = 600,
    ) -> dict[str, Any] | None:
        """查找窗口内同一集的成功同步记录（入口幂等用）"""
        return self._sync.find_recent_success(
            user_name=user_name,
            title=title,
            season=season,
            episode=episode,
            media_type=media_type,
            within_seconds=within_seconds,
        )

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
        """获取同步记录"""
        return self._sync.get_sync_records(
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
        """根据ID获取单个同步记录"""
        return self._sync.get_sync_record_by_id(record_id)

    def get_match_records(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        match_method: str | None = None,
        match_platform: str | None = None,
    ) -> dict[str, Any]:
        """获取匹配记录列表（含匹配追踪字段）"""
        return self._sync.get_match_records(
            limit=limit,
            offset=offset,
            status=status,
            match_method=match_method,
            match_platform=match_platform,
        )

    def update_sync_record_status(
        self, record_id: int, status: str, message: str = ""
    ) -> bool:
        """更新同步记录的状态"""
        return self._sync.update_sync_record_status(record_id, status, message)

    def update_sync_record_run_id(self, record_id: int, run_id: str) -> bool:
        """回填同步记录的 run_id，用于重试回写原记录关联。"""
        return self._sync.update_sync_record_run_id(record_id, run_id)

    def update_sync_record_match_fields(
        self,
        record_id: int,
        match_method: str | None = None,
        match_trace: dict | None = None,
        match_score: float | None = None,
        match_platform: str | None = None,
    ) -> bool:
        """回写同步记录的匹配字段，用于重试成功后覆盖原始失败记录的 match_method 等。"""
        return self._sync.update_sync_record_match_fields(
            record_id,
            match_method=match_method,
            match_trace=match_trace,
            match_score=match_score,
            match_platform=match_platform,
        )

    # ------------------------------------------------------------------
    # PendingCandidatesRepository 转发
    # ------------------------------------------------------------------

    def log_pending_candidate(
        self,
        request_title: str,
        request_ori_title: str = "",
        request_season: int = 1,
        request_episode: int = 0,
        user_name: str = "",
        source: str = "",
        candidates: list | None = None,
        trace: dict | None = None,
        sync_record_id: int | None = None,
        business_key: str = "",
    ) -> int | None:
        """沉淀一条待确认候选"""
        return self._pending.log_pending_candidate(
            request_title=request_title,
            request_ori_title=request_ori_title,
            request_season=request_season,
            request_episode=request_episode,
            user_name=user_name,
            source=source,
            candidates=candidates,
            trace=trace,
            sync_record_id=sync_record_id,
            business_key=business_key,
        )

    def persist_llm_suggestion(
        self,
        *,
        run_id: str,
        sync_record_id: int | None,
        sync_record: dict,
        business_key: str,
        subject_id: str,
        reason: str,
        stop_reason: str,
        total_tokens: int = 0,
        bgm_title: str = "",
    ) -> int | None:
        """单一事务落库 LLM 建议候选并置 run succeeded（含 CAS 竞态守卫）。

        场景侧（``llm_assist._persist_llm_candidate``）经此转发到
        ``PendingCandidatesRepository.persist_llm_suggestion``；返回候选行 id，
        竞态跳过返回 ``None``，异常由仓储 ``reraise=True`` 向上抛。
        """
        return self._pending.persist_llm_suggestion(
            run_id=run_id,
            sync_record_id=sync_record_id,
            sync_record=sync_record,
            business_key=business_key,
            subject_id=subject_id,
            reason=reason,
            stop_reason=stop_reason,
            total_tokens=total_tokens,
            bgm_title=bgm_title,
        )

    def get_pending_candidates(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        """获取待确认候选列表"""
        return self._pending.get_pending_candidates(
            limit=limit, offset=offset, status=status
        )

    def get_pending_candidate_by_id(self, candidate_id: int) -> dict[str, Any] | None:
        """获取单条待确认候选详情"""
        return self._pending.get_pending_candidate_by_id(candidate_id)

    def get_pending_candidate_by_sync_record_id(
        self, sync_record_id: int
    ) -> dict[str, Any] | None:
        """按 sync_record_id 查询关联的候选记录（records 页「查看候选」入口）"""
        return self._pending.get_pending_candidate_by_sync_record_id(sync_record_id)

    def update_pending_candidate_status(
        self,
        candidate_id: int,
        status: str,
        confirmed_subject_id: str = "",
    ) -> bool:
        """更新待确认候选状态"""
        return self._pending.update_pending_candidate_status(
            candidate_id, status, confirmed_subject_id
        )

    def delete_pending_candidate(self, candidate_id: int) -> bool:
        """删除待确认候选"""
        return self._pending.delete_pending_candidate(candidate_id)

    def resolve_similar_pending_candidates(
        self,
        request_title: str,
        request_season: int,
        user_name: str,
        source: str,
        status: str,
        confirmed_subject_id: str = "",
        exclude_id: int | None = None,
        business_key: str = "",
    ) -> int:
        """批量更新同 key 的 pending 候选状态，返回受影响行数"""
        return self._pending.resolve_similar_pending_candidates(
            request_title=request_title,
            request_season=request_season,
            user_name=user_name,
            source=source,
            status=status,
            confirmed_subject_id=confirmed_subject_id,
            exclude_id=exclude_id,
            business_key=business_key,
        )

    # ------------------------------------------------------------------
    # BlockedRuleRepository 转发（屏蔽关键词，合并自 blocked_keywords + title_blacklist）
    # ------------------------------------------------------------------

    def add_blocked_keyword(
        self, keyword: str, source: str = "manual", user_name: str = ""
    ) -> bool:
        """新增一条屏蔽关键词（幂等）。``source``: manual（手填）/ reject（拒绝候选）"""
        return self._blocked_rules.add(keyword, source=source, user_name=user_name)

    def bulk_add_blocked_keywords(
        self, keywords: list[str], source: str = "manual", user_name: str = ""
    ) -> int:
        """批量新增屏蔽关键词，返回新增条数"""
        return self._blocked_rules.bulk_add(
            keywords, source=source, user_name=user_name
        )

    def remove_blocked_keyword(self, keyword: str) -> bool:
        """删除一条屏蔽关键词"""
        return self._blocked_rules.remove(keyword)

    def clear_blocked_keywords(self) -> int:
        """清空全部屏蔽关键词，返回删除条数"""
        return self._blocked_rules.clear()

    def list_blocked_keywords(self) -> list[dict]:
        """列出全部屏蔽关键词（含来源与时间），供管理页展示"""
        return self._blocked_rules.list_all()

    def match_blocked_keyword(self, *titles: str) -> str:
        """返回命中的屏蔽关键词（无命中返回空串）。

        判定为大小写不敏感的子串匹配，语义与历史 ``[sync] blocked_keywords``
        一致 —— 因此生效时机同样在**匹配前**。
        """
        return self._blocked_rules.match_title(*titles)

    def blocked_keyword_count(self) -> int:
        return self._blocked_rules.count()

    def migrate_blocked_keywords_from_config(self, raw: str) -> int:
        """把历史 ``[sync] blocked_keywords`` 导入屏蔽关键词表（幂等，表非空则跳过）"""
        return self._blocked_rules.migrate_from_config_keywords(raw)

    # ------------------------------------------------------------------
    # PendingSyncQueueRepository 转发
    # ------------------------------------------------------------------

    def enqueue_pending_sync(
        self,
        user_name: str,
        title: str,
        season: int,
        episode: int,
        subject_id: str,
        episode_id: str | None,
        source: str,
        media_type: str,
        payload: dict[str, Any],
        reason: str = "api_unreachable",
        last_error: str = "",
        sync_record_id: int | None = None,
    ) -> int | None:
        """入队一条待同步任务，返回记录 id（失败时 None）"""
        return self._pending_sync.enqueue(
            user_name=user_name,
            title=title,
            season=season,
            episode=episode,
            subject_id=subject_id,
            episode_id=episode_id,
            source=source,
            media_type=media_type,
            payload=payload,
            reason=reason,
            last_error=last_error,
            sync_record_id=sync_record_id,
        )

    def link_pending_sync_to_record(
        self,
        user_name: str,
        subject_id: str,
        episode_id: str | None,
        source: str,
        sync_record_id: int,
    ) -> bool:
        """按四元组软匹配，回填最近一条 pending 行的 sync_record_id。

        入队时 sync_record_id 尚未产生，主流程在 log_sync_record 后调用本方法回填关联。
        """
        return self._pending_sync.link_sync_record_id(
            user_name=user_name,
            subject_id=subject_id,
            episode_id=episode_id,
            source=source,
            sync_record_id=sync_record_id,
        )

    def fetch_pending_sync(
        self,
        limit: int = 20,
        max_attempts: int | None = None,
        user_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """拉取一批 pending 待同步任务（先入先补发）"""
        return self._pending_sync.fetch_pending(
            limit=limit, max_attempts=max_attempts, user_name=user_name
        )

    def mark_pending_sync_synced(
        self, record_id: int, user_name: str | None = None
    ) -> bool:
        """标记待同步任务为已同步"""
        return self._pending_sync.mark_synced(record_id, user_name=user_name)

    def mark_pending_sync_synced_by_sync_record_id(self, sync_record_id: int) -> int:
        """按 sync_record_id 反查并标记 pending 行为 synced，返回受影响行数。

        用于手动重试 queued 同步记录成功后清理对应的 pending_sync_queue 行，
        避免补发调度器重复捞起导致重复标记。
        """
        return self._pending_sync.mark_synced_by_sync_record_id(sync_record_id)

    def increment_pending_sync_attempts(
        self, record_id: int, error: str, user_name: str | None = None
    ) -> bool:
        """累加待同步任务重试次数并记录错误"""
        return self._pending_sync.increment_attempts(
            record_id, error, user_name=user_name
        )

    def update_pending_sync_error_message(
        self, record_id: int, message: str, user_name: str | None = None
    ) -> bool:
        """仅更新待同步任务的错误消息，不累加 attempts（用于手动补发失败场景）"""
        return self._pending_sync.update_error_message(
            record_id, message, user_name=user_name
        )

    def mark_pending_sync_abandoned(
        self, record_id: int, reason: str = "", user_name: str | None = None
    ) -> bool:
        """标记待同步任务为放弃"""
        return self._pending_sync.mark_abandoned(record_id, reason, user_name=user_name)

    def delete_pending_sync_record(
        self, record_id: int, user_name: str | None = None
    ) -> bool:
        """删除一条待同步任务"""
        return self._pending_sync.delete_record(record_id, user_name=user_name)

    def get_pending_sync_queue(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        user_name: str | None = None,
    ) -> dict[str, Any]:
        """获取待同步队列列表"""
        return self._pending_sync.get_queue(
            limit=limit, offset=offset, status=status, user_name=user_name
        )

    def get_pending_sync_record_by_id(
        self, record_id: int, user_name: str | None = None
    ) -> dict[str, Any] | None:
        """获取单条待同步任务详情"""
        return self._pending_sync.get_record_by_id(record_id, user_name=user_name)

    def count_pending_sync(self) -> int:
        """当前 pending 任务总数"""
        return self._pending_sync.count_pending()

    def get_pending_sync_stats(self) -> dict[str, int]:
        """返回各状态计数"""
        return self._pending_sync.get_stats()

    def cleanup_pending_sync_queue(
        self,
        retention_days: int = 30,
        statuses: list[str] | None = None,
    ) -> int:
        """清理超过保留天数的 synced/abandoned 待同步队列历史记录，返回删除行数。

        绝不删除 pending 状态的记录。
        """
        return self._pending_sync.cleanup_old_records(retention_days, statuses)

    def get_sync_stats(self) -> dict[str, Any]:
        """获取同步统计信息"""
        return self._sync.get_sync_stats()

    def get_heatmap_stats(self) -> list[dict[str, Any]]:
        """获取热力图数据（过去365天每天同步数），带5分钟缓存"""
        return self._sync.get_heatmap_stats()

    def get_records_in_date_range(
        self,
        date_from: str,
        date_to: str,
        limit: int = 200,
        user_name: str | None = None,
        source: str | None = None,
        include_consumed: bool = False,
    ) -> list[dict[str, Any]]:
        """获取指定日期范围内的同步记录"""
        return self._sync.get_records_in_date_range(
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            user_name=user_name,
            source=source,
            include_consumed=include_consumed,
        )

    def cleanup_old_records(self, retention_days: int) -> int:
        """清理超过保留天数的同步记录，返回删除行数。"""
        return self._sync.cleanup_old_records(retention_days)

    # ------------------------------------------------------------------
    # TraktRepository 转发
    # ------------------------------------------------------------------

    def save_trakt_config(self, config: dict) -> bool:
        """保存或更新 Trakt 配置"""
        return self._trakt.save_trakt_config(config)

    def get_trakt_config(self, user_id: str) -> dict | None:
        """获取用户的 Trakt 配置"""
        return self._trakt.get_trakt_config(user_id)

    def delete_trakt_config(self, user_id: str) -> bool:
        """删除用户的 Trakt 配置"""
        return self._trakt.delete_trakt_config(user_id)

    def update_trakt_config_fields(self, user_id: str, fields: dict) -> bool:
        """只更新 Trakt 配置的指定字段（不触碰凭证列，避免覆盖并发旋转的 token）。"""
        return self._trakt.update_trakt_config_fields(user_id, fields)

    def save_trakt_sync_history(self, history: dict) -> bool:
        """保存 Trakt 同步历史记录"""
        return self._trakt.save_trakt_sync_history(history)

    def get_trakt_sync_history(
        self, user_id: str, limit: int = 100, offset: int = 0
    ) -> dict:
        """获取用户的 Trakt 同步历史"""
        return self._trakt.get_trakt_sync_history(user_id, limit, offset)

    def get_last_sync_time(self, user_id: str) -> int | None:
        """获取用户最后同步时间"""
        return self._trakt.get_last_sync_time(user_id)

    def get_trakt_configs_with_sync_enabled(self) -> list[dict]:
        """获取所有启用同步的 Trakt 配置"""
        return self._trakt.get_trakt_configs_with_sync_enabled()

    def get_trakt_synced_set(self, user_id: str) -> set[tuple[str, int]]:
        """批量获取已同步的 Trakt 条目集合，用于 O(1) 去重查找"""
        return self._trakt.get_trakt_synced_set(user_id)

    # ------------------------------------------------------------------
    # BangumiAccountRepository 转发（账号列表化：取代 INI [bangumi-*] 段）
    # ------------------------------------------------------------------

    def save_bangumi_account(self, account: dict) -> bool:
        """保存或更新一个 Bangumi 账号（按 section_name upsert）。"""
        return self._bangumi_accounts.save_account(account)

    def get_bangumi_account(self, section_name: str) -> dict | None:
        """按 section_name 获取账号。"""
        return self._bangumi_accounts.get_account(section_name)

    def list_bangumi_accounts(self) -> list[dict]:
        """列出全部账号（列表长度=1 即单用户，无需单/多判断）。"""
        return self._bangumi_accounts.list_accounts()

    def get_primary_bangumi_account(self) -> dict | None:
        """获取当前首选账号；无首选时返回首个。"""
        return self._bangumi_accounts.get_primary_account()

    def delete_bangumi_account(self, section_name: str) -> bool:
        """删除账号。"""
        return self._bangumi_accounts.delete_account(section_name)

    def set_primary_bangumi_account(self, section_name: str) -> bool:
        """将指定账号设为首选。"""
        return self._bangumi_accounts.set_primary(section_name)

    def set_enabled_bangumi_account(self, section_name: str, enabled: bool) -> bool:
        """启用/停用指定账号；停用后该账号不参与任务同步。"""
        return self._bangumi_accounts.set_enabled(section_name, enabled)

    def update_bangumi_account_token(self, section_name: str, token: dict) -> bool:
        """仅更新令牌相关字段（OAuth 授权/刷新后回写）。"""
        return self._bangumi_accounts.update_token(section_name, token)

    def count_bangumi_accounts(self) -> int:
        """账号数量。"""
        return self._bangumi_accounts.count_accounts()

    def list_bangumi_account_sync_prefs(self) -> list[dict]:
        """免解密轻读全部账号的同步偏好与启用/绑定信息。"""
        return self._bangumi_accounts.list_account_sync_prefs()

    # ------------------------------------------------------------------
    # SubjectRegionOverrideRepository 转发（条目制作地区手动纠正）
    # ------------------------------------------------------------------

    def get_subject_region_override(self, subject_id: str | int) -> str | None:
        """按 subject_id 获取手动纠正的地区代码（O(1) 内存缓存）。"""
        return self._region_overrides.get_region(subject_id)

    def set_subject_region_override(
        self, subject_id: str | int, region: str, bgm_title: str = ""
    ) -> dict[str, Any]:
        """新增或更新一条条目地区纠正记录。"""
        return self._region_overrides.set_override(subject_id, region, bgm_title)

    def delete_subject_region_override(self, subject_id: str | int) -> bool:
        """删除单条条目地区纠正记录。"""
        return self._region_overrides.delete_override(subject_id)

    def clear_subject_region_overrides(self) -> int:
        """清空全部条目地区纠正记录。"""
        return self._region_overrides.clear_overrides()

    def list_subject_region_overrides(self) -> list[dict[str, Any]]:
        """列出全部条目地区纠正记录。"""
        return self._region_overrides.list_overrides()

    # ------------------------------------------------------------------
    # OAuthStateRepository 转发（OAuth 授权 CSRF state）
    # ------------------------------------------------------------------

    def save_oauth_state(
        self,
        state: str,
        section_name: str,
        expires_at: int,
        provider: str = "",
        redirect_uri: str = "",
        code_verifier: str = "",
    ) -> bool:
        """保存一个 OAuth 授权 state（provider 用于区分不同来源）。"""
        return self._oauth_state.save_state(
            state,
            section_name,
            expires_at,
            provider=provider,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )

    def get_oauth_state(self, state: str) -> dict | None:
        """获取并校验 state（过期/不存在返回 None）。"""
        return self._oauth_state.get_state(state)

    def delete_oauth_state(self, state: str) -> bool:
        """删除 state（授权完成后调用）。"""
        return self._oauth_state.delete_state(state)

    def cleanup_oauth_states_expired(self) -> int:
        """清理过期 state，返回删除行数。"""
        return self._oauth_state.cleanup_expired()

    # ------------------------------------------------------------------
    # FeiniuRepository 转发
    # ------------------------------------------------------------------

    def save_feiniu_sync_history(
        self,
        fn_user_guid: str,
        item_guid: str,
        update_time_snapshot: int | None = None,
    ) -> bool:
        """记录已提交的飞牛条目同步（去重用）"""
        return self._feiniu.save_feiniu_sync_history(
            fn_user_guid, item_guid, update_time_snapshot
        )

    def get_feiniu_synced_set(self, user_guids: list[str]) -> set[tuple[str, str]]:
        """批量获取已同步的飞牛条目集合，用于 O(1) 去重查找"""
        return self._feiniu.get_feiniu_synced_set(user_guids)

    def get_feiniu_meta(self, key: str) -> str | None:
        return self._feiniu.get_feiniu_meta(key)

    def set_feiniu_meta(self, key: str, value: str) -> bool:
        return self._feiniu.set_feiniu_meta(key, value)

    def delete_feiniu_meta(self, key: str) -> bool:
        return self._feiniu.delete_feiniu_meta(key)

    def clear_feiniu_min_update_watermark(self) -> None:
        """清除「启用后仅同步新进度」水位（飞牛关闭时调用）"""
        self._feiniu.clear_feiniu_min_update_watermark()

    def set_feiniu_min_update_watermark_now(self) -> int:
        """将同步起点设为当前时刻（Web 勾选启用并保存时调用，不追溯历史）"""
        return self._feiniu.set_feiniu_min_update_watermark_now()

    def get_or_create_feiniu_min_update_watermark_ms(self) -> int:
        """返回飞牛库 update_time 下限（毫秒）。首次调用时写入当前时刻，不追溯历史。"""
        return self._feiniu.get_or_create_feiniu_min_update_watermark_ms()

    # ------------------------------------------------------------------
    # InboxRepository 转发
    # ------------------------------------------------------------------

    def list_in_app_notifications(
        self,
        limit: int = 50,
        unread_only: bool = False,
    ) -> list[dict[str, Any]]:
        """获取本地收件箱通知列表（新在前）"""
        return self._inbox.list_in_app_notifications(limit, unread_only)

    def get_in_app_notification_by_id(
        self, notification_id: int
    ) -> dict[str, Any] | None:
        return self._inbox.get_in_app_notification_by_id(notification_id)

    def mark_notification_read(self, notification_id: int) -> bool:
        return self._inbox.mark_notification_read(notification_id)

    def mark_notifications_read_by_ref_id(self, ref_id: int) -> int:
        """同步记录恢复成功时，将关联通知标为已读。"""
        return self._inbox.mark_notifications_read_by_ref_id(ref_id)

    def mark_notification_group_read(self, notification_id: int) -> int:
        """将同一番剧聚合组内的未读通知全部标为已读。"""
        return self._inbox.mark_notification_group_read(notification_id)

    def mark_all_notifications_read(self) -> int:
        return self._inbox.mark_all_notifications_read()

    def count_unread_notifications(self) -> int:
        return self._inbox.count_unread_notifications()

    def get_read_announcement_ids(self) -> set[str]:
        return self._inbox.get_read_announcement_ids()

    def mark_announcement_read(self, announcement_id: str) -> bool:
        return self._inbox.mark_announcement_read(announcement_id)

    def mark_all_announcements_read(self, announcement_ids: list[str]) -> int:
        return self._inbox.mark_all_announcements_read(announcement_ids)

    def insert_notification(
        self,
        notif_type: str,
        title: str,
        body: str = "",
        ref_id: "int | None" = None,
    ) -> None:
        """写入一条收件箱通知。"""
        return self._inbox.insert_notification(notif_type, title, body, ref_id)

    def backfill_historical_error_notifications(self) -> int:
        """将历史 error 同步记录回填为已读通知（仅执行一次）。"""
        return self._inbox.backfill_historical_error_notifications()


# 全局数据库实例（懒加载：首次访问 database_manager 时才创建实例并打开数据库）
_database_manager: DatabaseManager | None = None


def get_database_manager() -> DatabaseManager:
    """获取全局数据库管理器单例（惰性创建）。"""
    global _database_manager
    if _database_manager is None:
        _database_manager = DatabaseManager()
    return _database_manager


def set_database_manager(instance: DatabaseManager | None) -> None:
    """替换数据库管理器实例（测试/DI 注入）。"""
    global _database_manager
    _database_manager = instance


def reset_database_manager() -> None:
    """复位数据库管理器单例，下次访问时重建。"""
    global _database_manager
    _database_manager = None


database_manager: DatabaseManager


def __getattr__(name: str):
    """模块级懒加载，避免 import 时即打开 SQLite 连接。"""
    if name == "database_manager":
        return get_database_manager()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

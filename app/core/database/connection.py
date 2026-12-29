"""
数据库连接管理（连接、锁、schema 迁移）
"""

import os
import shutil
import sqlite3
import threading
from pathlib import Path

from ..logging import logger

# 飞牛「启用后不同步历史」水位键（sync_records.db / feiniu_meta）
FEINIU_MIN_UPDATE_WATERMARK_META_KEY = "min_update_watermark_ms"
# 历史 error 同步记录回填收件箱通知（一次性，标为已读）
INBOX_ERROR_BACKFILL_META_KEY = "inbox_error_backfill_v1"


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


class DatabaseConnection:
    """数据库连接管理器：负责连接管理、锁、schema 迁移"""

    def __init__(self, db_path: str | None = None):
        auto = db_path is None
        if auto:
            # 所有环境（Docker/直装）默认统一放到 data/ 目录，便于与其他数据隔离
            db_path = "data/sync_records.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # 自动迁移：项目根目录下存在旧版 sync_records.db 时，移动到新路径
        # 覆盖 Docker 与直装场景，确保现有用户升级后数据不丢失
        if auto:
            legacy = Path("sync_records.db")
            if not self.db_path.exists() and legacy.is_file():
                shutil.move(str(legacy), str(self.db_path))
                logger.info(f"已从旧路径迁移数据库 {legacy} -> {self.db_path}")

        self._lock = threading.Lock()
        self._media_type_migrated = False
        self._bgm_title_migrated = False
        self._trakt_filter_migrated = False
        self._match_fields_migrated = False
        self._pending_sync_sync_record_id_migrated = False
        self._pending_candidates_sync_record_id_migrated = False
        self._conn: sqlite3.Connection | None = None
        self._agent_memory_migrated = False
        # 已确认存在（或已补上）的列集合，避免每次读写前的 ensure_schema
        # 回调重复执行 PRAGMA table_info
        self._migrated_columns: set[tuple[str, str]] = set()
        self._tokens_encrypted_migrated = False
        self._init_database()

    def close(self) -> None:
        """关闭数据库连接"""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except OSError:
                    pass
                self._conn = None

    def replace_database_file(self, source_path: Path) -> None:
        """用 ``source_path`` 替换当前数据库文件，关闭旧连接并重新初始化。

        调用方需保证已停止调度器并避免新的写入；本方法在连接锁内完成关闭、
        侧车文件清理、原子替换、迁移状态重置与重新打开，期间其它线程的数据库
        操作会阻塞等待。
        """
        source = Path(source_path)
        if not source.is_file():
            raise FileNotFoundError(f"数据库快照不存在: {source}")
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except OSError:
                    pass
                self._conn = None

            # 清理旧 WAL/SHM，避免新库挂载后读到旧日志
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(self.db_path) + suffix)
                try:
                    sidecar.unlink(missing_ok=True)
                except OSError:
                    pass

            tmp_path = self.db_path.with_name(self.db_path.name + ".restore.tmp")
            try:
                shutil.copy2(source, tmp_path)
                os.replace(str(tmp_path), str(self.db_path))
            except OSError:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

            # 重置一次性迁移标记，让新库重新走 schema 迁移
            self._media_type_migrated = False
            self._bgm_title_migrated = False
            self._trakt_filter_migrated = False
            self._match_fields_migrated = False
            self._pending_sync_sync_record_id_migrated = False
            self._pending_candidates_sync_record_id_migrated = False
            self._agent_memory_migrated = False
            self._migrated_columns = set()
            self._tokens_encrypted_migrated = False

            self._init_database()

    def _get_connection(self) -> sqlite3.Connection:
        """获取持久化数据库连接（线程安全），自动重连"""
        if self._conn is not None:
            try:
                self._conn.execute("SELECT 1")
            except (sqlite3.ProgrammingError, sqlite3.OperationalError):
                try:
                    self._conn.close()
                except OSError:
                    pass
                self._conn = None
        if self._conn is None:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys = ON")
            self._conn = conn
        return self._conn

    def _execute_with_lock(self, fn):
        """在锁保护下执行数据库操作。

        异常时主动 rollback，避免未提交事务悬挂在连接上被下一次写操作
        意外提交（SQLite 默认 deferred 隔离，DML 一旦执行即开启事务）。
        """
        with self._lock:
            conn = self._get_connection()
            try:
                return fn(conn)
            except Exception:
                # rollback 必须在锁内执行，避免与并发写操作的 commit 交织
                try:
                    conn.rollback()
                except Exception as rollback_err:
                    logger.warning(f"数据库回滚失败: {rollback_err}")
                raise

    def _ensure_columns(
        self,
        cursor,
        table: str,
        columns: list[tuple[str, str]],
        message: str | None = None,
    ) -> bool:
        """简单版 schema 迁移：幂等地为表补齐缺失列。

        新字段上线时只需在 ``columns`` 追加 ``(列名, DDL)``，无需再手写
        PRAGMA table_info + ALTER TABLE 样板。每个 (表, 列) 每个进程只
        检查一次，之后直接短路，避免写入路径上的 ensure_schema 回调重复
        执行 PRAGMA。

        Args:
            cursor: 待执行的游标。
            table: 表名（内部常量，非用户输入）。
            columns: ``[(列名, DDL), ...]``，如 ``[("media_type",
                "TEXT DEFAULT 'episode'")]``。
            message: 至少补上一列时输出的迁移日志；None 则静默。

        Returns:
            本次是否新增了列（可用于触发列相关的数据回填）。
        """
        missing = [
            (name, decl)
            for name, decl in columns
            if (table, name) not in self._migrated_columns
        ]
        if not missing:
            return False
        cursor.execute(f"PRAGMA table_info({table})")
        existing = {row[1] for row in cursor.fetchall()}
        added: list[str] = []
        for name, decl in missing:
            if name not in existing:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                added.append(name)
            # 仅在 ALTER 成功（或列已存在）后标记，失败时下次仍会重试
            self._migrated_columns.add((table, name))
        if added and message:
            logger.info(message)
        return bool(added)

    def _ensure_sync_records_media_type(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 media_type（历史数据为 episode）。"""
        if self._ensure_columns(
            cursor,
            "sync_records",
            [("media_type", "TEXT DEFAULT 'episode'")],
            message="sync_records 已迁移：增加 media_type 列",
        ):
            cursor.execute(
                """
                UPDATE sync_records
                SET media_type = 'episode'
                WHERE media_type IS NULL OR TRIM(COALESCE(media_type, '')) = ''
                """
            )
            logger.info("sync_records 已迁移：media_type 回填 episode")

    def _ensure_sync_records_bgm_title(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 bgm_title（Bangumi 平台标题）。"""
        self._ensure_columns(
            cursor,
            "sync_records",
            [("bgm_title", "TEXT DEFAULT ''")],
            message="sync_records 已迁移：增加 bgm_title 列",
        )

    def _ensure_sync_records_match_fields(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加匹配追踪字段。

        新增 4 列：
        - match_method: 匹配方式（custom_mapping/bangumi_data/archive/api_search/failed）
        - match_score: 最佳匹配置信度（0-1）
        - match_platform: 命中条目的 platform（TV/OVA/剧场版/日剧/电影...）
        - match_trace: JSON 字符串，完整匹配过程（仅 debug 模式写入）
        """
        self._ensure_columns(
            cursor,
            "sync_records",
            [
                ("match_method", "TEXT DEFAULT ''"),
                ("match_score", "REAL"),
                ("match_platform", "TEXT DEFAULT ''"),
                ("match_trace", "TEXT DEFAULT ''"),
            ],
            message=(
                "sync_records 已迁移：增加匹配追踪字段"
                "（match_method/match_score/match_platform/match_trace）"
            ),
        )

    def _ensure_sync_records_link_fields(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 run_id/batch_id（日志关联字段）。

        - run_id: 本次同步的 run 标识（与日志行 [run:...] 对应）
        - batch_id: 所属批次（如一轮批量补发，与日志行 [batch:...] 对应）
        """
        self._ensure_columns(
            cursor,
            "sync_records",
            [
                ("run_id", "TEXT DEFAULT ''"),
                ("batch_id", "TEXT DEFAULT ''"),
            ],
            message="sync_records 已迁移：增加 run_id/batch_id 列（请求/批次关联）",
        )

    def _ensure_trakt_config_sync_filter(self, cursor) -> None:
        """旧库迁移：为 trakt_config 增加 sync_filter_enabled（默认开启）。"""
        self._ensure_columns(
            cursor,
            "trakt_config",
            [("sync_filter_enabled", "BOOLEAN DEFAULT 1")],
            message="trakt_config 已迁移：增加 sync_filter_enabled 列",
        )

    def _ensure_trakt_config_auth_type(self, cursor) -> None:
        """旧库迁移：为 trakt_config 增加凭证模式字段（oauth / bearer）。

        同时补 sync_filter_enabled（老库可能两个列都缺）：three 处读写路径
        的 SELECT 同时引用 sync_filter_enabled 与 auth_type，任一缺失都会在
        首次读写时炸掉，因此两个 ensure 必须都跑。
        """
        self._ensure_trakt_config_sync_filter(cursor)
        self._ensure_columns(
            cursor,
            "trakt_config",
            [("auth_type", "TEXT DEFAULT 'oauth'")],
            message="trakt_config 已迁移：增加 auth_type 凭证模式字段",
        )

    def _ensure_pending_sync_queue_sync_record_id(self, cursor) -> None:
        """旧库迁移：为 pending_sync_queue 增加 sync_record_id（关联 sync_records 行）。

        用于补发回写：补发成功/放弃时，通过此字段定位原始 queued 同步记录，
        把 status 从 queued 改为 success/error，形成状态闭环。
        """
        self._ensure_columns(
            cursor,
            "pending_sync_queue",
            [("sync_record_id", "INTEGER")],
            message="pending_sync_queue 已迁移：增加 sync_record_id 列",
        )

    def _ensure_pending_candidates_sync_record_id(self, cursor) -> None:
        """旧库迁移：为 pending_candidates 增加 sync_record_id（关联 sync_records 行）。

        用于候选确认后回写原 sync_records 状态（error → retried/success），
        形成「候选确认即补发」的闭环。
        """
        self._ensure_columns(
            cursor,
            "pending_candidates",
            [("sync_record_id", "INTEGER")],
            message="pending_candidates 已迁移：增加 sync_record_id 列",
        )

    def _ensure_pending_candidates_llm_columns(self, cursor) -> None:
        """旧库迁移：为 pending_candidates 增加 llm_subject_id / llm_reason（AI 推荐字段）。

        承载 LLM 匹配增强给出的建议 subject 与理由。
        """
        self._ensure_columns(
            cursor,
            "pending_candidates",
            [
                ("llm_subject_id", "TEXT DEFAULT ''"),
                ("llm_reason", "TEXT DEFAULT ''"),
            ],
            message="pending_candidates 已迁移：增加 llm_subject_id / llm_reason 列",
        )

    def _ensure_pending_candidates_business_key(self, cursor) -> None:
        """旧库迁移：为 pending_candidates 增加 business_key（业务身份去重用）。

        对齐 agent_runs 的去重键语义：(user_name, normalize(title), season)。
        """
        self._ensure_columns(
            cursor,
            "pending_candidates",
            [("business_key", "TEXT DEFAULT ''")],
            message="pending_candidates 已迁移：增加 business_key 列",
        )

    def _ensure_bangumi_accounts_private(self, cursor) -> None:
        """旧库迁移：为 bangumi_accounts 增加 private（收藏是否私有）。

        与 INI [bangumi(-*)] private 字段对齐；DEFAULT 0 即公开，与既有 INI 默认值一致。
        """
        self._ensure_columns(
            cursor,
            "bangumi_accounts",
            [("private", "BOOLEAN NOT NULL DEFAULT 0")],
            message="bangumi_accounts 已迁移：增加 private 列",
        )

    def _ensure_bangumi_accounts_enabled(self, cursor) -> None:
        """旧库迁移：为 bangumi_accounts 增加 enabled（是否参与任务同步）。

        与 is_primary（首选账号，user_name 为空时回退到它）职责分离：enabled
        控制账号是否参与同步，停用后该账号不被同步枚举命中，用于多账号场景
        下的临时停用。既有账号默认启用，与「已配置账号均参与同步」的既有行为
        一致。
        """
        self._ensure_columns(
            cursor,
            "bangumi_accounts",
            [("enabled", "BOOLEAN NOT NULL DEFAULT 1")],
            message="bangumi_accounts 已迁移：增加 enabled 列",
        )

    def _ensure_bangumi_accounts_sync_preferences(self, cursor) -> None:
        """旧库迁移：为 bangumi_accounts 增加 sync_preferences（账号独立同步偏好 JSON）。"""
        self._ensure_columns(
            cursor,
            "bangumi_accounts",
            [("sync_preferences", "TEXT NOT NULL DEFAULT '{}'")],
            message="bangumi_accounts 已迁移：增加 sync_preferences 列",
        )

    def _ensure_bangumi_accounts_primary(self, cursor) -> None:
        """将首选账号标志从 is_active 列迁移至 is_primary 列。

        首选账号（user_name 缺失时回退的默认账号）由 is_active 列承载，与
        enabled（停用）职责分离后改用 is_primary 列。迁移为既有库补齐
        is_primary 列、拷贝 is_active 数据后删除旧列，保证既有数据库无缝升级。

        idx_bangumi_accounts_active 索引建在 is_active 上，DROP COLUMN 前必须先
        删除该索引，否则会因索引引用被删列而失败。
        """
        added = self._ensure_columns(
            cursor,
            "bangumi_accounts",
            [("is_primary", "BOOLEAN NOT NULL DEFAULT 0")],
            message="bangumi_accounts 已迁移：is_active 列转换为 is_primary 列",
        )
        if not added:
            return
        cursor.execute("PRAGMA table_info(bangumi_accounts)")
        cols = {row[1] for row in cursor.fetchall()}
        if "is_active" not in cols:
            return
        # 旧索引建在 is_active 上，DROP COLUMN 前先删，否则会因引用被删列失败
        cursor.execute("DROP INDEX IF EXISTS idx_bangumi_accounts_active")
        cursor.execute(
            "UPDATE bangumi_accounts SET is_primary = is_active "
            "WHERE is_active IS NOT NULL"
        )
        try:
            cursor.execute("ALTER TABLE bangumi_accounts DROP COLUMN is_active")
            logger.info("bangumi_accounts 已迁移：删除旧列 is_active")
        except Exception as e:  # 旧版 SQLite 不支持 DROP COLUMN 时保留旧列
            logger.warning(f"bangumi_accounts 删除旧列 is_active 失败（可忽略）: {e}")

    def _ensure_tokens_encrypted(self, cursor) -> None:
        """一次性数据迁移：加密 DB 中的明文 token（access_token / refresh_token）。

        仓储层已改为写入即加密，此处仅处理迁移前已落库的历史明文。
        ``encrypt`` 幂等（已带 BGS1: 前缀则原样返回），``secret_key`` 为空时
        返回明文（不设迁移标记，下次启动重试）。
        """
        if self._tokens_encrypted_migrated:
            return
        try:
            from ..config_secret_crypto import PREFIX, _master_secret, encrypt

            # 统一通过 _master_secret() 取密钥，与仓储层加解密保持一致
            master = _master_secret()
            if not master:
                return

            # bangumi_accounts
            cursor.execute(
                "SELECT section_name, access_token, refresh_token FROM bangumi_accounts "
                "WHERE (access_token IS NOT NULL AND access_token != '' AND access_token NOT LIKE ?) "
                "OR (refresh_token IS NOT NULL AND refresh_token != '' AND refresh_token NOT LIKE ?)",
                (PREFIX + "%", PREFIX + "%"),
            )
            for section, at, rt in cursor.fetchall():
                new_at = encrypt(at or "", master=master)
                new_rt = encrypt(rt or "", master=master)
                cursor.execute(
                    "UPDATE bangumi_accounts SET access_token = ?, refresh_token = ? "
                    "WHERE section_name = ?",
                    (new_at, new_rt, section),
                )

            # trakt_config
            cursor.execute(
                "SELECT user_id, access_token, refresh_token FROM trakt_config "
                "WHERE (access_token IS NOT NULL AND access_token != '' AND access_token NOT LIKE ?) "
                "OR (refresh_token IS NOT NULL AND refresh_token != '' AND refresh_token NOT LIKE ?)",
                (PREFIX + "%", PREFIX + "%"),
            )
            for user_id, at, rt in cursor.fetchall():
                new_at = encrypt(at or "", master=master)
                new_rt = encrypt(rt or "", master=master)
                cursor.execute(
                    "UPDATE trakt_config SET access_token = ?, refresh_token = ? "
                    "WHERE user_id = ?",
                    (new_at, new_rt, user_id),
                )
            self._tokens_encrypted_migrated = True
        except Exception as e:
            logger.warning(f"token 加密迁移失败（将在下次启动重试）: {e}")

    def _ensure_sync_records_consumed(self, cursor) -> None:
        """消费标记关联表 schema：多对多（sync_record_id, run_id）。

        一条记录可被多个任务的多个 run 消费，互不覆盖（INSERT OR IGNORE）。
        开发阶段直接建新表，无旧库迁移；SQL 幂等（IF NOT EXISTS），
        重复执行安全。
        """
        # ① 关联表（多对多消费标记）
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_records_consumed (
                sync_record_id INTEGER NOT NULL,
                run_id         TEXT NOT NULL,
                PRIMARY KEY (sync_record_id, run_id)
            )
            """
        )
        # ② run_id 反查索引（clear_task 按 run_id 删、get_related_titles JOIN）
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_records_consumed_run_id "
            "ON sync_records_consumed(run_id)"
        )

    def _ensure_agent_runs_business_key(self, cursor) -> None:
        """旧库迁移：为 agent_runs 增加 business_key（业务键去重用）。"""
        self._ensure_columns(
            cursor,
            "agent_runs",
            [("business_key", "TEXT DEFAULT ''")],
            message="agent_runs 已迁移：增加 business_key 列",
        )

    def _ensure_agent_run_sync_records(self, cursor) -> None:
        """agent_run ↔ sync_record 关联表：多对一（N 条集级 record 关联 1 个剧集级 run）。

        与 agent_steps 的 FK 风格一致（run 删除时级联清理关联行）。
        sync_records 表不加字段，关联关系独立承载，避免污染通用同步记录表。
        SQL 幂等（IF NOT EXISTS），重复执行安全。
        """
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_run_sync_records (
                run_id         TEXT NOT NULL REFERENCES agent_runs(run_id)
                    ON DELETE CASCADE,
                sync_record_id INTEGER NOT NULL,
                decision       TEXT DEFAULT '',
                created_at     INTEGER NOT NULL,
                PRIMARY KEY (run_id, sync_record_id)
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_run_sync_records_record "
            "ON agent_run_sync_records(sync_record_id)"
        )

    def _migrate_agent_run_terminal_statuses(self, cursor) -> None:
        """旧库迁移：业务特化终态 applied/rejected 收敛为 succeeded。

        用户处理结果改由 pending_candidates（status + resolved_at）承载，
        agent_runs 回归通用框架、不再持有业务状态。幂等：首次迁移后
        重复执行影响 0 行。
        """
        cursor.execute(
            "UPDATE agent_runs SET status='succeeded' "
            "WHERE status IN ('applied', 'rejected')"
        )
        if cursor.rowcount > 0:
            logger.info(
                f"agent_runs 已迁移：{cursor.rowcount} 条 applied/rejected 收敛为 succeeded"
            )

    def _migrate_agent_run_no_suggestion(self, cursor) -> None:
        """旧库迁移：``no_suggestion`` 终态收敛为 ``succeeded``。

        「成功结束但未产出建议」不再是独立终态（它就是 succeeded，差异由
        ``stop_reason`` 承载）。遗留行必须迁移，否则既不在终态集合内
        （``cleanup_expired`` 清不掉、留孤儿行），也不在活性态内（不会被恢复扫描
        捞起）—— 处于两不管的死状态。幂等：首次迁移后重复执行影响 0 行。
        """
        cursor.execute(
            "UPDATE agent_runs SET status='succeeded' WHERE status='no_suggestion'"
        )
        if cursor.rowcount > 0:
            logger.info(
                f"agent_runs 已迁移：{cursor.rowcount} 条 no_suggestion 收敛为 succeeded"
            )

    def _ensure_sync_records_account_results(self, cursor) -> None:
        """旧库迁移：为 sync_records 增加 account_results（各 Bangumi 账号的同步结果）。

        一次同步可对应多个 Bangumi 账号，结果按账号以 JSON 文本记录，供同步
        记录详情按账号展示各账号的标记状态与失败原因。
        """
        self._ensure_columns(
            cursor,
            "sync_records",
            [("account_results", "TEXT DEFAULT ''")],
            message="sync_records 已迁移：增加 account_results 列",
        )

    def _ensure_agent_memory(self, cursor) -> None:
        """Agent 工作记忆 schema：主表 + 归档表 + 索引 + FTS5 + 同步触发器。

        FTS5 是 external content 表，触发器必须存在（否则 INSERT 后 FTS 不更新）。
        tokenizer 优先 trigram（中文子串匹配）；老 SQLite（< 3.34）不支持时降级
        默认 unicode61（整段 CJK 为一个 token，仅精确标题可命中）。
        """
        if self._agent_memory_migrated:
            return
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS agent_working_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_type TEXT NOT NULL,
                task_id TEXT NOT NULL,
                run_id TEXT NOT NULL UNIQUE,
                summary TEXT NOT NULL,
                full_text TEXT,
                outcome TEXT NOT NULL,
                tokens_used INTEGER,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS agent_working_memory_archive (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_type TEXT NOT NULL,
                task_id TEXT NOT NULL,
                run_id TEXT NOT NULL UNIQUE,
                summary TEXT NOT NULL,
                full_text TEXT,
                outcome TEXT NOT NULL,
                tokens_used INTEGER,
                created_at TEXT,
                archived_at TEXT DEFAULT (datetime('now'))
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_task "
            "ON agent_working_memory(task_type, task_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_created "
            "ON agent_working_memory(created_at)"
        )
        try:
            cursor.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS agent_memory_fts USING fts5("
                "task_type, summary, outcome, "
                "content='agent_working_memory', content_rowid='id', "
                "tokenize='trigram')"
            )
        except sqlite3.OperationalError:
            # SQLite < 3.34：trigram 不可用，降级默认分词器（中文子串匹配失效，
            # search_fts 关键词检索能力受限）——显式告警便于排查检索质量问题
            logger.warning(
                "当前 SQLite %s 不支持 trigram 分词器，agent_memory_fts 已降级为"
                "默认分词器：中文关键词检索能力受限（建议 SQLite >= 3.34）",
                sqlite3.sqlite_version,
            )
            cursor.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS agent_memory_fts USING fts5("
                "task_type, summary, outcome, "
                "content='agent_working_memory', content_rowid='id')"
            )
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS agent_memory_ai
            AFTER INSERT ON agent_working_memory BEGIN
                INSERT INTO agent_memory_fts(rowid, task_type, summary, outcome)
                VALUES (new.id, new.task_type, new.summary, new.outcome);
            END
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS agent_memory_ad
            AFTER DELETE ON agent_working_memory BEGIN
                INSERT INTO agent_memory_fts(agent_memory_fts, rowid, task_type, summary, outcome)
                VALUES ('delete', old.id, old.task_type, old.summary, old.outcome);
            END
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS agent_memory_au
            AFTER UPDATE ON agent_working_memory BEGIN
                INSERT INTO agent_memory_fts(agent_memory_fts, rowid, task_type, summary, outcome)
                VALUES ('delete', old.id, old.task_type, old.summary, old.outcome);
                INSERT INTO agent_memory_fts(rowid, task_type, summary, outcome)
                VALUES (new.id, new.task_type, new.summary, new.outcome);
            END
        """)
        self._agent_memory_migrated = True

    def _init_database(self) -> None:
        """初始化数据库"""
        conn = self._get_connection()
        cursor = conn.cursor()

        # 创建同步记录表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sync_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                user_name TEXT NOT NULL,
                title TEXT NOT NULL,
                ori_title TEXT,
                season INTEGER NOT NULL,
                episode INTEGER NOT NULL,
                subject_id TEXT,
                episode_id TEXT,
                status TEXT NOT NULL,
                message TEXT,
                source TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'episode',
                bgm_title TEXT DEFAULT '',
                match_method TEXT DEFAULT '',
                match_score REAL,
                match_platform TEXT DEFAULT '',
                match_trace TEXT DEFAULT '',
                run_id TEXT DEFAULT '',
                batch_id TEXT DEFAULT ''
            )
        """)

        self._ensure_sync_records_media_type(cursor)
        self._ensure_sync_records_bgm_title(cursor)
        self._ensure_sync_records_match_fields(cursor)
        self._ensure_sync_records_consumed(cursor)
        self._ensure_sync_records_link_fields(cursor)
        self._ensure_sync_records_account_results(cursor)

        # 创建 Trakt 配置表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trakt_config (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL UNIQUE,
                access_token TEXT NOT NULL,
                refresh_token TEXT,
                expires_at INTEGER,
                enabled BOOLEAN DEFAULT 1,
                sync_interval TEXT DEFAULT '0 */6 * * *',
                sync_filter_enabled BOOLEAN DEFAULT 1,
                last_sync_time INTEGER,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                auth_type TEXT DEFAULT 'oauth'
            )
        """)

        # 创建 Trakt 同步历史表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trakt_sync_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                trakt_item_id TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'episode')),
                watched_at INTEGER NOT NULL,
                synced_at INTEGER NOT NULL,
                UNIQUE(user_id, trakt_item_id, watched_at)
            )
        """)

        # 飞牛影视 trimmedia 同步去重表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS feiniu_sync_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fn_user_guid TEXT NOT NULL,
                item_guid TEXT NOT NULL,
                synced_at INTEGER NOT NULL,
                update_time_snapshot INTEGER,
                UNIQUE(fn_user_guid, item_guid)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS feiniu_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS announcement_read_state (
                announcement_id TEXT PRIMARY KEY,
                read_at DATETIME NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS in_app_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL DEFAULT 'sync_failed',
                title TEXT NOT NULL,
                body TEXT,
                ref_id INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                read_at DATETIME
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                request_title TEXT NOT NULL,
                request_ori_title TEXT DEFAULT '',
                request_season INTEGER DEFAULT 1,
                request_episode INTEGER DEFAULT 0,
                user_name TEXT DEFAULT '',
                source TEXT DEFAULT '',
                candidates_json TEXT DEFAULT '[]',
                trace_json TEXT DEFAULT '{}',
                status TEXT DEFAULT 'pending',
                confirmed_subject_id TEXT DEFAULT '',
                resolved_at DATETIME,
                sync_record_id INTEGER,
                business_key TEXT DEFAULT ''
            )
        """)
        self._ensure_pending_candidates_sync_record_id(cursor)
        self._ensure_pending_candidates_llm_columns(cursor)
        self._ensure_pending_candidates_business_key(cursor)

        # 待同步队列：Bangumi API 不可达时缓存已匹配的同步请求，API 恢复后补发
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_sync_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                user_name TEXT NOT NULL,
                title TEXT NOT NULL,
                season INTEGER DEFAULT 1,
                episode INTEGER DEFAULT 0,
                subject_id TEXT NOT NULL,
                episode_id TEXT,
                source TEXT DEFAULT '',
                media_type TEXT DEFAULT 'episode',
                payload_json TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                attempts INTEGER DEFAULT 0,
                last_attempt_at DATETIME,
                last_error TEXT,
                sync_record_id INTEGER
            )
        """)
        self._ensure_pending_sync_queue_sync_record_id(cursor)

        # Agent 通用会话表：agent_runs（一次会话状态机）+ agent_steps（span 可重放日志）
        # status 枚举：pending/processing/succeeded/failed/cancelled
        # （applied/rejected 已移除，用户处理结果由 pending_candidates 承载；
        #   exhausted 仅作 stop_reason，不作 status）
        # 时间列统一 epoch 秒整数（写入方显式写入，DEFAULT 0 占位）。
        # agent_runs 必须先于 agent_steps / agent_run_sync_records 创建（FK 引用 runs）。
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS agent_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL UNIQUE,
                task_type TEXT NOT NULL,
                sync_record_id INTEGER,
                business_key TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                stop_reason TEXT DEFAULT '',
                attempts INTEGER DEFAULT 0,
                total_attempts INTEGER DEFAULT 0,
                last_attempt_at INTEGER DEFAULT 0,
                last_error TEXT,
                total_tokens INTEGER DEFAULT 0,
                started_at INTEGER DEFAULT 0,
                ended_at INTEGER DEFAULT 0,
                created_at INTEGER DEFAULT 0
            )
        """)
        self._ensure_agent_runs_business_key(cursor)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS agent_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES agent_runs(run_id)
                    ON DELETE CASCADE,
                span_id TEXT NOT NULL,
                parent_id TEXT DEFAULT '',
                name TEXT NOT NULL,
                status TEXT DEFAULT 'ok',
                model TEXT DEFAULT '',
                tokens INTEGER DEFAULT 0,
                latency_ms INTEGER DEFAULT 0,
                tool_name TEXT DEFAULT '',
                input_summary TEXT DEFAULT '',
                error TEXT DEFAULT '',
                iteration INTEGER DEFAULT 0,
                sequence INTEGER DEFAULT 0,
                replay_delta TEXT DEFAULT '',
                started_at INTEGER DEFAULT 0,
                ended_at INTEGER DEFAULT 0
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_runs_sync_record_id "
            "ON agent_runs(sync_record_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status)"
        )
        # 业务键索引：部分唯一索引防在途重复 + 普通索引加速查询
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_runs_business_key_active "
            "ON agent_runs(business_key) "
            "WHERE status IN ('pending','processing') AND business_key != ''"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_runs_business_key "
            "ON agent_runs(business_key, status)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_steps_run_id ON agent_steps(run_id)"
        )
        # run ↔ sync_record 关联表（多对一），须在 agent_runs 之后创建（FK 引用）
        self._ensure_agent_run_sync_records(cursor)

        # Bangumi 账号（含 OAuth 令牌）：以「账号列表」为唯一真相源，
        # 取代散落在 INI 各 [bangumi-*] 段的配置。
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bangumi_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                section_name TEXT NOT NULL UNIQUE,
                username TEXT NOT NULL DEFAULT '',
                media_server_usernames TEXT NOT NULL DEFAULT '[]',
                auth_method TEXT NOT NULL DEFAULT 'manual',
                access_token TEXT,
                refresh_token TEXT,
                token_type TEXT DEFAULT 'Bearer',
                expires_at INTEGER,
                bangumi_user_id TEXT DEFAULT '',
                nickname TEXT DEFAULT '',
                avatar TEXT DEFAULT '',
                private BOOLEAN NOT NULL DEFAULT 0,
                is_primary BOOLEAN NOT NULL DEFAULT 0,
                enabled BOOLEAN NOT NULL DEFAULT 1,
                sync_preferences TEXT NOT NULL DEFAULT '{}',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
        """)
        self._ensure_bangumi_accounts_private(cursor)
        self._ensure_bangumi_accounts_enabled(cursor)
        self._ensure_bangumi_accounts_primary(cursor)
        self._ensure_bangumi_accounts_sync_preferences(cursor)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_bangumi_accounts_section "
            "ON bangumi_accounts(section_name)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_bangumi_accounts_primary "
            "ON bangumi_accounts(is_primary)"
        )

        # OAuth 授权过程中的 CSRF state（临时会话，带 TTL），替代临时 JSON 文件。
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS oauth_states (
                state TEXT PRIMARY KEY,
                section_name TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                redirect_uri TEXT NOT NULL DEFAULT '',
                code_verifier TEXT NOT NULL DEFAULT ''
            )
        """)
        # 兼容旧库：补充 provider（已存在则跳过）、redirect_uri 与 code_verifier 列
        # （redirect_uri 用于存发起授权时的 redirect_uri，回调时还原以保证
        # authorize 与 token 交换用同一 redirect_uri；code_verifier 用于 PKCE 校验）
        self._ensure_columns(
            cursor,
            "oauth_states",
            [
                ("provider", "TEXT NOT NULL DEFAULT ''"),
                ("redirect_uri", "TEXT NOT NULL DEFAULT ''"),
                ("code_verifier", "TEXT NOT NULL DEFAULT ''"),
            ],
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_oauth_states_expire "
            "ON oauth_states(expires_at)"
        )

        # 创建二级索引以加速常用查询
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_records_timestamp ON sync_records(timestamp)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_records_user_name ON sync_records(user_name)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_records_source ON sync_records(source)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_records_status ON sync_records(status)"
        )
        # 消费标记关联表索引已在 _ensure_sync_records_consumed 创建
        # （idx_sync_records_consumed_run_id → sync_records_consumed(run_id)）
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_trakt_sync_history_user_id ON trakt_sync_history(user_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_in_app_notifications_unread ON in_app_notifications(read_at)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_pending_candidates_status ON pending_candidates(status)"
        )
        # 删除旧的 4 元组唯一索引（对齐 business_key 去重后废弃）
        cursor.execute("DROP INDEX IF EXISTS idx_pending_candidates_dedup")
        # 部分唯一索引：同一 business_key 仅允许一个 pending 行（空 key 不参与约束，
        # 兼容老数据 / 手动沉淀）。去重键对齐 agent_runs 业务身份：
        # (user_name, normalize(title), season)
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_candidates_business_key_active "
            "ON pending_candidates(business_key) "
            "WHERE status = 'pending' AND business_key != ''"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_pending_sync_queue_status ON pending_sync_queue(status)"
        )
        # 迁移：拆分旧的单一去重索引，支持未匹配（subject_id=''）任务独立按剧集去重
        cursor.execute("DROP INDEX IF EXISTS idx_pending_sync_queue_dedup")
        # 部分唯一索引（已匹配）：同一用户同一集仅保留一条 pending 行
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_sync_queue_dedup_matched "
            "ON pending_sync_queue(user_name, subject_id, COALESCE(episode_id, ''), source) "
            "WHERE status = 'pending' AND subject_id != ''"
        )
        # 部分唯一索引（未匹配，待恢复后匹配补发）：按用户+标题+季集+来源+类型去重
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_sync_queue_dedup_unmatched "
            "ON pending_sync_queue(user_name, title, season, episode, source, media_type) "
            "WHERE status = 'pending' AND subject_id = ''"
        )
        # sync_record_id 反查索引：加速 mark_synced_by_sync_record_id 与
        # get_pending_candidate_by_sync_record_id（原为全表扫描）
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_pending_sync_queue_sync_record_id "
            "ON pending_sync_queue(sync_record_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_pending_candidates_sync_record_id "
            "ON pending_candidates(sync_record_id)"
        )

        # Agent 工作记忆（热表 + 归档冷表 + FTS5 + 同步触发器）
        self._ensure_agent_memory(cursor)

        # 旧库迁移：applied/rejected 业务特化终态收敛为 succeeded（幂等）
        self._migrate_agent_run_terminal_statuses(cursor)
        self._migrate_agent_run_no_suggestion(cursor)

        # 一次性数据迁移：加密历史明文 token（仓储层已改为写入即加密）
        self._ensure_tokens_encrypted(cursor)

        conn.commit()
        logger.info(f"数据库初始化完成: {self.db_path}")
        # 注意：backfill_historical_error_notifications 由 DatabaseManager facade
        # 在所有 repository 创建完成后调用（避免此处对 inbox_repository 的循环依赖）。

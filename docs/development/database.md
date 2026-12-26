---
title: 🗄️ 数据库仓储层
order: 5
---

# 🗄️ 数据库仓储层

`app/core/database/` 是基于标准库 `sqlite3` 的无 ORM 仓储层，默认路径为 `data/sync_records.db`。

## 连接与 PRAGMA

`DatabaseConnection`（`app/core/database/connection.py`）持有单例连接并通过锁串行化写操作，初始化时执行：

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=5000;
PRAGMA foreign_keys = ON;
```

## 表与 Repository 总览

`DatabaseManager`（`app/core/database/__init__.py`，单例 `database_manager`）作为 facade 聚合全部 11 个仓储文件 / 12 个 Repository，共管理 **19 张常规表 + 1 张 FTS5 虚拟表**：

| 表名 | Repository 文件 / 类 | 建表位置 | 说明 |
| --- | --- | --- | --- |
| `sync_records` | `sync_records.py` / `SyncRecordsRepository` | `connection.py` | 同步记录，含 `match_trace`、`match_method`、`match_score`、`match_platform`、`run_id`、`batch_id`、`account_results` |
| `sync_records_consumed` | `agent_memory.py`（共享连接事务） | `connection.py` | 消费标记多对多表 `(sync_record_id, run_id)`，防止 Summary 重复总结 |
| `pending_candidates` | `pending_candidates.py` / `PendingCandidatesRepository` | `connection.py` | 待确认候选；部分唯一索引 `idx_pending_candidates_business_key_active` 保证同业务键在途唯一 |
| `pending_sync_queue` | `pending_sync_queue.py` / `PendingSyncQueueRepository` | `connection.py` | Replay 待补发队列；`idx_pending_sync_queue_dedup` 唯一索引防重复入队 |
| `in_app_notifications` | `inbox.py` / `InboxRepository` | `connection.py` | 站内信（含未读索引 `idx_in_app_notifications_unread`） |
| `announcement_read_state` | `inbox.py` / `InboxRepository` | `connection.py` | 公告已读状态 |
| `trakt_config` | `trakt.py` / `TraktRepository` | `connection.py` | Trakt 多用户配置（含 `auth_type`、`sync_filter_enabled`） |
| `trakt_sync_history` | `trakt.py` / `TraktRepository` | `connection.py` | Trakt 同步去重历史 |
| `feiniu_sync_history` | `feiniu.py` / `FeiniuRepository` | `connection.py` | 飞牛同步去重历史 |
| `feiniu_meta` | `feiniu.py` / `FeiniuRepository` | `connection.py` | 飞牛元信息（如启动水位） |
| `bangumi_accounts` | `accounts.py` / `BangumiAccountRepository` | `connection.py` | Bangumi 账号与 OAuth 令牌（唯一真相源，含 `is_primary`、`enabled`、`private`） |
| `oauth_states` | `accounts.py` / `OAuthStateRepository` | `connection.py` | OAuth CSRF `state` 临时表（含 TTL、`redirect_uri`、`code_verifier`） |
| `blocked_rules` | `blocked_rules.py` / `BlockedRuleRepository` | 仓储 `_ensure_table()` | 标题屏蔽关键词统一表（合并原 INI 关键词与黑名单），`keyword_key` 唯一 |
| `llm_usage_logs` | `llm_usage.py` / `LLMUsageRepository` | 仓储 `_ensure_table()` | LLM 调用计量（`model`、`provider`、token 用量、延迟、状态；默认保留 365 天） |
| `agent_runs` | `agent_runs.py` / `AgentRunsRepository` | `connection.py` | 通用 Agent 会话状态机（`business_key` 部分唯一索引防在途重复） |
| `agent_steps` | `agent_runs.py` / `AgentRunsRepository` | `connection.py` | 会话 span 与 `replay_delta`，外键 `run_id` `ON DELETE CASCADE` |
| `agent_run_sync_records` | `agent_runs.py` / `AgentRunsRepository` | `connection.py` | `agent_runs ↔ sync_records` 多对一关联表，外键 `run_id` `ON DELETE CASCADE` |
| `agent_working_memory` | `agent_memory.py` / `AgentMemoryRepository` | `connection.py` | 工作记忆热层（`run_id` 唯一） |
| `agent_working_memory_archive` | `agent_memory.py` / `AgentMemoryRepository` | `connection.py` | 工作记忆冷层归档表 |
| `agent_memory_fts` | `agent_memory.py` / `AgentMemoryRepository` | `connection.py` | FTS5 外部内容虚拟表；优先 `trigram` 分词器（SQLite `< 3.34` 降级默认分词器并告警），经触发器 `agent_memory_ai`/`ad`/`au` 同步 |

::: warning 还原点替换后的建表补充
`blocked_rules` 与 `llm_usage_logs` 在各自 Repository 构造时建表，不在 `connection._init_database()` 中。`DatabaseManager.replace_database_file()` 在替换旧快照后会自动重调二者的 `_ensure_table()`；新增同类仓库时需同步加入该方法。
:::

## 增量迁移约定

表结构变更不使用外部迁移框架，而是在 `connection.py` 启动时幂等检测：

1. 在 `_init_database()` 的 `CREATE TABLE IF NOT EXISTS` 中加入新列（新库直接包含）。
2. 新增 `_ensure_xxx()` 或复用 `_ensure_columns(cursor, table, columns)`（内部查 `PRAGMA table_info` 并缓存进程级已检查标记，缺失则执行 `ALTER TABLE ADD COLUMN`）。

```python
def _ensure_sync_records_account_results(self, cursor) -> None:
    self._ensure_columns(
        cursor,
        "sync_records",
        [("account_results", "TEXT DEFAULT ''")],
        message="sync_records 已迁移：增加 account_results 列",
    )
```

## 关键索引与去重约束

- **在途唯一性**：`idx_agent_runs_business_key_active`（`status IN ('pending','processing') AND business_key != ''`）与 `idx_pending_candidates_business_key_active`（`status='pending' AND business_key != ''`）均使用部分唯一索引。
- **级联清理**：开启 `PRAGMA foreign_keys = ON` 后，删除 `agent_runs` 会级联删除对应的 `agent_steps` 与 `agent_run_sync_records`。
- **Agent 会话详情**：`agent_runs` 状态机、`replay_delta` 加密、`business_key` 复用策略、span 写入时序与断点续跑详见 [Agent 运行时与场景协议](./agent-runtime)。

## 读写与测试示例

```python
from app.core.database import database_manager

database_manager.log_sync_record(
    user_name="alice",
    title="测试番剧",
    ori_title=None,
    season=1,
    episode=1,
    status="success",
    source="emby",
    match_trace=trace.to_dict(),
)
records = database_manager.get_sync_records(user_name="alice", source="emby", limit=20)
```

测试中建议使用 `tmp_path` 创建临时 SQLite 并替换连接，勿操作仓库或本地真实 `data/sync_records.db`。

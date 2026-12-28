"""pending_sync_queue 待同步队列测试

验证：
1. enqueue 入队与去重（同 key upsert 而非插入新行）
2. fetch_pending 按 created_at 升序拉取
3. mark_synced / increment_attempts / mark_abandoned 状态流转
4. get_queue 分页与状态过滤
5. 不同 key 独立插入
6. 已 synced 的行不再被 upsert 命中（部分唯一索引仅覆盖 pending）
"""

import sqlite3
from pathlib import Path

from app.core.database import DatabaseManager


def _db_conn(dbm: DatabaseManager) -> sqlite3.Connection:
    """返回底层 sqlite3 连接（测试构造后必然非 None，显式收窄）"""
    conn = dbm._connection._conn
    assert conn is not None, "测试数据库连接未初始化"
    return conn


def _row_id(value: int | None) -> int:
    """显式收窄入队返回的行 id（测试前提：入队成功）"""
    assert value is not None, "入队应返回行 id"
    return value


def _record(dbm: DatabaseManager, row_id: int | None) -> dict:
    """读取待同步记录并显式收窄（测试前提：记录存在）"""
    record = dbm.get_pending_sync_record_by_id(_row_id(row_id))
    assert record is not None, "待同步记录应存在"
    return record


def _make_db(tmp_path: Path) -> DatabaseManager:
    """创建指向临时路径的 DatabaseManager 实例"""
    db_path = str(tmp_path / "test_pending_sync.db")
    return DatabaseManager(db_path)


def _make_payload(title: str = "测试番剧", episode: int = 1):
    return {
        "title": title,
        "season": 1,
        "episode": episode,
        "media_type": "episode",
        "release_date": "2024-01-01",
        "user_name": "user1",
        "source": "plex",
    }


class TestPendingSyncQueueEnqueue:
    """enqueue 入队与去重测试"""

    def test_inserts_new_on_first_call(self, tmp_path):
        """首次入队插入新行"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                reason="api_unreachable",
            )
            assert row_id is not None and row_id > 0

            stats = dbm.get_pending_sync_stats()
            assert stats["pending"] == 1
        finally:
            _db_conn(dbm).close()

    def test_upserts_on_duplicate_key(self, tmp_path):
        """同 key (user+subject+episode+source) 重复入队时更新而非插入新行"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                reason="api_unreachable",
                last_error="connect_error",
            )
            # 同 key 再次入队
            id2 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧-新",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(title="测试番剧-新"),
                reason="http_503",
                last_error="service unavailable",
            )
            # 应返回相同 id
            assert id1 == id2

            stats = dbm.get_pending_sync_stats()
            assert stats["pending"] == 1

            # 内容应已更新
            record = _record(dbm, id1)
            assert "测试番剧-新" in record["payload_json"]
            assert record["last_error"] == "service unavailable"
            # attempts 被重置为 0
            assert record["attempts"] == 0
        finally:
            _db_conn(dbm).close()

    def test_inserts_different_keys_independently(self, tmp_path):
        """不同 key 各自独立插入"""
        dbm = _make_db(tmp_path)
        try:
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=1,
                episode=1,
                subject_id="111",
                episode_id="e1",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧A"),
            )
            # 不同 subject_id
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧B",
                season=1,
                episode=1,
                subject_id="222",
                episode_id="e2",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧B"),
            )
            # 不同 user
            dbm.enqueue_pending_sync(
                user_name="user2",
                title="番剧A",
                season=1,
                episode=1,
                subject_id="111",
                episode_id="e1",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧A"),
            )
            stats = dbm.get_pending_sync_stats()
            assert stats["pending"] == 3
        finally:
            _db_conn(dbm).close()

    def test_upsert_does_not_touch_synced_rows(self, tmp_path):
        """已 synced 的行不影响 upsert（部分唯一索引仅覆盖 pending）"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            dbm.mark_pending_sync_synced(_row_id(row_id))

            # 同 key 再次入队（应插入新行，因为旧行已 synced）
            new_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            assert new_id != row_id
            assert dbm.count_pending_sync() == 1
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueFetch:
    """fetch_pending 拉取测试"""

    def test_fetch_returns_pending_only(self, tmp_path):
        """只返回 pending 状态"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=1,
                episode=1,
                subject_id="111",
                episode_id="e1",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧A"),
            )
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧B",
                season=1,
                episode=1,
                subject_id="222",
                episode_id="e2",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧B"),
            )
            # 把第一条标记为 synced
            dbm.mark_pending_sync_synced(_row_id(id1))

            records = dbm.fetch_pending_sync(limit=10)
            assert len(records) == 1
            assert records[0]["subject_id"] == "222"
        finally:
            _db_conn(dbm).close()

    def test_fetch_filters_by_max_attempts(self, tmp_path):
        """max_attempts 过滤超过重试次数的任务"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=1,
                episode=1,
                subject_id="111",
                episode_id="e1",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧A"),
            )
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧B",
                season=1,
                episode=1,
                subject_id="222",
                episode_id="e2",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧B"),
            )
            # 第一条累加 3 次 attempts
            for _ in range(3):
                dbm.increment_pending_sync_attempts(_row_id(id1), "test error")

            # max_attempts=3 应只返回 attempts<3 的（即第二条）
            records = dbm.fetch_pending_sync(limit=10, max_attempts=3)
            assert len(records) == 1
            assert records[0]["subject_id"] == "222"
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueStateTransitions:
    """状态流转测试"""

    def test_mark_synced(self, tmp_path):
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            assert dbm.mark_pending_sync_synced(_row_id(row_id)) is True

            stats = dbm.get_pending_sync_stats()
            assert stats["pending"] == 0
            assert stats["synced"] == 1
        finally:
            _db_conn(dbm).close()

    def test_increment_attempts(self, tmp_path):
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            assert (
                dbm.increment_pending_sync_attempts(_row_id(row_id), "fail 1") is True
            )
            assert (
                dbm.increment_pending_sync_attempts(_row_id(row_id), "fail 2") is True
            )

            record = _record(dbm, row_id)
            assert record["attempts"] == 2
            assert record["last_error"] == "fail 2"
        finally:
            _db_conn(dbm).close()

    def test_mark_abandoned(self, tmp_path):
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            assert (
                dbm.mark_pending_sync_abandoned(_row_id(row_id), "exceeded max") is True
            )

            stats = dbm.get_pending_sync_stats()
            assert stats["pending"] == 0
            assert stats["abandoned"] == 1
        finally:
            _db_conn(dbm).close()

    def test_delete_record(self, tmp_path):
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            assert dbm.delete_pending_sync_record(_row_id(row_id)) is True
            assert dbm.get_pending_sync_record_by_id(_row_id(row_id)) is None
            assert dbm.count_pending_sync() == 0
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueList:
    """get_queue 分页与过滤测试"""

    def test_pagination(self, tmp_path):
        dbm = _make_db(tmp_path)
        try:
            for i in range(5):
                dbm.enqueue_pending_sync(
                    user_name="user1",
                    title=f"番剧{i}",
                    season=1,
                    episode=i + 1,
                    subject_id=f"100{i}",
                    episode_id=f"e{i}",
                    source="plex",
                    media_type="episode",
                    payload=_make_payload(f"番剧{i}"),
                )
            # 把第一条标记为 synced
            result = dbm.get_pending_sync_queue(limit=2, offset=0, status=None)
            first_id = result["records"][0]["id"]
            dbm.mark_pending_sync_synced(first_id)

            # 第一页
            page1 = dbm.get_pending_sync_queue(limit=2, offset=0)
            assert page1["total"] == 5
            assert len(page1["records"]) == 2

            # 第二页
            page2 = dbm.get_pending_sync_queue(limit=2, offset=2)
            assert len(page2["records"]) == 2

            # 按 status 过滤
            synced_only = dbm.get_pending_sync_queue(
                limit=10, offset=0, status="synced"
            )
            assert synced_only["total"] == 1
            assert synced_only["records"][0]["status"] == "synced"

            pending_only = dbm.get_pending_sync_queue(
                limit=10, offset=0, status="pending"
            )
            assert pending_only["total"] == 4
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueSyncRecordId:
    """sync_record_id 关联字段测试

    阶段1.1：pending_sync_queue 增加 sync_record_id 列，用于补发回写 sync_records 状态。
    """

    def test_enqueue_writes_sync_record_id(self, tmp_path):
        """enqueue 接受 sync_record_id 参数并写入"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=99,
            )
            assert row_id is not None

            record = _record(dbm, row_id)
            assert record["sync_record_id"] == 99
        finally:
            _db_conn(dbm).close()

    def test_enqueue_without_sync_record_id_defaults_null(self, tmp_path):
        """不传 sync_record_id 时默认 NULL（旧数据兼容）"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            record = _record(dbm, row_id)
            assert record["sync_record_id"] is None
        finally:
            _db_conn(dbm).close()

    def test_upsert_refreshes_sync_record_id(self, tmp_path):
        """同 key 重复入队时刷新 sync_record_id 为最新值"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=100,
            )
            # 同 key 再次入队，sync_record_id 不同
            id2 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=200,
            )
            assert id1 == id2

            record = _record(dbm, id1)
            # 应为最新值 200
            assert record["sync_record_id"] == 200
        finally:
            _db_conn(dbm).close()

    def test_link_sync_record_id_by_soft_key(self, tmp_path):
        """link_pending_sync_to_record 按四元组软匹配回填"""
        dbm = _make_db(tmp_path)
        try:
            # 入队时不带 sync_record_id（模拟真实场景：先入队后写 sync_records）
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            # 验证初始为 None
            assert _record(dbm, row_id)["sync_record_id"] is None

            # 回填
            ok = dbm.link_pending_sync_to_record(
                user_name="user1",
                subject_id="123",
                episode_id="456",
                source="plex",
                sync_record_id=777,
            )
            assert ok is True

            record = _record(dbm, row_id)
            assert record["sync_record_id"] == 777
        finally:
            _db_conn(dbm).close()

    def test_link_returns_false_when_no_pending_row(self, tmp_path):
        """无匹配 pending 行时返回 False（已 synced 或不存在）"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
            )
            dbm.mark_pending_sync_synced(_row_id(row_id))

            # 已 synced，部分唯一索引不再覆盖，link 找不到 pending 行
            ok = dbm.link_pending_sync_to_record(
                user_name="user1",
                subject_id="123",
                episode_id="456",
                source="plex",
                sync_record_id=999,
            )
            assert ok is False
        finally:
            _db_conn(dbm).close()

    def test_fetch_pending_returns_sync_record_id(self, tmp_path):
        """fetch_pending 返回值包含 sync_record_id 字段"""
        dbm = _make_db(tmp_path)
        try:
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=55,
            )
            records = dbm.fetch_pending_sync(limit=10)
            assert len(records) == 1
            assert records[0]["sync_record_id"] == 55
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueMarkSyncedBySyncRecordId:
    """mark_synced_by_sync_record_id 测试

    阶段1.2：手动重试 queued 同步记录成功后，按 sync_record_id 清理
    pending_sync_queue 中的 pending 行，避免补发调度器重复捞起。
    """

    def test_marks_single_pending_row(self, tmp_path):
        """按 sync_record_id 清理对应的 pending 行"""
        dbm = _make_db(tmp_path)
        try:
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=42,
            )
            assert dbm.count_pending_sync() == 1

            affected = dbm.mark_pending_sync_synced_by_sync_record_id(42)
            assert affected == 1
            assert dbm.count_pending_sync() == 0

            stats = dbm.get_pending_sync_stats()
            assert stats["synced"] == 1
        finally:
            _db_conn(dbm).close()

    def test_returns_zero_when_no_match(self, tmp_path):
        """无匹配 sync_record_id 时返回 0（不报错）"""
        dbm = _make_db(tmp_path)
        try:
            affected = dbm.mark_pending_sync_synced_by_sync_record_id(999)
            assert affected == 0
        finally:
            _db_conn(dbm).close()

    def test_does_not_touch_synced_rows(self, tmp_path):
        """已 synced 的行不受影响（仅清理 pending）"""
        dbm = _make_db(tmp_path)
        try:
            row_id = dbm.enqueue_pending_sync(
                user_name="user1",
                title="测试番剧",
                season=1,
                episode=1,
                subject_id="123",
                episode_id="456",
                source="plex",
                media_type="episode",
                payload=_make_payload(),
                sync_record_id=42,
            )
            dbm.mark_pending_sync_synced(_row_id(row_id))

            # 已 synced，再次按 sync_record_id 清理应返回 0
            affected = dbm.mark_pending_sync_synced_by_sync_record_id(42)
            assert affected == 0
        finally:
            _db_conn(dbm).close()

    def test_does_not_touch_other_sync_record_ids(self, tmp_path):
        """只清理目标 sync_record_id，不影响其他行"""
        dbm = _make_db(tmp_path)
        try:
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=1,
                episode=1,
                subject_id="111",
                episode_id="e1",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧A"),
                sync_record_id=42,
            )
            dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧B",
                season=1,
                episode=1,
                subject_id="222",
                episode_id="e2",
                source="plex",
                media_type="episode",
                payload=_make_payload("番剧B"),
                sync_record_id=43,
            )

            affected = dbm.mark_pending_sync_synced_by_sync_record_id(42)
            assert affected == 1
            assert dbm.count_pending_sync() == 1
        finally:
            _db_conn(dbm).close()


class TestPendingSyncQueueUnmatchedDedup:
    """未匹配任务（subject_id=''，熔断窗口入队）独立按剧集去重"""

    def test_different_unmatched_episodes_coexist(self, tmp_path):
        """不同剧集的未匹配任务均可独立入队，不触发唯一索引冲突"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=2,
                episode=5,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("番剧A", episode=5),
                reason="api_unreachable_unmatched",
            )
            id2 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=2,
                episode=6,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("番剧A", episode=6),
                reason="api_unreachable_unmatched",
            )
            id3 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧B",
                season=1,
                episode=6,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("番剧B", episode=6),
                reason="api_unreachable_unmatched",
            )
            assert len({id1, id2, id3}) == 3
            assert dbm.count_pending_sync() == 3
        finally:
            _db_conn(dbm).close()

    def test_duplicate_unmatched_episode_upserts(self, tmp_path):
        """同一未匹配剧集重复入队时更新原行，不产生重复行"""
        dbm = _make_db(tmp_path)
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=2,
                episode=5,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("番剧A", episode=5),
                reason="api_unreachable_unmatched",
                sync_record_id=10,
            )
            id2 = dbm.enqueue_pending_sync(
                user_name="user1",
                title="番剧A",
                season=2,
                episode=5,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("番剧A", episode=5),
                reason="api_unreachable_unmatched",
                sync_record_id=11,
            )
            assert id1 == id2
            assert dbm.count_pending_sync() == 1
            rec = _record(dbm, id1)
            assert rec["sync_record_id"] == 11
            assert rec["subject_id"] == ""
        finally:
            _db_conn(dbm).close()

    def test_legacy_dedup_index_is_migrated(self, tmp_path):
        """旧库存在 idx_pending_sync_queue_dedup 时重新初始化应迁移为拆分索引"""
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE pending_sync_queue (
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
            """
        )
        conn.execute(
            "CREATE UNIQUE INDEX idx_pending_sync_queue_dedup "
            "ON pending_sync_queue(user_name, subject_id, COALESCE(episode_id, ''), source) "
            "WHERE status = 'pending'"
        )
        conn.commit()
        conn.close()

        dbm = DatabaseManager(str(db_path))
        try:
            id1 = dbm.enqueue_pending_sync(
                user_name="u",
                title="A",
                season=1,
                episode=1,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("A", episode=1),
            )
            id2 = dbm.enqueue_pending_sync(
                user_name="u",
                title="B",
                season=1,
                episode=2,
                subject_id="",
                episode_id=None,
                source="emby",
                media_type="episode",
                payload=_make_payload("B", episode=2),
            )
            assert id1 is not None and id2 is not None and id1 != id2
            assert dbm.count_pending_sync() == 2
        finally:
            _db_conn(dbm).close()

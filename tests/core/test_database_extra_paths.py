"""数据库补充路径：匹配字段回写、筛选、热力图缓存与待同步队列清理。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.core.database import DatabaseManager


def _make_db(tmp_path: Path) -> DatabaseManager:
    return DatabaseManager(str(tmp_path / "extra_paths.db"))


def _conn(db: DatabaseManager) -> sqlite3.Connection:
    conn = db._connection._conn
    assert conn is not None
    return conn


def test_update_sync_record_match_fields_partial_and_full(tmp_path):
    db = _make_db(tmp_path)
    try:
        rid = db.log_sync_record(
            user_name="u1",
            title="测试番剧",
            ori_title=None,
            season=1,
            episode=1,
            status="error",
            message="fail",
            source="plex",
        )
        assert rid is not None
        assert (
            db.update_sync_record_match_fields(
                rid,
                match_method="api_search",
                match_trace={"steps": [1, 2]},
                match_score=0.9,
                match_platform="plex",
            )
            is True
        )
        record = db.get_sync_record_by_id(rid)
        assert record is not None
        assert record["match_method"] == "api_search"
        assert record["match_score"] == 0.9
        assert record["match_platform"] == "plex"

        assert (
            db.update_sync_record_match_fields(rid, match_method="api_search") is True
        )
        assert db.update_sync_record_match_fields(rid) is False
        assert db.update_sync_record_match_fields(99999, match_method="x") is False
    finally:
        _conn(db).close()


def test_get_sync_records_source_and_match_filters(tmp_path):
    db = _make_db(tmp_path)
    try:
        rid = db.log_sync_record(
            user_name="u1",
            title="A",
            ori_title=None,
            season=1,
            episode=1,
            status="error",
            source="plex",
        )
        other = db.log_sync_record(
            user_name="u1",
            title="B",
            ori_title=None,
            season=1,
            episode=2,
            status="success",
            source="trakt",
        )
        assert rid is not None and other is not None
        db.update_sync_record_match_fields(
            rid, match_method="api_search", match_platform="plex"
        )

        filtered = db.get_sync_records(
            limit=10,
            source="plex",
            match_method="api_search",
            match_platform="plex",
        )
        assert filtered["total"] == 1
        assert filtered["records"][0]["title"] == "A"

        skipped_count = db.get_sync_records(limit=10, source="plex", skip_count=True)
        assert skipped_count["total"] == -1
        assert len(skipped_count["records"]) == 1

        none = db.get_sync_records(limit=10, match_platform="nonexistent")
        assert none["total"] == 0
    finally:
        _conn(db).close()


def test_get_heatmap_stats_caches_result(tmp_path):
    db = _make_db(tmp_path)
    try:
        db.log_sync_record(
            user_name="u1",
            title="A",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="plex",
        )
        first = db.get_heatmap_stats()
        second = db.get_heatmap_stats()
        assert isinstance(first, list)
        assert first is second
        assert sum(item["count"] for item in first) >= 1
    finally:
        _conn(db).close()


def test_pending_sync_update_error_message_and_cleanup(tmp_path):
    db = _make_db(tmp_path)
    try:
        ids = []
        for i in range(1, 4):
            row_id = db.enqueue_pending_sync(
                user_name="u1",
                title=f"T{i}",
                season=1,
                episode=i,
                subject_id=str(100 + i),
                episode_id=str(200 + i),
                source="plex",
                media_type="episode",
                payload={"title": f"T{i}", "season": 1, "episode": i},
            )
            assert row_id is not None
            ids.append(row_id)

        first, second, third = ids
        assert (
            db.update_pending_sync_error_message(first, "err1", user_name="other")
            is False
        )
        assert (
            db.update_pending_sync_error_message(first, "err1", user_name="u1") is True
        )
        rec = db.get_pending_sync_record_by_id(first)
        assert rec is not None and rec["last_error"] == "err1"

        conn = _conn(db)
        conn.execute(
            "UPDATE pending_sync_queue SET status='synced', created_at=datetime('now','-40 days') WHERE id=?",
            (first,),
        )
        conn.execute(
            "UPDATE pending_sync_queue SET status='abandoned', created_at=datetime('now','-40 days') WHERE id=?",
            (second,),
        )
        conn.execute(
            "UPDATE pending_sync_queue SET created_at=datetime('now','-40 days') WHERE id=?",
            (third,),
        )
        conn.commit()

        assert db.cleanup_pending_sync_queue(retention_days=0) == 0
        assert (
            db.cleanup_pending_sync_queue(retention_days=30, statuses=["pending"]) == 0
        )
        assert db.cleanup_pending_sync_queue(retention_days=30, statuses=[]) == 2

        assert db.get_pending_sync_record_by_id(first) is None
        assert db.get_pending_sync_record_by_id(second) is None
        assert db.get_pending_sync_record_by_id(third) is not None
    finally:
        _conn(db).close()

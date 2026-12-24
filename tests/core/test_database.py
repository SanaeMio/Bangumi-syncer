"""
DatabaseManager 测试。
"""

import sqlite3
from unittest.mock import patch

import pytest


def _record(row: dict | None) -> dict:
    """显式收窄可选查询结果（测试前提：目标记录存在）"""
    assert row is not None, "查询记录应存在"
    return row


class TestDatabaseManager:
    """测试 DatabaseManager 类。"""

    def test_database_init(self, temp_dir, reset_singletons):
        """测试数据库初始化。"""
        db_path = temp_dir / "test.db"

        from app.core.database import DatabaseManager

        # 在测试期间 patch 日志以避免输出
        with patch("app.core.database.logger"):
            db = DatabaseManager(str(db_path))

            assert db.db_path == db_path
            assert db_path.exists()

    def test_log_sync_record(self, temp_dir, reset_singletons):
        """测试记录同步日志。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 记录一条同步记录
            db.log_sync_record(
                user_name="test_user",
                title="测试动画",
                ori_title=None,
                season=1,
                episode=12,
                subject_id="123456",
                episode_id="789",
                status="success",
                message="Test message",
                source="custom",
            )

            # 验证记录已保存
            result = db.get_sync_records(limit=10)
            assert result["total"] == 1
            assert result["records"][0]["user_name"] == "test_user"
            assert result["records"][0]["title"] == "测试动画"
            assert result["records"][0]["season"] == 1
            assert result["records"][0]["episode"] == 12
            assert result["records"][0]["media_type"] == "episode"

    def test_log_sync_record_movie_media_type(self, temp_dir, reset_singletons):
        db_path = temp_dir / "movie.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            db.log_sync_record(
                user_name="u",
                title="剧场版",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
                media_type="movie",
            )
            r = _record(db.get_sync_record_by_id(1))
            assert r["media_type"] == "movie"

    def test_log_sync_record_stores_account_results(self, temp_dir, reset_singletons):
        """account_results 随同步记录落库并可被详情接口读回。"""
        import json

        db_path = temp_dir / "accounts.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            outcomes = [
                {
                    "section": "bangumi",
                    "username": "main",
                    "status": "success",
                    "message": "",
                    "primary": True,
                },
                {
                    "section": "bangumi-2",
                    "username": "alt",
                    "status": "failed",
                    "message": "API 不可达",
                    "primary": False,
                },
            ]
            db.log_sync_record(
                user_name="u",
                title="多账号动画",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
                source="custom",
                account_results=outcomes,
            )
            record = _record(db.get_sync_record_by_id(1))
            assert json.loads(record["account_results"]) == outcomes

    def test_log_sync_record_account_results_default_empty(
        self, temp_dir, reset_singletons
    ):
        """未传 account_results 时落库为空字符串，旧记录详情不应报错。"""
        db_path = temp_dir / "accounts_default.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            db.log_sync_record(
                user_name="u",
                title="单账号动画",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
                source="custom",
            )
            record = _record(db.get_sync_record_by_id(1))
            assert record["account_results"] == ""

    def test_migrate_adds_media_type_column(self, temp_dir, reset_singletons):
        """旧表无 media_type 时自动 ALTER 并回填"""
        db_path = temp_dir / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE sync_records (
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
                source TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """INSERT INTO sync_records
            (timestamp, user_name, title, ori_title, season, episode, subject_id, episode_id, status, message, source)
            VALUES ('2020-01-01', 'u', 't', NULL, 1, 1, NULL, NULL, 'success', '', 'custom')
            """
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        row = _record(db.get_sync_record_by_id(1))
        assert row["media_type"] == "episode"

    def test_migrate_adds_match_fields_columns(self, temp_dir, reset_singletons):
        """旧表缺匹配追踪字段时自动补齐 4 列"""
        db_path = temp_dir / "legacy_match_fields.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE sync_records (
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
                bgm_title TEXT DEFAULT ''
            )
            """
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        result = db.get_sync_records(limit=1)
        assert result["records"] == []
        cols = [
            row[1]
            for row in db._connection._get_connection().execute(
                "PRAGMA table_info(sync_records)"
            )
        ]
        for col in ("match_method", "match_score", "match_platform", "match_trace"):
            assert col in cols

    def test_migrate_adds_link_fields_columns(self, temp_dir, reset_singletons):
        """旧表缺 run_id/batch_id 时自动补齐 2 列"""
        db_path = temp_dir / "legacy_link_fields.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE sync_records (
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
                source TEXT NOT NULL
            )
            """
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        cols = [
            row[1]
            for row in db._connection._get_connection().execute(
                "PRAGMA table_info(sync_records)"
            )
        ]
        for col in ("run_id", "batch_id"):
            assert col in cols

    def test_migrate_adds_account_results_column(self, temp_dir, reset_singletons):
        """旧表缺 account_results 时自动补齐，既有记录仍可读（值为空串）"""
        db_path = temp_dir / "account_results_migration.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE sync_records (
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
                source TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """INSERT INTO sync_records
            (timestamp, user_name, title, ori_title, season, episode, subject_id, episode_id, status, message, source)
            VALUES ('2020-01-01', 'u', 't', NULL, 1, 1, NULL, NULL, 'success', '', 'custom')
            """
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        cols = [
            row[1]
            for row in db._connection._get_connection().execute(
                "PRAGMA table_info(sync_records)"
            )
        ]
        assert "account_results" in cols
        record = _record(db.get_sync_record_by_id(1))
        assert record["title"] == "t"
        assert record["account_results"] == ""

    def test_log_sync_record_stores_run_and_batch_context(
        self, temp_dir, reset_singletons
    ):
        """log_sync_record 将当前 run_id/batch_id 上下文写入记录"""
        db_path = temp_dir / "context.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager
            from app.core.logging import batch_log_context, sync_log_context

            db = DatabaseManager(str(db_path))
            with sync_log_context("sync_ctx_1"), batch_log_context("batch_ctx_1"):
                db.log_sync_record(
                    user_name="u",
                    title="番剧",
                    ori_title=None,
                    season=1,
                    episode=1,
                )
        record = _record(db.get_sync_record_by_id(1))
        assert record["run_id"] == "sync_ctx_1"
        assert record["batch_id"] == "batch_ctx_1"
        listed = db.get_sync_records(limit=10)["records"][0]
        assert listed["run_id"] == "sync_ctx_1"
        assert listed["batch_id"] == "batch_ctx_1"

    def test_log_sync_record_without_context_has_empty_link_fields(
        self, temp_dir, reset_singletons
    ):
        """无 run/batch 上下文时关联字段为空字符串"""
        db_path = temp_dir / "no_context.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            db.log_sync_record(
                user_name="u",
                title="番剧",
                ori_title=None,
                season=1,
                episode=1,
            )
            record = _record(db.get_sync_record_by_id(1))
        assert record["run_id"] == ""
        assert record["batch_id"] == ""

    def test_ensure_columns_adds_only_missing_columns(self, temp_dir, reset_singletons):
        """_ensure_columns 只补缺列，返回是否发生变更"""
        db_path = temp_dir / "helper_migration.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """CREATE TABLE sample_meta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            age INTEGER DEFAULT 0
            )"""
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseConnection

            db = DatabaseConnection(str(db_path))
            cursor = db._get_connection().cursor()
            # 一半已存在、一半缺失 → 只补缺列并返回 True
            changed = db._ensure_columns(
                cursor,
                "sample_meta",
                [
                    ("age", "INTEGER DEFAULT 0"),
                    ("note", "TEXT DEFAULT ''"),
                ],
            )
        assert changed is True
        cols = [
            row[1]
            for row in db._get_connection().execute("PRAGMA table_info(sample_meta)")
        ]
        assert cols == ["id", "name", "age", "note"]

    def test_ensure_columns_second_call_noop(self, temp_dir, reset_singletons):
        """列已补齐后再次调用：返回 False 且不再发 ALTER（幂等）"""
        db_path = temp_dir / "helper_idempotent.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE sample_meta (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseConnection

            db = DatabaseConnection(str(db_path))
            cursor = db._get_connection().cursor()
            db._ensure_columns(cursor, "sample_meta", [("note", "TEXT DEFAULT ''")])
            changed_twice = db._ensure_columns(
                cursor, "sample_meta", [("note", "TEXT DEFAULT ''")]
            )
        assert changed_twice is False
        cols = [
            row[1]
            for row in db._get_connection().execute("PRAGMA table_info(sample_meta)")
        ]
        assert cols == ["id", "note"]

    def test_ensure_columns_does_not_mark_migrated_when_alter_fails(
        self, temp_dir, reset_singletons
    ):
        """ALTER TABLE 失败时不得提前标记已迁移，后续仍应重试"""
        db_path = temp_dir / "helper_alter_fail.db"
        sqlite3.connect(str(db_path)).close()
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseConnection

            db = DatabaseConnection(str(db_path))
            cursor = db._get_connection().cursor()
            with pytest.raises(sqlite3.OperationalError):
                db._ensure_columns(
                    cursor, "missing_table", [("note", "TEXT DEFAULT ''")]
                )
            assert ("missing_table", "note") not in db._migrated_columns

    def test_get_sync_records_basic(self, temp_dir, reset_singletons):
        """测试基本获取同步记录。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加多条记录
            for i in range(5):
                db.log_sync_record(
                    user_name="test_user",
                    title=f"测试动画{i}",
                    ori_title=f"Test Anime {i}",
                    season=1,
                    episode=i + 1,
                    status="success",
                )

            # 获取记录
            result = db.get_sync_records(limit=10)

            assert result["total"] == 5
            assert len(result["records"]) == 5
            assert result["limit"] == 10
            assert result["offset"] == 0

    def test_get_sync_records_with_filters(self, temp_dir, reset_singletons):
        """测试带过滤条件获取同步记录。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加不同状态的记录
            db.log_sync_record(
                user_name="user1",
                title="动画1",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
            )
            db.log_sync_record(
                user_name="user1",
                title="动画2",
                ori_title=None,
                season=1,
                episode=1,
                status="error",
            )
            db.log_sync_record(
                user_name="user2",
                title="动画3",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
            )

            # 按状态过滤
            result = db.get_sync_records(status="success")
            assert result["total"] == 2

            # 按用户名过滤
            result = db.get_sync_records(user_name="user1")
            assert result["total"] == 2

            # 按来源过滤
            db.log_sync_record(
                user_name="user3",
                title="动画4",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
                source="plex",
            )
            result = db.get_sync_records(source_prefix="p")
            assert result["total"] == 1

    def test_get_sync_record_by_id(self, temp_dir, reset_singletons):
        """测试按 ID 获取同步记录。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加一条记录
            db.log_sync_record(
                user_name="test_user",
                title="测试动画",
                ori_title="Test Anime",
                season=1,
                episode=12,
                status="success",
            )

            # 按 ID 获取
            result = db.get_sync_record_by_id(1)
            assert result is not None
            assert result["user_name"] == "test_user"
            assert result["title"] == "测试动画"

            # 获取不存在的 ID
            result = db.get_sync_record_by_id(999)
            assert result is None

    def test_update_sync_record_status(self, temp_dir, reset_singletons):
        """测试更新同步记录状态。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加一条记录
            db.log_sync_record(
                user_name="test_user",
                title="测试动画",
                ori_title=None,
                season=1,
                episode=1,
                status="pending",
            )

            # 更新状态
            success = db.update_sync_record_status(1, "success", "Updated message")
            assert success is True

            # 验证更新
            result = _record(db.get_sync_record_by_id(1))
            assert result["status"] == "success"
            assert result["message"] == "Updated message"

            # 更新不存在的记录
            success = db.update_sync_record_status(999, "success")
            assert success is False

    def test_get_sync_stats(self, temp_dir, reset_singletons):
        """测试获取同步统计信息。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加多条记录
            db.log_sync_record(
                user_name="user1",
                title="动画1",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
            )
            db.log_sync_record(
                user_name="user1",
                title="动画2",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
            )
            db.log_sync_record(
                user_name="user2",
                title="动画3",
                ori_title=None,
                season=1,
                episode=1,
                status="error",
            )

            # 获取统计信息
            stats = db.get_sync_stats()

            assert stats["total_syncs"] == 3
            assert stats["success_syncs"] == 2
            assert stats["error_syncs"] == 1
            assert stats["success_rate"] == pytest.approx(66.67, rel=0.1)
            assert len(stats["user_stats"]) == 2

    def test_pagination(self, temp_dir, reset_singletons):
        """测试记录分页。"""
        db_path = temp_dir / "test.db"

        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

            # 添加多条记录
            for i in range(15):
                db.log_sync_record(
                    user_name="test_user",
                    title=f"动画{i}",
                    ori_title=None,
                    season=1,
                    episode=i + 1,
                    status="success",
                )

            # 测试分页
            result1 = db.get_sync_records(limit=5, offset=0)
            result2 = db.get_sync_records(limit=5, offset=5)
            result3 = db.get_sync_records(limit=5, offset=10)

            assert result1["total"] == 15
            assert len(result1["records"]) == 5
            assert len(result2["records"]) == 5
            assert len(result3["records"]) == 5

    def test_feiniu_sync_history_save_and_batch_query(self, temp_dir, reset_singletons):
        db_path = temp_dir / "fn.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            assert db.save_feiniu_sync_history("u1", "it1", 12345) is True
            synced = db.get_feiniu_synced_set(["u1"])
            assert ("u1", "it1") in synced
            assert ("u1", "it2") not in synced

    def test_feiniu_watermark_meta(self, temp_dir, reset_singletons):
        db_path = temp_dir / "fnwm.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            db.clear_feiniu_min_update_watermark()
            v1 = db.get_or_create_feiniu_min_update_watermark_ms()
            v2 = db.get_or_create_feiniu_min_update_watermark_ms()
            assert v1 == v2
            db.set_feiniu_min_update_watermark_now()
            v3 = db.get_or_create_feiniu_min_update_watermark_ms()
            assert v3 >= v1
            db.clear_feiniu_min_update_watermark()
            from app.core.database import FEINIU_MIN_UPDATE_WATERMARK_META_KEY

            assert db.get_feiniu_meta(FEINIU_MIN_UPDATE_WATERMARK_META_KEY) is None


class TestDatabaseDockerAndTrakt:
    """默认路径、legacy 迁移、Trakt CRUD 与部分异常分支。"""

    def test_database_auto_path_docker_migrates_legacy(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("DOCKER_CONTAINER", "1")
        legacy = tmp_path / "sync_records.db"
        conn = sqlite3.connect(str(legacy))
        conn.execute("CREATE TABLE IF NOT EXISTS t(i INTEGER)")
        conn.commit()
        conn.close()
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(None)
        assert db.db_path.resolve() == (tmp_path / "data" / "sync_records.db").resolve()
        assert (tmp_path / "data" / "sync_records.db").is_file()
        assert not legacy.exists()

    def test_database_auto_path_non_docker_migrates_legacy(self, tmp_path, monkeypatch):
        """直装环境：根目录存在旧 sync_records.db 时应自动迁移到 data/ 下"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DOCKER_CONTAINER", raising=False)
        legacy = tmp_path / "sync_records.db"
        conn = sqlite3.connect(str(legacy))
        conn.execute("CREATE TABLE IF NOT EXISTS t(i INTEGER)")
        conn.commit()
        conn.close()
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(None)
        assert db.db_path.resolve() == (tmp_path / "data" / "sync_records.db").resolve()
        assert (tmp_path / "data" / "sync_records.db").is_file()
        assert not legacy.exists()

    def test_database_auto_path_default_to_data_dir(self, tmp_path, monkeypatch):
        """无 legacy 文件时，默认路径应为 data/sync_records.db（Docker 与直装一致）"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DOCKER_CONTAINER", raising=False)
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(None)
        assert db.db_path.resolve() == (tmp_path / "data" / "sync_records.db").resolve()

    def test_database_auto_path_keeps_existing_when_legacy_present(
        self, tmp_path, monkeypatch
    ):
        """新路径已存在 db 时不迁移 legacy，避免覆盖现有用户的新数据"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DOCKER_CONTAINER", raising=False)
        legacy = tmp_path / "sync_records.db"
        legacy.write_text("legacy")
        new_dir = tmp_path / "data"
        new_dir.mkdir()
        new_db = new_dir / "sync_records.db"
        # 用真实空 SQLite 数据库占位（DatabaseManager 会尝试连接）
        conn = sqlite3.connect(str(new_db))
        conn.execute("CREATE TABLE IF NOT EXISTS t(i INTEGER)")
        conn.commit()
        conn.close()
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(None)
        assert db.db_path.resolve() == new_db.resolve()
        # 旧文件保留未动（未触发迁移）
        assert legacy.is_file()
        assert legacy.read_text() == "legacy"

    def test_trakt_save_insert_update_delete_and_list(self, temp_dir, reset_singletons):
        db_path = temp_dir / "trakt.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            now = 1_700_000_000
            assert (
                db.save_trakt_config(
                    {
                        "user_id": "u1",
                        "access_token": "t1",
                        "refresh_token": "r1",
                        "expires_at": now,
                        "enabled": True,
                        "sync_interval": "0 */6 * * *",
                        "last_sync_time": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                is True
            )
            row = db.get_trakt_config("u1")
            assert row is not None
            assert row["access_token"] == "t1"
            assert (
                db.save_trakt_config(
                    {
                        "user_id": "u1",
                        "access_token": "t2",
                        "refresh_token": "r1",
                        "expires_at": now,
                        "enabled": True,
                        "sync_interval": "0 */6 * * *",
                        "last_sync_time": 1,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                is True
            )
            assert _record(db.get_trakt_config("u1"))["access_token"] == "t2"
            assert db.delete_trakt_config("u1") is True
            assert db.get_trakt_config("u1") is None
            assert db.delete_trakt_config("u1") is False

    def test_trakt_configs_with_sync_enabled_and_history(
        self, temp_dir, reset_singletons
    ):
        db_path = temp_dir / "t2.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
            now = 1_700_000_001
            db.save_trakt_config(
                {
                    "user_id": "a",
                    "access_token": "x",
                    "refresh_token": None,
                    "expires_at": None,
                    "enabled": True,
                    "sync_interval": "0 */6 * * *",
                    "last_sync_time": None,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            db.save_trakt_config(
                {
                    "user_id": "b",
                    "access_token": "y",
                    "refresh_token": None,
                    "expires_at": None,
                    "enabled": False,
                    "sync_interval": "0 */6 * * *",
                    "last_sync_time": None,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            enabled = db.get_trakt_configs_with_sync_enabled()
            assert len(enabled) == 1
            assert enabled[0]["user_id"] == "a"
            assert (
                db.save_trakt_sync_history(
                    {
                        "user_id": "a",
                        "trakt_item_id": "episode:1",
                        "media_type": "episode",
                        "watched_at": 100,
                        "synced_at": 200,
                    }
                )
                is True
            )
            hist = db.get_trakt_sync_history("a", limit=10, offset=0)
            assert hist["total"] == 1
            assert db.get_last_sync_time("a") == 100
            assert db.get_last_sync_time("ghost") is None

    def test_trakt_token_encrypted_at_rest(self, temp_dir, reset_singletons):
        """Trakt token 写入后 DB 中为密文，读取时还原明文。"""
        with patch("app.core.database.logger"):
            with patch(
                "app.core.config_secret_crypto._master_secret",
                return_value="test-secret-key-for-trakt-token",
            ):
                from app.core.database import DatabaseManager

                db_path = temp_dir / "trakt_enc.db"
                db = DatabaseManager(str(db_path))
                now = 1_700_000_000
                db.save_trakt_config(
                    {
                        "user_id": "u1",
                        "access_token": "secret-at",
                        "refresh_token": "secret-rt",
                        "expires_at": now,
                        "enabled": True,
                        "sync_interval": "0 */6 * * *",
                        "last_sync_time": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                # 仓储层读取：明文
                row = _record(db.get_trakt_config("u1"))
                assert row["access_token"] == "secret-at"
                assert row["refresh_token"] == "secret-rt"
                # 直接查 DB：密文
                conn = db._connection._get_connection()
                raw = conn.execute(
                    "SELECT access_token, refresh_token FROM trakt_config WHERE user_id = ?",
                    ("u1",),
                ).fetchone()
                assert raw[0].startswith("BGS1:")
                assert raw[0] != "secret-at"
                assert raw[1].startswith("BGS1:")
                # get_trakt_configs_with_sync_enabled 也应解密
                enabled = db.get_trakt_configs_with_sync_enabled()
                assert enabled[0]["access_token"] == "secret-at"

    def test_update_trakt_config_fields_does_not_touch_tokens(
        self, temp_dir, reset_singletons
    ):
        """部分字段更新：只写白名单列，不覆盖既有 token（防并发旋转被旧值覆盖）"""
        with patch("app.core.database.logger"):
            with patch(
                "app.core.config_secret_crypto._master_secret",
                return_value="test-secret-key-for-trakt-token",
            ):
                from app.core.database import DatabaseManager

                db_path = temp_dir / "trakt_partial.db"
                db = DatabaseManager(str(db_path))
                now = 1_700_000_000
                db.save_trakt_config(
                    {
                        "user_id": "u1",
                        "access_token": "orig-at",
                        "refresh_token": "orig-rt",
                        "expires_at": now,
                        "enabled": True,
                        "sync_interval": "0 */6 * * *",
                        "last_sync_time": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )

                # 只更新非凭证字段，并尝试注入 token 列（应被白名单忽略）
                assert (
                    db.update_trakt_config_fields(
                        "u1",
                        {
                            "enabled": False,
                            "sync_interval": "0 */12 * * *",
                            "auth_type": "bearer",
                            "access_token": "EVIL-NEW-TOKEN",
                            "refresh_token": "EVIL-NEW-REFRESH",
                            "expires_at": 1,
                        },
                    )
                    is True
                )
                row = _record(db.get_trakt_config("u1"))
                assert row["enabled"] is False
                assert row["sync_interval"] == "0 */12 * * *"
                assert row["auth_type"] == "bearer"
                # token 列保持不变
                assert row["access_token"] == "orig-at"
                assert row["refresh_token"] == "orig-rt"
                assert row["expires_at"] == now

    def test_feiniu_watermark_invalid_meta_resets(self, temp_dir, reset_singletons):
        db_path = temp_dir / "wm_bad.db"
        with patch("app.core.database.logger"):
            from app.core.database import (
                FEINIU_MIN_UPDATE_WATERMARK_META_KEY,
                DatabaseManager,
            )

            db = DatabaseManager(str(db_path))
            db.set_feiniu_meta(FEINIU_MIN_UPDATE_WATERMARK_META_KEY, "not-a-number")
            v = db.get_or_create_feiniu_min_update_watermark_ms()
            assert isinstance(v, int)

    def test_log_sync_record_swallows_db_error(self, temp_dir, reset_singletons):
        db_path = temp_dir / "err.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        # 断开持久连接，让下次操作触发 sqlite3.connect 失败
        db._conn = None
        with patch("app.core.database.sqlite3.connect", side_effect=OSError("disk")):
            db.log_sync_record(
                user_name="u",
                title="t",
                ori_title=None,
                season=1,
                episode=1,
                status="success",
            )

    def test_get_sync_records_raises_on_query_error(self, temp_dir, reset_singletons):
        db_path = temp_dir / "q.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        # 断开持久连接，让下次操作触发 sqlite3.connect 失败
        db._conn = None
        with patch(
            "app.core.database.sqlite3.connect", side_effect=RuntimeError("bad")
        ):
            with pytest.raises(RuntimeError, match="bad"):
                db.get_sync_records()

    def test_update_sync_record_status_returns_false_on_db_error(
        self, temp_dir, reset_singletons
    ):
        db_path = temp_dir / "u.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))
        db._conn = None
        with patch("app.core.database.sqlite3.connect", side_effect=OSError("x")):
            assert db.update_sync_record_status(1, "ok") is False

    def test_error_sync_record_no_longer_creates_in_app_notification(
        self, temp_dir, reset_singletons
    ):
        """log_sync_record 移除隐式站内信副作用后，error 记录不再自动写站内信。

        站内信由 notification_service.notify() 显式触发，数据库层只负责记录 sync_records。
        """
        db_path = temp_dir / "inbox_notify.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        record_id = db.log_sync_record(
            user_name="tester",
            title="测试番剧",
            ori_title=None,
            season=1,
            episode=5,
            status="error",
            message="未找到番剧",
            source="custom",
        )
        assert record_id == 1

        # 副作用移除：不再自动写站内信
        assert db.list_in_app_notifications() == []

        # 显式调用 insert_notification 仍可正常写入
        db.insert_notification(
            "sync_failed",
            "同步失败：测试番剧 S1E5",
            "未找到番剧",
            ref_id=record_id,
        )
        notifs = db.list_in_app_notifications()
        assert len(notifs) == 1
        assert notifs[0]["type"] == "sync_failed"
        assert "测试番剧" in notifs[0]["title"]
        assert notifs[0]["ref_id"] == 1
        assert notifs[0]["read_at"] is None

    def test_inbox_read_state(self, temp_dir, reset_singletons):
        db_path = temp_dir / "inbox_read.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        # 站内信由 notification_service.notify() 显式创建，
        # 此处直接调用 insert_notification 模拟显式写入
        db.insert_notification("sync_failed", "同步失败：A S1E1", "e", ref_id=1)
        assert db.count_unread_notifications() == 1

        notif_id = db.list_in_app_notifications()[0]["id"]
        assert db.mark_notification_read(notif_id) is True
        assert db.count_unread_notifications() == 0

        assert db.mark_announcement_read("ann-a") is True
        assert "ann-a" in db.get_read_announcement_ids()
        assert db.mark_all_announcements_read(["ann-b", "ann-c"]) == 2

        db.insert_notification("sync_failed", "同步失败：B S1E2", "e2", ref_id=2)
        assert db.mark_all_notifications_read() == 1
        assert db.count_unread_notifications() == 0

    def test_backfill_historical_error_notifications_read(
        self, temp_dir, reset_singletons
    ):
        import sqlite3

        from app.core.database import (
            INBOX_ERROR_BACKFILL_META_KEY,
            DatabaseManager,
        )

        db_path = temp_dir / "inbox_backfill.db"
        with patch("app.core.database.logger"):
            db = DatabaseManager(str(db_path))

        db.delete_feiniu_meta(INBOX_ERROR_BACKFILL_META_KEY)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO sync_records
                (timestamp, user_name, title, ori_title, season, episode,
                 subject_id, episode_id, status, message, source, media_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "2026-01-01 10:00:00",
                    "u",
                    "旧番剧",
                    None,
                    1,
                    3,
                    None,
                    None,
                    "error",
                    "历史失败",
                    "test",
                    "episode",
                ),
            )
            conn.commit()

        assert db.backfill_historical_error_notifications() == 1
        notifs = db.list_in_app_notifications()
        assert len(notifs) == 1
        assert notifs[0]["read_at"] is not None
        assert notifs[0]["ref_id"] == 1
        assert db.backfill_historical_error_notifications() == 0

    def test_update_sync_record_status_marks_notification_read(
        self, temp_dir, reset_singletons
    ):
        db_path = temp_dir / "inbox_link.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        record_id = db.log_sync_record(
            user_name="u",
            title="联动番剧",
            ori_title=None,
            season=1,
            episode=1,
            status="error",
            message="fail",
            source="test",
        )
        assert record_id is not None
        # 显式创建站内信（关联 sync_records.id）
        db.insert_notification(
            "sync_failed",
            "同步失败：联动番剧 S1E1",
            "fail",
            ref_id=record_id,
        )
        assert db.count_unread_notifications() == 1
        assert db.update_sync_record_status(record_id, "success", "ok") is True
        assert db.count_unread_notifications() == 0

    def test_mark_notification_group_read(self, temp_dir, reset_singletons):
        db_path = temp_dir / "inbox_group.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        # 显式创建两条同标题站内信，模拟 notification_service.notify() 写入
        db.insert_notification("sync_failed", "同步失败：组内番剧 S1E1", "e1", ref_id=1)
        db.insert_notification("sync_failed", "同步失败：组内番剧 S1E2", "e2", ref_id=2)
        assert db.count_unread_notifications() == 2
        first_id = db.list_in_app_notifications()[0]["id"]
        assert db.mark_notification_group_read(first_id) == 2
        assert db.count_unread_notifications() == 0


class TestSyncRecordsListNoMatchTrace:
    """列表查询不再返回 match_trace（改动 A）"""

    def test_get_sync_records_list_has_no_match_trace(self, temp_dir, reset_singletons):
        """get_sync_records 列表结果不含 match_trace 字段"""
        db_path = temp_dir / "list_no_trace.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="标题",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
            match_trace={"phase": "custom_mapping", "hit": True},
        )
        result = db.get_sync_records(limit=10)
        assert result["total"] == 1
        record = result["records"][0]
        assert "match_trace" not in record
        # 其余 match_* 字段仍在
        assert record["match_method"] == ""

    def test_get_match_records_list_has_no_match_trace(
        self, temp_dir, reset_singletons
    ):
        """get_match_records 列表结果不含 match_trace 字段"""
        db_path = temp_dir / "match_no_trace.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="标题",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
            match_method="api_search",
            match_score=0.92,
            match_platform="TV",
            match_trace={"phase": "api_search", "candidates": [{"id": 1}]},
        )
        result = db.get_match_records(limit=10)
        assert result["total"] == 1
        record = result["records"][0]
        assert "match_trace" not in record
        assert record["match_method"] == "api_search"
        assert record["match_score"] == 0.92
        assert record["match_platform"] == "TV"

    def test_get_sync_record_by_id_still_has_match_trace(
        self, temp_dir, reset_singletons
    ):
        """详情查询仍返回完整 match_trace"""
        db_path = temp_dir / "detail_has_trace.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        record_id = db.log_sync_record(
            user_name="u",
            title="标题",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
            match_trace={"phase": "custom_mapping", "hit": True},
        )
        assert record_id is not None
        detail = db.get_sync_record_by_id(record_id)
        assert detail is not None
        assert "match_trace" in detail
        assert "custom_mapping" in detail["match_trace"]


class TestCleanupOldRecords:
    """retention 自动清理（改动 C）"""

    def test_cleanup_removes_old_records(self, temp_dir, reset_singletons):
        """清理超过保留天数的记录"""
        db_path = temp_dir / "cleanup_old.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="旧记录",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
        )
        # 将 timestamp 改为 40 天前
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE sync_records SET timestamp = datetime('now', '-40 days')"
            )
            conn.commit()

        deleted = db.cleanup_old_records(30)
        assert deleted == 1
        result = db.get_sync_records(limit=10)
        assert result["total"] == 0

    def test_cleanup_keeps_recent_records(self, temp_dir, reset_singletons):
        """保留期内的记录不被清理"""
        db_path = temp_dir / "cleanup_keep.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="新记录",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
        )
        # 5 天前的记录，retention=30 不应清理
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE sync_records SET timestamp = datetime('now', '-5 days')"
            )
            conn.commit()

        deleted = db.cleanup_old_records(30)
        assert deleted == 0
        result = db.get_sync_records(limit=10)
        assert result["total"] == 1

    def test_cleanup_zero_retention_does_nothing(self, temp_dir, reset_singletons):
        """retention_days <= 0 时不清理（永不清理语义）"""
        db_path = temp_dir / "cleanup_zero.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="远古记录",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
        )
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE sync_records SET timestamp = datetime('now', '-365 days')"
            )
            conn.commit()

        # retention=0 不清理
        assert db.cleanup_old_records(0) == 0
        # 负数也不清理
        assert db.cleanup_old_records(-1) == 0
        result = db.get_sync_records(limit=10)
        assert result["total"] == 1

    def test_cleanup_removes_orphan_assoc_rows(self, temp_dir, reset_singletons):
        """清理旧记录时，关联表 sync_records_consumed 孤儿行一并清除。

        DELETE sync_records 后关联表残留指向已删记录的消费标记，
        表体积膨胀。级联清理避免孤儿行积累。
        """
        db_path = temp_dir / "cleanup_orphan.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        r1 = db.log_sync_record(
            user_name="u",
            title="旧记录",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
        )
        assert r1 is not None
        from app.models.memory import MemoryEntry

        db.memory.store_and_mark(
            MemoryEntry(
                task_type="summary",
                task_id="summary-daily",
                run_id="run-1",
                summary="s",
            ),
            [r1],
        )
        # 将记录改为 40 天前 → 触发清理
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE sync_records SET timestamp = datetime('now', '-40 days')"
            )
            conn.commit()

        db.cleanup_old_records(30)

        # 关联表无孤儿行（记录已删，消费标记应一并清掉）
        with sqlite3.connect(str(db_path)) as conn:
            orphan = conn.execute(
                "SELECT COUNT(*) FROM sync_records_consumed"
            ).fetchone()[0]
        assert orphan == 0

    def test_cleanup_facade_forwards(self, temp_dir, reset_singletons):
        """DatabaseManager facade 正确转发 cleanup_old_records"""
        db_path = temp_dir / "cleanup_facade.db"
        with patch("app.core.database.logger"):
            from app.core.database import DatabaseManager

            db = DatabaseManager(str(db_path))

        db.log_sync_record(
            user_name="u",
            title="facade 旧记录",
            ori_title=None,
            season=1,
            episode=1,
            status="success",
            source="test",
        )
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE sync_records SET timestamp = datetime('now', '-100 days')"
            )
            conn.commit()

        # 通过 facade 调用，retention=50 应清理 100 天前的记录
        deleted = db.cleanup_old_records(50)
        assert deleted == 1
        result = db.get_sync_records(limit=10)
        assert result["total"] == 0

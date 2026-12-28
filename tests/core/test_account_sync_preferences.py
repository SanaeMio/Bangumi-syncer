"""账号级同步偏好、旧库迁移、免解密轻读、人工纠正缓存与 API 测试。"""

from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.bangumi_accounts import router as accounts_router
from app.api.deps import get_current_user_flexible
from app.api.region_overrides import router as overrides_router
from app.core import accounts as accounts_mod
from app.core.database import DatabaseManager


@pytest.fixture
def isolated_db(tmp_path, reset_singletons):
    db_path = tmp_path / "prefs_test.db"
    with patch("app.core.database.logger"):
        mgr = DatabaseManager(str(db_path))
        yield mgr


@pytest.fixture
def api_client(isolated_db):
    app = FastAPI()
    app.include_router(accounts_router)
    app.include_router(overrides_router)
    app.dependency_overrides[get_current_user_flexible] = lambda: {"username": "admin"}

    with (
        patch.object(accounts_mod, "database_manager", isolated_db),
        patch("app.api.region_overrides.database_manager", isolated_db),
        patch(
            "app.services.sync_service.sync_service.invalidate_match_cache"
        ) as mock_inv,
    ):
        client = TestClient(app)
        yield client, isolated_db, mock_inv


class TestDatabaseMigrationAndLightRead:
    def test_old_db_migration_adds_sync_preferences_column(self, tmp_path):
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE bangumi_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                section_name TEXT UNIQUE NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                media_server_usernames TEXT NOT NULL DEFAULT '[]',
                auth_method TEXT NOT NULL DEFAULT 'manual',
                access_token TEXT NOT NULL DEFAULT '',
                refresh_token TEXT NOT NULL DEFAULT '',
                token_type TEXT NOT NULL DEFAULT 'Bearer',
                expires_at INTEGER,
                bangumi_user_id TEXT NOT NULL DEFAULT '',
                nickname TEXT NOT NULL DEFAULT '',
                avatar TEXT NOT NULL DEFAULT '',
                private INTEGER NOT NULL DEFAULT 0,
                is_primary INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            "INSERT INTO bangumi_accounts (section_name, username, access_token) "
            "VALUES ('bangumi-old', 'olduser', 'tok123')"
        )
        conn.commit()
        conn.close()

        with patch("app.core.database.logger"):
            mgr = DatabaseManager(str(db_path))
        got = mgr.get_bangumi_account("bangumi-old")
        assert got is not None
        assert got["sync_preferences"] == {}

    def test_list_account_sync_prefs_never_calls_decrypt(self, tmp_path):
        db_path = tmp_path / "enc.db"
        with (
            patch("app.core.database.logger"),
            patch(
                "app.core.config_secret_crypto._master_secret",
                return_value="test-secret-for-no-decrypt",
            ),
        ):
            mgr = DatabaseManager(str(db_path))
            mgr.save_bangumi_account(
                {
                    "section_name": "bangumi-a",
                    "username": "user_a",
                    "media_server_usernames": ["plex-a"],
                    "access_token": "secret-token-value",
                    "refresh_token": "secret-refresh-value",
                    "sync_preferences": {
                        "allowed_regions": ["jp"],
                        "enable_real_action": True,
                    },
                    "enabled": True,
                }
            )
            with patch(
                "app.core.config_secret_crypto.decrypt",
                side_effect=AssertionError("轻读路径不得调用 decrypt"),
            ):
                rows = mgr.list_bangumi_account_sync_prefs()

        assert len(rows) == 1
        assert rows[0]["section_name"] == "bangumi-a"
        assert rows[0]["has_token"] is True
        assert rows[0]["sync_preferences"] == {
            "allowed_regions": ["jp"],
            "enable_real_action": True,
        }
        assert "access_token" not in rows[0]

    def test_oauth_token_update_preserves_sync_preferences(self, isolated_db):
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-oauth",
                "username": "oauth_user",
                "media_server_usernames": ["u1"],
                "access_token": "old-tok",
                "sync_preferences": {"allowed_regions": ["jp", "kr"]},
            }
        )
        assert isolated_db.update_bangumi_account_token(
            "bangumi-oauth",
            {
                "access_token": "new-tok",
                "refresh_token": "new-rt",
                "expires_at": 123456,
            },
        )
        got = isolated_db.get_bangumi_account("bangumi-oauth")
        assert got is not None
        assert got["access_token"] == "new-tok"
        assert got["sync_preferences"] == {"allowed_regions": ["jp", "kr"]}


class TestPreferencesNormalizationAndResolution:
    def test_empty_list_overrides_global_while_none_inherits(self):
        norm = accounts_mod.normalize_account_sync_preferences(
            {
                "allowed_regions": [],
                "enable_real_action": None,
                "movie_mark_subject_completed": "false",
                "unknown_key": 123,
            }
        )
        assert norm == {"allowed_regions": [], "movie_mark_subject_completed": False}

        global_prefs = accounts_mod.AccountSyncPreferences(
            movie_playback_start_mark_watching=True,
            movie_mark_subject_completed=True,
            anime_mark_subject_completed=False,
            enable_real_action=True,
            allowed_regions=("jp",),
        )
        resolved = accounts_mod.resolve_account_sync_preferences(
            {"sync_preferences": norm}, global_prefs
        )
        assert resolved.allowed_regions == ()
        assert resolved.movie_mark_subject_completed is False
        assert resolved.enable_real_action is True
        assert resolved.overrides == frozenset(
            {"allowed_regions", "movie_mark_subject_completed"}
        )

    def test_save_account_preserves_sync_prefs_when_omitted_or_none_and_clears_on_empty_dict(
        self, isolated_db
    ):
        assert isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-keep",
                "username": "keep_user",
                "media_server_usernames": ["u1"],
                "access_token": "tok-1",
                "sync_preferences": {"allowed_regions": ["jp"]},
            }
        )
        # 缺省 sync_preferences 字段时保留原值
        assert isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-keep",
                "username": "keep_user",
                "media_server_usernames": ["u1"],
                "access_token": "tok-2",
            }
        )
        got = isolated_db.get_bangumi_account("bangumi-keep")
        assert got is not None
        assert got["access_token"] == "tok-2"
        assert got["sync_preferences"] == {"allowed_regions": ["jp"]}

        # 显式传 None 时也保留原值
        assert isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-keep",
                "username": "keep_user",
                "media_server_usernames": ["u1"],
                "access_token": "tok-3",
                "sync_preferences": None,
            }
        )
        got = isolated_db.get_bangumi_account("bangumi-keep")
        assert got is not None
        assert got["access_token"] == "tok-3"
        assert got["sync_preferences"] == {"allowed_regions": ["jp"]}

        # 显式传空字典 {} 时清空偏好
        assert isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-keep",
                "username": "keep_user",
                "media_server_usernames": ["u1"],
                "access_token": "tok-4",
                "sync_preferences": {},
            }
        )
        got = isolated_db.get_bangumi_account("bangumi-keep")
        assert got is not None
        assert got["access_token"] == "tok-4"
        assert got["sync_preferences"] == {}

    def test_oauth_persist_token_preserves_sync_preferences(self, isolated_db):
        from app.services.bangumi.auth import BangumiAuthService

        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-42",
                "username": "alice",
                "bangumi_user_id": "42",
                "media_server_usernames": ["plex-alice"],
                "auth_method": "oauth",
                "access_token": "old-access",
                "refresh_token": "old-refresh",
                "sync_preferences": {
                    "allowed_regions": ["jp"],
                    "enable_real_action": True,
                },
            }
        )
        svc = BangumiAuthService()
        with (
            patch.object(accounts_mod, "database_manager", isolated_db),
            patch.object(
                svc,
                "_fetch_me_info",
                return_value={"id": 42, "username": "alice", "nickname": "Alice"},
            ),
        ):
            svc._persist_token(
                {
                    "user_id": 42,
                    "access_token": "new-access",
                    "refresh_token": "new-refresh",
                    "expires_in": 3600,
                },
                section="bangumi-42",
            )
        got = isolated_db.get_bangumi_account("bangumi-42")
        assert got is not None
        assert got["access_token"] == "new-access"
        assert got["sync_preferences"] == {
            "allowed_regions": ["jp"],
            "enable_real_action": True,
        }

    def test_resolve_user_prefs_skips_tokenless_and_narrows_real_override(
        self, isolated_db
    ):
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-jp",
                "username": "jp_user",
                "media_server_usernames": ["shared"],
                "access_token": "valid-tok",
                "enabled": True,
                "sync_preferences": {
                    "allowed_regions": ["jp"],
                    "enable_real_action": True,
                },
            }
        )
        # 无令牌或空用户名账号即使启用也不应拉宽 union_allowed_regions
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-notok",
                "username": "notok_user",
                "media_server_usernames": ["shared"],
                "access_token": "",
                "enabled": True,
                "sync_preferences": {"allowed_regions": []},
            }
        )
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-noname",
                "username": "",
                "media_server_usernames": ["shared"],
                "access_token": "some-tok",
                "enabled": True,
                "sync_preferences": {"allowed_regions": []},
            }
        )
        with patch.object(accounts_mod, "database_manager", isolated_db):
            resolved = accounts_mod.resolve_user_sync_preferences("shared")
        assert list(resolved.per_section.keys()) == ["bangumi-jp"]
        assert resolved.union_allowed_regions == ("jp",)

        # 仅覆写 enable_real_action=True（无地区限制）不应触发慢路径
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-jp",
                "username": "jp_user",
                "media_server_usernames": ["shared"],
                "access_token": "valid-tok",
                "enabled": True,
                "sync_preferences": {"enable_real_action": True},
            }
        )
        with patch.object(accounts_mod, "database_manager", isolated_db):
            resolved_true = accounts_mod.resolve_user_sync_preferences("shared")
        assert resolved_true.needs_subject_filter is False

        # 显式覆写 enable_real_action=False 仍需进入过滤判定
        isolated_db.save_bangumi_account(
            {
                "section_name": "bangumi-jp",
                "username": "jp_user",
                "media_server_usernames": ["shared"],
                "access_token": "valid-tok",
                "enabled": True,
                "sync_preferences": {"enable_real_action": False},
            }
        )
        with patch.object(accounts_mod, "database_manager", isolated_db):
            resolved_false = accounts_mod.resolve_user_sync_preferences("shared")
        assert resolved_false.needs_subject_filter is True

    def test_region_override_cache_consistent_after_invalidate(self, isolated_db):
        repo = isolated_db._region_overrides
        repo.invalidate_cache()
        saved = repo.set_override("555", "cn", "国漫")
        assert saved["region"] == "cn"
        assert repo.get_region("555") == "cn"

        repo.invalidate_cache()
        assert repo.get_region("555") == "cn"

        assert repo.delete_override("555") is True
        assert repo.get_region("555") is None
        repo.invalidate_cache()
        assert repo.get_region("555") is None


class TestAccountsAndOverridesAPI:
    def test_bulk_upsert_and_preserve_when_none(self, api_client):
        client, _db, _mock_inv = api_client
        resp = client.post(
            "/api/bangumi/accounts/bulk",
            json={
                "accounts": [
                    {
                        "username": "alice",
                        "access_token": "A" * 24,
                        "media_server_usernames": ["shared"],
                        "sync_preferences": {
                            "allowed_regions": ["jp"],
                            "enable_real_action": True,
                        },
                    }
                ]
            },
        )
        assert resp.status_code == 200
        section = resp.json()["data"][0]["section_name"]

        # sync_preferences 省略（None）时保留已有值
        resp2 = client.post(
            "/api/bangumi/accounts",
            json={
                "section_name": section,
                "username": "alice",
                "media_server_usernames": ["shared"],
                "private": True,
            },
        )
        assert resp2.status_code == 200
        listed = client.get("/api/bangumi/accounts").json()["data"]
        assert listed[0]["private"] is True
        assert listed[0]["sync_preferences"] == {
            "allowed_regions": ["jp"],
            "enable_real_action": True,
        }

    def test_region_override_repository_cache_and_api_crud(self, api_client):
        client, db, mock_inv = api_client

        # 无效输入校验
        assert (
            client.put("/api/region-overrides/abc", json={"region": "jp"}).status_code
            == 400
        )
        assert (
            client.put("/api/region-overrides/0", json={"region": "jp"}).status_code
            == 400
        )
        assert (
            client.put("/api/region-overrides/²", json={"region": "jp"}).status_code
            == 400
        )
        assert (
            client.put(
                "/api/region-overrides/12345", json={"region": "mars"}
            ).status_code
            == 400
        )

        # PUT -> GET -> O(1) 缓存命中（前导零归一化为标准正整数字符串）
        put_resp = client.put(
            "/api/region-overrides/00424786",
            json={"region": "jp", "bgm_title": "DOUGRAM"},
        )
        assert put_resp.status_code == 200
        put_data = put_resp.json()["data"]
        assert put_data["subject_id"] == "424786"
        assert put_data["bgm_title"] == "DOUGRAM"
        assert isinstance(put_data["updated_at"], int)
        assert put_data["updated_at"] > 0
        assert db.get_subject_region_override("424786") == "jp"
        assert mock_inv.call_count == 1

        # 空 bgm_title 更新时保留原有标题并返回最新时间戳
        upd_resp = client.put(
            "/api/region-overrides/424786",
            json={"region": "cn", "bgm_title": ""},
        )
        assert upd_resp.status_code == 200
        upd_data = upd_resp.json()["data"]
        assert upd_data["subject_id"] == "424786"
        assert upd_data["region"] == "cn"
        assert upd_data["bgm_title"] == "DOUGRAM"
        assert isinstance(upd_data["updated_at"], int)
        assert upd_data["updated_at"] > 0
        assert mock_inv.call_count == 2

        list_resp = client.get("/api/region-overrides")
        assert list_resp.status_code == 200
        body = list_resp.json()
        assert len(body["data"]) == 1
        assert body["data"][0]["region_label"] == "中国/华语"
        assert len(body["regions"]) == 5

        # DELETE 单条与不存在返回 404
        assert client.delete("/api/region-overrides/424786").status_code == 200
        assert db.get_subject_region_override("424786") is None
        assert client.delete("/api/region-overrides/424786").status_code == 404
        assert mock_inv.call_count == 3

        # 清空全部与 restore 缓存失效
        assert db.set_subject_region_override("100", "cn", "国漫A")
        assert db.set_subject_region_override("200", "western", "美漫B")
        clear_resp = client.delete("/api/region-overrides")
        assert clear_resp.status_code == 200
        assert clear_resp.json()["deleted"] == 2
        assert db.list_subject_region_overrides() == []

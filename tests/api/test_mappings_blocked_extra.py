"""映射 API 补充：屏蔽关键词 CRUD 与集数分段查询端点。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps, mappings


@pytest.fixture
def app_auth():
    app = FastAPI()
    app.include_router(mappings.router)

    async def mock_user():
        return {"username": "u", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class TestBlockedKeywordsApi:
    @pytest.mark.asyncio
    async def test_get_list_success_and_error(self, app_auth):
        db = MagicMock()
        db.list_blocked_keywords.return_value = [
            {"keyword": "剧透", "source": "manual"}
        ]
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                r = await ac.get("/api/blocked-keywords")
        assert r.status_code == 200
        assert r.json()["data"]["keywords"] == db.list_blocked_keywords.return_value

        db.list_blocked_keywords.side_effect = RuntimeError("db down")
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                r2 = await ac.get("/api/blocked-keywords")
        assert r2.status_code == 500

    @pytest.mark.asyncio
    async def test_add_keyword_branches(self, app_auth):
        db = MagicMock()
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                empty = await ac.post("/api/blocked-keywords", json={"keyword": "  "})
                db.add_blocked_keyword.return_value = True
                added = await ac.post(
                    "/api/blocked-keywords", json={"keyword": " 剧透 "}
                )
                db.add_blocked_keyword.return_value = False
                dup = await ac.post("/api/blocked-keywords", json={"keyword": "剧透"})
        assert empty.status_code == 400
        assert added.json()["data"] == {"added": True, "keyword": "剧透"}
        assert added.json()["message"] == "已添加"
        assert dup.json()["data"]["added"] is False
        assert dup.json()["message"] == "该关键词已存在"

        db.add_blocked_keyword.side_effect = RuntimeError("err")
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                err = await ac.post("/api/blocked-keywords", json={"keyword": "x"})
        assert err.status_code == 500

    @pytest.mark.asyncio
    async def test_delete_keyword_branches(self, app_auth):
        db = MagicMock()
        db.remove_blocked_keyword.return_value = False
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                missing = await ac.delete("/api/blocked-keywords/none")
        assert missing.status_code == 404

        db.remove_blocked_keyword.return_value = True
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                ok = await ac.delete("/api/blocked-keywords/剧透")
        assert ok.status_code == 200 and ok.json()["status"] == "success"

        db.remove_blocked_keyword.side_effect = RuntimeError("boom")
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                err = await ac.delete("/api/blocked-keywords/x")
        assert err.status_code == 500

    @pytest.mark.asyncio
    async def test_clear_keywords_success_and_error(self, app_auth):
        db = MagicMock()
        db.clear_blocked_keywords.return_value = 3
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                r = await ac.delete("/api/blocked-keywords")
        assert r.status_code == 200
        assert r.json()["data"]["removed"] == 3

        db.clear_blocked_keywords.side_effect = RuntimeError("fail")
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                err = await ac.delete("/api/blocked-keywords")
        assert err.status_code == 500

    @pytest.mark.asyncio
    async def test_replace_keywords_preserves_reject_and_validates(self, app_auth):
        db = MagicMock()
        db.list_blocked_keywords.return_value = [
            {"keyword": "手动", "source": "manual"},
            {"keyword": "拒绝", "source": "reject"},
        ]
        db.bulk_add_blocked_keywords.return_value = 2
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                bad = await ac.put("/api/blocked-keywords", json={"keywords": "oops"})
                ok = await ac.put(
                    "/api/blocked-keywords",
                    json={"keywords": [" 新1 ", "", "新2"]},
                )
        assert bad.status_code == 400
        assert ok.status_code == 200
        assert ok.json()["data"]["added"] == 2
        db.remove_blocked_keyword.assert_called_once_with("手动")
        db.bulk_add_blocked_keywords.assert_called_once_with(
            ["新1", "新2"], source="manual"
        )

        db.bulk_add_blocked_keywords.side_effect = RuntimeError("fail")
        with patch("app.core.database.database_manager", db):
            async with _client(app_auth) as ac:
                err = await ac.put("/api/blocked-keywords", json={"keywords": []})
        assert err.status_code == 500


class TestSubjectEpisodesEndpoint:
    @pytest.mark.asyncio
    async def test_invalid_id_and_no_account(self, app_auth):
        async with _client(app_auth) as ac:
            r = await ac.get("/api/mappings/subject/0/episodes")
        assert r.status_code == 400

        with patch(
            "app.utils.bangumi_api.factory.build_bangumi_api_from_primary_config",
            return_value=None,
        ):
            async with _client(app_auth) as ac:
                r2 = await ac.get("/api/mappings/subject/123/episodes")
        assert r2.status_code == 400
        assert "未配置" in r2.json()["detail"]

    @pytest.mark.asyncio
    async def test_success_filters_and_normalizes_rows(self, app_auth):
        api = MagicMock()
        api.get_episodes.return_value = {
            "data": [
                {"sort": 1, "name": "E1", "name_cn": None, "airdate": None},
                {"sort": None, "name": "skip"},
                "not-a-dict",
                {"sort": 2, "name": "E2", "name_cn": "第二集", "airdate": "2026-01-02"},
            ]
        }
        with patch(
            "app.utils.bangumi_api.factory.build_bangumi_api_from_primary_config",
            return_value=api,
        ):
            async with _client(app_auth) as ac:
                r = await ac.get("/api/mappings/subject/639938/episodes")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert body["episodes"] == [
            {"sort": 1, "name": "E1", "name_cn": "", "airdate": ""},
            {"sort": 2, "name": "E2", "name_cn": "第二集", "airdate": "2026-01-02"},
        ]
        api.get_episodes.assert_called_once_with(639938, 0, fetch_all=True)
        api.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_exception_returns_502_and_close_failure_ignored(self, app_auth):
        api = MagicMock()
        api.get_episodes.side_effect = RuntimeError("api down")
        api.close.side_effect = RuntimeError("close fail")
        with patch(
            "app.utils.bangumi_api.factory.build_bangumi_api_from_primary_config",
            return_value=api,
        ):
            async with _client(app_auth) as ac:
                r = await ac.get("/api/mappings/subject/123/episodes")
        assert r.status_code == 502
        assert "api down" in r.json()["detail"]

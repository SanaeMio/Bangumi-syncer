"""同步 API 补充路径：test-match 与待确认候选接口。"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps, sync


@pytest.fixture
def app_with_auth():
    app = FastAPI()
    app.include_router(sync.root_router)
    app.include_router(sync.router)

    async def mock_get_current_user(request=None, credentials=None):
        return {"username": "u1", "id": 1}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_get_current_user
    yield app
    app.dependency_overrides.clear()


async def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_test_match_success_normalizes_invalid_media_type(app_with_auth):
    with patch(
        "app.api.sync.sync_service.test_match", return_value={"steps": []}
    ) as match:
        async with await _client(app_with_auth) as client:
            resp = await client.post(
                "/api/test-match",
                json={
                    "title": "测试番剧",
                    "media_type": "unknown",
                    "season": "2",
                    "episode": "3",
                },
            )
    assert resp.status_code == 200
    assert resp.json() == {"status": "success", "data": {"steps": []}}
    item = match.call_args.args[0]
    assert item.media_type == "episode"
    assert item.season == 2 and item.episode == 3
    assert item.source == "test-match"


@pytest.mark.asyncio
async def test_test_match_empty_title_400(app_with_auth):
    async with await _client(app_with_auth) as client:
        resp = await client.post("/api/test-match", json={"title": ""})
    assert resp.status_code == 400
    assert "标题" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_test_match_service_exception_500(app_with_auth):
    with patch(
        "app.api.sync.sync_service.test_match", side_effect=RuntimeError("boom")
    ):
        async with await _client(app_with_auth) as client:
            resp = await client.post("/api/test-match", json={"title": "x"})
    assert resp.status_code == 500
    assert "测试匹配失败" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_pending_candidates_list_exception_500(app_with_auth):
    with patch(
        "app.api.sync.sync_service.get_pending_candidates",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            resp = await client.get("/api/pending-candidates")
    assert resp.status_code == 500
    assert "获取待确认候选失败" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_pending_candidate_detail_invalid_json_fields(app_with_auth):
    record = {
        "id": 7,
        "candidates_json": "not-json",
        "trace_json": "also-not-json",
        "agent_run_status": None,
        "agent_run_id": None,
    }
    with (
        patch(
            "app.api.sync.sync_service.get_pending_candidate_by_id",
            return_value=record,
        ),
        patch("app.api.sync._enrich_candidate_with_agent_run"),
    ):
        async with await _client(app_with_auth) as client:
            resp = await client.get("/api/pending-candidates/7")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["candidates"] == []
    assert data["trace"] is None


@pytest.mark.asyncio
async def test_pending_candidate_detail_not_found_and_exception(app_with_auth):
    with patch(
        "app.api.sync.sync_service.get_pending_candidate_by_id", return_value=None
    ):
        async with await _client(app_with_auth) as client:
            not_found = await client.get("/api/pending-candidates/1")
    assert not_found.status_code == 404

    with patch(
        "app.api.sync.sync_service.get_pending_candidate_by_id",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            err = await client.get("/api/pending-candidates/1")
    assert err.status_code == 500
    assert "获取待确认候选详情失败" in err.json()["detail"]


@pytest.mark.asyncio
async def test_pending_candidate_by_sync_record_paths(app_with_auth):
    record = {"id": 3, "candidates_json": "{bad", "trace_json": "{bad"}
    with (
        patch(
            "app.api.sync.sync_service.get_pending_candidate_by_sync_record_id",
            return_value=record,
        ),
        patch("app.api.sync._enrich_candidate_with_agent_run"),
    ):
        async with await _client(app_with_auth) as client:
            ok = await client.get("/api/records/10/pending-candidate")
    assert ok.status_code == 200
    assert ok.json()["data"]["candidates"] == []
    assert ok.json()["data"]["trace"] is None

    with patch(
        "app.api.sync.sync_service.get_pending_candidate_by_sync_record_id",
        return_value=None,
    ):
        async with await _client(app_with_auth) as client:
            missing = await client.get("/api/records/10/pending-candidate")
    assert missing.status_code == 404

    with patch(
        "app.api.sync.sync_service.get_pending_candidate_by_sync_record_id",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            err = await client.get("/api/records/10/pending-candidate")
    assert err.status_code == 500


@pytest.mark.asyncio
async def test_pending_candidate_confirm_branches(app_with_auth):
    async with await _client(app_with_auth) as client:
        missing_subject = await client.post(
            "/api/pending-candidates/1/confirm", json={}
        )
    assert missing_subject.status_code == 400

    with patch(
        "app.api.sync.sync_service.confirm_pending_candidate",
        return_value=(False, "bad candidate"),
    ):
        async with await _client(app_with_auth) as client:
            failed = await client.post(
                "/api/pending-candidates/1/confirm", json={"llm_subject_id": 123}
            )
    assert failed.status_code == 400

    with patch(
        "app.api.sync.sync_service.confirm_pending_candidate",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            err = await client.post(
                "/api/pending-candidates/1/confirm", json={"subject_id": "123"}
            )
    assert err.status_code == 500
    assert "确认失败" in err.json()["detail"]

    with patch(
        "app.api.sync.sync_service.confirm_pending_candidate",
        return_value=(True, "ok"),
    ) as confirm:
        async with await _client(app_with_auth) as client:
            ok = await client.post(
                "/api/pending-candidates/1/confirm", json={"llm_subject_id": 456}
            )
    assert ok.status_code == 200
    confirm.assert_called_once_with(1, "456")


@pytest.mark.asyncio
async def test_pending_candidate_reject_and_delete_branches(app_with_auth):
    with patch(
        "app.api.sync.sync_service.reject_pending_candidate",
        return_value=(False, "cannot reject"),
    ):
        async with await _client(app_with_auth) as client:
            reject_fail = await client.post("/api/pending-candidates/1/reject")
    assert reject_fail.status_code == 400

    with patch(
        "app.api.sync.sync_service.reject_pending_candidate",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            reject_err = await client.post("/api/pending-candidates/1/reject")
    assert reject_err.status_code == 500

    with patch(
        "app.api.sync.sync_service.reject_pending_candidate",
        return_value=(True, "ignored"),
    ):
        async with await _client(app_with_auth) as client:
            reject_ok = await client.post("/api/pending-candidates/1/reject")
    assert reject_ok.status_code == 200

    with patch(
        "app.api.sync.sync_service.delete_pending_candidate",
        return_value=(False, "not found"),
    ):
        async with await _client(app_with_auth) as client:
            del_missing = await client.delete("/api/pending-candidates/1")
    assert del_missing.status_code == 404

    with patch(
        "app.api.sync.sync_service.delete_pending_candidate",
        side_effect=RuntimeError("boom"),
    ):
        async with await _client(app_with_auth) as client:
            del_err = await client.delete("/api/pending-candidates/1")
    assert del_err.status_code == 500

    with patch(
        "app.api.sync.sync_service.delete_pending_candidate",
        return_value=(True, "deleted"),
    ):
        async with await _client(app_with_auth) as client:
            del_ok = await client.delete("/api/pending-candidates/1")
    assert del_ok.status_code == 200

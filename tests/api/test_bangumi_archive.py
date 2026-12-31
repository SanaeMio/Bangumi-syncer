"""Bangumi Archive WebUI API 测试（路由、校验、SSE 进度）。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.plugins.builtin.bangumi_archive import api
from app.plugins.builtin.bangumi_archive.archive._archive import ProgressEvent


@pytest.fixture
def archive_mock():
    with patch("app.plugins.builtin.bangumi_archive.api.bangumi_archive") as m:
        m.enabled = True
        m.is_import_in_progress = False
        m.current_task_id = "task-1"
        m.update_cron = "0 8 * * 3"
        m.reload_config = MagicMock()
        m.check_disk_space = MagicMock()
        yield m


@pytest.fixture
def app_archive():
    app = FastAPI()
    app.include_router(api.router)

    async def mock_user():
        return {"username": "admin"}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    yield app
    app.dependency_overrides.clear()


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _status_dict(**overrides):
    base = {
        "enabled": True,
        "active": "a",
        "active_db_path": "/data/a.db",
        "db_size_bytes": 10,
        "last_import_at": None,
        "last_import_duration_sec": None,
        "dump_date": None,
        "dump_filename": None,
        "dump_size_bytes": None,
        "row_counts": {},
        "last_error": None,
        "last_error_at": None,
        "import_in_progress": False,
        "current_task_id": None,
        "current_progress": None,
        "update_cron": "0 8 * * 3",
        "data_dir": "/data",
    }
    base.update(overrides)
    return base


class TestStatusAndCron:
    def test_compute_next_run_valid_and_invalid(self):
        valid = api._compute_next_run("0 8 * * 3")
        assert valid is not None and "T" in valid
        assert api._compute_next_run("bad cron") is None
        assert api._compute_next_run("61 * * * *") is None
        assert api._compute_next_run("a b c d e") is None

    def test_compute_next_run_uses_configured_timezone(self, monkeypatch):
        monkeypatch.setattr(api.config_manager, "get_scheduler_timezone", lambda: "UTC")
        result = api._compute_next_run("0 8 * * *")
        assert result is not None
        assert result.endswith("+00:00")

    @pytest.mark.asyncio
    async def test_status_returns_fields_and_next_run(self, app_archive, archive_mock):
        archive_mock.get_status.return_value = _status_dict(
            current_progress={"stage": "downloading"}
        )
        async with _client(app_archive) as ac:
            r = await ac.get("/api/bangumi_archive/status")
        assert r.status_code == 200
        body = r.json()
        assert body["enabled"] is True
        assert body["next_run_at"] is not None
        assert body["current_progress"] == {"stage": "downloading"}
        archive_mock.reload_config.assert_called_once()


class TestTriggerAndImportValidation:
    @pytest.mark.asyncio
    async def test_trigger_disabled_returns_error(self, app_archive, archive_mock):
        archive_mock.enabled = False
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/trigger")
        assert r.status_code == 200
        assert r.json()["status"] == "error"
        assert "未启用" in r.json()["detail"]

    @pytest.mark.asyncio
    async def test_trigger_already_running_returns_task_id(
        self, app_archive, archive_mock
    ):
        archive_mock.is_import_in_progress = True
        archive_mock.current_task_id = "running-task"
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/trigger?force=true")
        body = r.json()
        assert body["status"] == "error"
        assert body["task_id"] == "running-task"

    @pytest.mark.asyncio
    async def test_trigger_starts_and_returns_task_id(self, app_archive, archive_mock):
        archive_mock.current_task_id = "new-task"
        with patch(
            "app.plugins.builtin.bangumi_archive.api.register_background_task"
        ) as reg:
            reg.side_effect = lambda coro: coro.close()
            async with _client(app_archive) as ac:
                r = await ac.post("/api/bangumi_archive/trigger")
        assert r.status_code == 200
        assert r.json() == {
            "status": "started",
            "task_id": "new-task",
            "detail": "更新任务已启动",
        }
        reg.assert_called_once()

    @pytest.mark.asyncio
    async def test_trigger_without_task_id_polls_and_returns_started(
        self, app_archive, archive_mock
    ):
        archive_mock.current_task_id = ""
        with (
            patch(
                "app.plugins.builtin.bangumi_archive.api.register_background_task"
            ) as reg,
            patch(
                "app.plugins.builtin.bangumi_archive.api.asyncio.sleep", new=AsyncMock()
            ),
        ):
            reg.side_effect = lambda coro: coro.close()
            async with _client(app_archive) as ac:
                r = await ac.post("/api/bangumi_archive/trigger")
        assert r.json() == {
            "status": "started",
            "task_id": None,
            "detail": "更新任务已启动",
        }
        assert AsyncMock is not None  # 避免未使用导入提示

    @pytest.mark.asyncio
    async def test_import_disabled_and_in_progress(self, app_archive, archive_mock):
        files = {"file": ("dump.zip", b"PK", "application/zip")}
        archive_mock.enabled = False
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.json()["status"] == "error"
        assert "未启用" in r.json()["detail"]

        archive_mock.enabled = True
        archive_mock.is_import_in_progress = True
        archive_mock.current_task_id = "busy"
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.json()["status"] == "error"
        assert r.json()["task_id"] == "busy"

    @pytest.mark.asyncio
    async def test_import_rejects_non_zip(self, app_archive, archive_mock):
        files = {"file": ("notes.txt", b"hello", "text/plain")}
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.status_code == 400
        assert "仅支持 .zip" in r.json()["detail"]

    @pytest.mark.asyncio
    async def test_import_disk_space_error_returns_507(self, app_archive, archive_mock):
        archive_mock.check_disk_space.side_effect = RuntimeError("没有空间")
        files = {"file": ("dump.zip", b"PK", "application/zip")}
        async with _client(app_archive) as ac:
            r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.status_code == 507
        assert "没有空间" in r.json()["detail"]

    @pytest.mark.asyncio
    async def test_import_success_saves_file_and_returns_started(
        self, app_archive, archive_mock, tmp_path
    ):
        archive_mock.get_tmp_dir.return_value = tmp_path
        archive_mock.current_task_id = "import-task"
        files = {"file": ("dump.zip", b"PK\x03\x04data", "application/zip")}
        with patch(
            "app.plugins.builtin.bangumi_archive.api.register_background_task"
        ) as reg:
            reg.side_effect = lambda coro: coro.close()
            async with _client(app_archive) as ac:
                r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "started"
        assert body["task_id"] == "import-task"
        assert "dump.zip" in body["detail"]
        saved = list(tmp_path.rglob("dump.zip"))
        assert len(saved) == 1 and saved[0].read_bytes() == b"PK\x03\x04data"

    @pytest.mark.asyncio
    async def test_import_too_large_returns_413_and_cleans_tmp(
        self, app_archive, archive_mock, tmp_path
    ):
        archive_mock.get_tmp_dir.return_value = tmp_path
        archive_mock.current_task_id = "import-big"
        files = {"file": ("big.zip", b"123456", "application/zip")}
        with patch("app.plugins.builtin.bangumi_archive.api._MAX_UPLOAD_SIZE", 4):
            async with _client(app_archive) as ac:
                r = await ac.post("/api/bangumi_archive/import_local", files=files)
        assert r.status_code == 413
        assert "文件过大" in r.json()["detail"]
        assert list(tmp_path.iterdir()) == []


class TestProgressEndpoints:
    @pytest.mark.asyncio
    async def test_progress_missing_returns_404(self, app_archive, archive_mock):
        archive_mock.get_cached_progress.return_value = None
        archive_mock.get_progress_queue.return_value = None
        async with _client(app_archive) as ac:
            r = await ac.get("/api/bangumi_archive/progress", params={"task_id": "x"})
        assert r.status_code == 404

    @pytest.mark.asyncio
    async def test_progress_log_404_and_200(self, app_archive, archive_mock):
        archive_mock.get_progress_log.return_value = []
        async with _client(app_archive) as ac:
            r = await ac.get(
                "/api/bangumi_archive/progress_log", params={"task_id": "x"}
            )
        assert r.status_code == 404

        archive_mock.get_progress_log.return_value = [
            {
                "task_id": "x",
                "stage": "downloading",
                "percent": 20,
                "message": "下载中",
                "error": None,
                "timestamp": 1.0,
            }
        ]
        async with _client(app_archive) as ac:
            r = await ac.get(
                "/api/bangumi_archive/progress_log", params={"task_id": "x"}
            )
        assert r.status_code == 200
        assert r.json()[0]["stage"] == "downloading"

    @pytest.mark.asyncio
    async def test_progress_sse_history_terminal(self, app_archive, archive_mock):
        archive_mock.get_progress_queue.return_value = asyncio.Queue()
        archive_mock.get_cached_progress.return_value = None
        archive_mock.get_progress_log.return_value = [
            {
                "task_id": "t",
                "stage": "done",
                "percent": 100,
                "message": "完成",
                "error": None,
                "timestamp": 1.0,
            }
        ]
        async with _client(app_archive) as ac:
            r = await ac.get("/api/bangumi_archive/progress", params={"task_id": "t"})
        assert r.status_code == 200
        text = r.text
        assert "event: history" in text
        assert '"stage": "done"' in text

    @pytest.mark.asyncio
    async def test_progress_sse_cached_terminal(self, app_archive, archive_mock):
        archive_mock.get_progress_queue.return_value = asyncio.Queue()
        cached = ProgressEvent(
            task_id="t", stage="done", percent=100, message="完成", timestamp=2.0
        )
        archive_mock.get_cached_progress.return_value = cached
        archive_mock.get_progress_log.return_value = []
        async with _client(app_archive) as ac:
            r = await ac.get("/api/bangumi_archive/progress", params={"task_id": "t"})
        assert r.status_code == 200
        assert "event: progress" in r.text
        assert '"percent": 100' in r.text

    @pytest.mark.asyncio
    async def test_progress_sse_queue_event_terminal(self, app_archive, archive_mock):
        queue = asyncio.Queue()
        await queue.put(
            {
                "task_id": "t",
                "stage": "done",
                "percent": 100,
                "message": "完成",
                "error": None,
                "timestamp": 2.0,
            }
        )
        archive_mock.get_progress_queue.return_value = queue
        archive_mock.get_cached_progress.return_value = None
        archive_mock.get_progress_log.return_value = [
            {
                "task_id": "t",
                "stage": "downloading",
                "percent": 30,
                "message": "下载中",
                "error": None,
                "timestamp": 1.0,
            }
        ]
        async with _client(app_archive) as ac:
            r = await ac.get("/api/bangumi_archive/progress", params={"task_id": "t"})
        assert r.status_code == 200
        assert r.text.count("event: progress") == 1
        assert '"stage": "done"' in r.text

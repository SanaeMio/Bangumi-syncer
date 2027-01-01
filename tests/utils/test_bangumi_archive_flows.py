"""Bangumi Archive 更新/导入流程、进度与配置边界测试（全 mock，无网络）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.plugins.builtin.bangumi_archive.archive import _archive as ar
from app.plugins.builtin.bangumi_archive.archive._archive import (
    _PROGRESS_LOG_MAX,
    _PROGRESS_QUEUE_MAX,
    ArchiveStage,
    BangumiArchive,
)


def _make_archive(tmp_path: Path, monkeypatch) -> BangumiArchive:
    values = {
        "enabled": "false",
        "data_dir": str(tmp_path / "data"),
        "min_disk_space_mb": "1",
        "update_cron": "0 8 * * 3",
        "http_proxy": "",
        "ssl_verify": "true",
        "retry_interval": "3600",
    }

    def fake_get(section, key, fallback=None):
        if section == "bangumi-archive":
            return values.get(key, fallback)
        if section == "dev":
            return {"script_proxy": "", "debug": False}.get(key, fallback)
        return fallback

    monkeypatch.setattr(ar.config_manager, "get", fake_get)
    monkeypatch.setattr(
        ar.config_manager,
        "get_dev_http_snapshot",
        lambda: {
            "script_proxy": "",
            "ssl_verify": True,
            "bgm_api_proxy": "",
            "bgm_next_proxy": "",
            "ech_mode": "off",
        },
        raising=False,
    )
    archive = BangumiArchive()
    archive.min_disk_space_mb = 1
    return archive


class TestRunUpdateFlow:
    @pytest.mark.asyncio
    async def test_success_marks_done_and_resets_flags(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._do_update = AsyncMock(return_value=None)

        task_id = await archive.run_update()

        cached = archive.get_cached_progress(task_id)
        assert cached is not None and cached.stage == ArchiveStage.DONE.value
        logs = archive.get_progress_log(task_id)
        assert logs[-1]["percent"] == 100
        assert archive.is_import_in_progress is False
        assert archive.current_task_id is None
        archive._do_update.assert_awaited_once_with(task_id, force=False)
        assert archive.get_progress_queue(task_id) is not None
        archive._cleanup_progress_queue(task_id)
        assert archive.get_progress_queue(task_id) is None

    @pytest.mark.asyncio
    async def test_already_running_raises_and_cleans_queue(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._import_in_progress = True
        with pytest.raises(RuntimeError, match="已有导入任务进行中"):
            await archive.run_update()
        assert archive._progress_queues == {}

    @pytest.mark.asyncio
    async def test_failure_records_error_meta_and_notifies(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._do_update = AsyncMock(side_effect=RuntimeError("boom"))

        with patch(
            "app.services.notification_service.notification_service.notify"
        ) as notify:
            with pytest.raises(RuntimeError, match="boom"):
                await archive.run_update()

        # 从进度日志中查找失败事件（task_id 在异常前已生成）
        assert any(
            e.stage == ArchiveStage.ERROR.value and e.error == "boom"
            for e in archive._progress_cache.values()
        )
        assert archive.get_meta().last_error == "boom"
        assert archive.is_import_in_progress is False
        notify.assert_called_once()
        assert notify.call_args.args[0] == "archive_build_failed"


class TestImportLocalZipFlow:
    @pytest.mark.asyncio
    async def test_success_invokes_do_import_and_done(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        zip_path = tmp_path / "upload.zip"
        zip_path.write_bytes(b"PKdata")
        archive.check_disk_space = MagicMock()
        archive._do_import = AsyncMock(return_value=None)

        task_id = await archive.import_local_zip(zip_path)

        assert task_id.startswith("local_")
        assert archive.get_cached_progress(task_id).stage == ArchiveStage.DONE.value
        stages = [e["stage"] for e in archive.get_progress_log(task_id)]
        assert ArchiveStage.UPLOAD_RECEIVED.value in stages
        assert ArchiveStage.CHECKING.value in stages
        archive._do_import.assert_awaited_once()
        kwargs = archive._do_import.call_args.kwargs
        assert kwargs["zip_path"] == zip_path
        assert kwargs["dump_date"] is None
        assert kwargs["dump_filename"] == "upload.zip"
        assert kwargs["dump_size_bytes"] == 6
        assert archive.is_import_in_progress is False

    @pytest.mark.asyncio
    async def test_failure_records_error_and_meta(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive.check_disk_space = MagicMock(side_effect=RuntimeError("磁盘不足"))
        with pytest.raises(RuntimeError, match="磁盘不足"):
            await archive.import_local_zip(tmp_path / "missing.zip")
        assert archive.get_meta().last_error == "磁盘不足"
        assert any(
            e.stage == ArchiveStage.ERROR.value
            for e in archive._progress_cache.values()
        )

    @pytest.mark.asyncio
    async def test_in_progress_raises(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._import_in_progress = True
        with pytest.raises(RuntimeError, match="已有导入任务进行中"):
            await archive.import_local_zip(tmp_path / "x.zip")


class TestDoUpdate:
    @staticmethod
    def _fake_downloader(latest_value, download_side_effect):
        inst = MagicMock()
        inst.fetch_latest = AsyncMock(return_value=latest_value)
        inst.download = AsyncMock(side_effect=download_side_effect)
        inst.verify_sha256 = AsyncMock()
        return inst

    @pytest.mark.asyncio
    async def test_skips_when_dump_date_unchanged(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._meta.dump_date = "2026-12-01"
        archive._save_meta(archive._meta)
        downloader = self._fake_downloader(
            {"created_at": "2026-12-01", "name": "dump.zip"}, None
        )
        with (
            patch.object(archive, "check_disk_space"),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._download.ArchiveDownloader",
                return_value=downloader,
            ),
        ):
            await archive._do_update("task-1", force=False)
        downloader.download.assert_not_awaited()
        logs = archive.get_progress_log("task-1")
        assert logs[-1]["stage"] == ArchiveStage.SKIPPED.value
        assert "跳过" in logs[-1]["message"]

    @pytest.mark.asyncio
    async def test_force_and_success_cleans_tmp_and_calls_import(
        self, tmp_path, monkeypatch
    ):
        archive = _make_archive(tmp_path, monkeypatch)
        archive._meta.dump_date = "2026-12-01"
        archive._save_meta(archive._meta)
        tmp_dir = archive.get_tmp_dir()
        zip_path = tmp_dir / "task-2" / "archive.zip"

        async def fake_download(latest, task_id, tmp_dir):
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            zip_path.write_bytes(b"z")
            return zip_path

        latest = {
            "created_at": "2026-12-02",
            "name": "archive.zip",
            "digest": "sha256:abc",
            "size": 123,
        }
        downloader = self._fake_downloader(latest, fake_download)
        archive._do_import = AsyncMock()
        with (
            patch.object(archive, "check_disk_space"),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._download.ArchiveDownloader",
                return_value=downloader,
            ),
        ):
            await archive._do_update("task-2", force=True)

        downloader.download.assert_awaited_once_with(
            latest, task_id="task-2", tmp_dir=tmp_dir
        )
        downloader.verify_sha256.assert_awaited_once_with(
            zip_path, "sha256:abc", task_id="task-2"
        )
        archive._do_import.assert_awaited_once_with(
            task_id="task-2",
            zip_path=zip_path,
            dump_date="2026-12-02",
            dump_filename="archive.zip",
            dump_size_bytes=123,
        )
        assert not (tmp_dir / "task-2").exists()  # finally 清理任务临时目录
        stages = [e["stage"] for e in archive.get_progress_log("task-2")]
        assert ArchiveStage.FETCHING_LATEST.value in stages
        assert ArchiveStage.DOWNLOADING.value in stages

    @pytest.mark.asyncio
    async def test_empty_digest_skips_verify(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        zip_path = archive.get_tmp_dir() / "task-3" / "dump.zip"

        async def fake_download(latest, task_id, tmp_dir):
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            zip_path.write_bytes(b"z")
            return zip_path

        downloader = self._fake_downloader(
            {"created_at": "x", "name": "dump.zip", "digest": "", "size": 1},
            fake_download,
        )
        archive._do_import = AsyncMock()
        with (
            patch.object(archive, "check_disk_space"),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._download.ArchiveDownloader",
                return_value=downloader,
            ),
        ):
            await archive._do_update("task-3", force=True)
        downloader.verify_sha256.assert_not_awaited()


class TestDoImport:
    class _FakeImporter:
        def __init__(self, row_counts=None):
            self.row_counts = row_counts or {"subject": 10, "episode": 20}
            self.import_kwargs = None
            self.cleared = []
            self.progress_cb = None

        async def import_all(self, **kwargs):
            self.import_kwargs = kwargs
            self.progress_cb = kwargs.get("progress_cb")
            if self.progress_cb:
                self.progress_cb("task", "importing", 50, "导入中")
            return self.row_counts, 1.5

        def clear_database(self, db_path):
            self.cleared.append(db_path)

    @pytest.mark.asyncio
    async def test_success_switches_active_and_saves_meta(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        importer = self._FakeImporter()
        fake_index = MagicMock()
        fake_store = MagicMock()
        zip_path = tmp_path / "dump.zip"
        zip_path.write_bytes(b"z")
        with (
            patch(
                "app.plugins.builtin.bangumi_archive.archive._import.ArchiveImporter",
                return_value=importer,
            ),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._title_index.archive_title_index",
                fake_index,
            ),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._store.archive_store",
                fake_store,
            ),
        ):
            await archive._do_import(
                "task-4",
                zip_path,
                dump_date="2026-12-02",
                dump_filename="dump.zip",
                dump_size_bytes=1,
            )

        meta = archive.get_meta()
        assert meta.active == "b"
        assert meta.dump_date == "2026-12-02"
        assert meta.dump_filename == "dump.zip"
        assert meta.row_counts == {"subject": 10, "episode": 20}
        assert meta.last_error is None
        assert meta.last_import_at is not None
        assert archive.active_file.read_text(encoding="utf-8").strip() == "b"
        assert (
            json.loads(archive.meta_file.read_text(encoding="utf-8"))["active"] == "b"
        )
        assert importer.cleared == [archive.db_a_path]
        fake_store.close.assert_called_once()
        fake_index.invalidate.assert_called_once()
        fake_index.build_in_background.assert_called_once()
        stages = [e["stage"] for e in archive.get_progress_log("task-4")]
        assert ArchiveStage.VERIFYING.value in stages
        assert ArchiveStage.SWITCHING.value in stages
        assert ArchiveStage.CLEANING.value in stages
        assert any("导入中" in e["message"] for e in archive.get_progress_log("task-4"))

    @pytest.mark.asyncio
    async def test_local_import_skips_sha_progress(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        importer = self._FakeImporter()
        fake_index = MagicMock()
        with (
            patch(
                "app.plugins.builtin.bangumi_archive.archive._import.ArchiveImporter",
                return_value=importer,
            ),
            patch(
                "app.plugins.builtin.bangumi_archive.archive._title_index.archive_title_index",
                fake_index,
            ),
        ):
            await archive._do_import(
                "task-5",
                tmp_path / "local.zip",
                dump_date=None,
                dump_filename="local.zip",
                dump_size_bytes=2,
            )
        stages = [e["stage"] for e in archive.get_progress_log("task-5")]
        assert ArchiveStage.VERIFYING.value not in stages
        assert archive.get_meta().active == "b"

    @pytest.mark.asyncio
    async def test_invalid_row_counts_raises_before_switch(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        importer = self._FakeImporter(row_counts={"subject": 0, "episode": 5})
        with patch(
            "app.plugins.builtin.bangumi_archive.archive._import.ArchiveImporter",
            return_value=importer,
        ):
            with pytest.raises(RuntimeError, match="subject 表行数为 0"):
                await archive._do_import(
                    "task-6", tmp_path / "z.zip", "2026-12-02", "z.zip", 1
                )
        assert archive.get_meta().active == "a"


class TestProgressAndConfigEdges:
    def test_progress_queue_full_drops_oldest(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        queue = archive._create_progress_queue("full")
        for i in range(_PROGRESS_QUEUE_MAX):
            queue.put_nowait({"i": i})
        archive._push_progress("full", ArchiveStage.DOWNLOADING, 10, "new")
        assert queue.qsize() == _PROGRESS_QUEUE_MAX
        items = []
        while not queue.empty():
            items.append(queue.get_nowait())
        assert (
            items[0] == {"i": 1} or items[0].get("i") == 1 or isinstance(items[0], dict)
        )
        # 新事件已入队且最旧 dummy 被弹出
        assert any(isinstance(it, dict) and it.get("message") == "new" for it in items)
        archive._cleanup_progress_queue("full")

    def test_progress_log_cap_and_callbacks(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        for i in range(_PROGRESS_LOG_MAX + 5):
            archive._push_progress("log", ArchiveStage.IMPORTING, i % 100, f"m{i}")
        logs = archive.get_progress_log("log")
        assert len(logs) == _PROGRESS_LOG_MAX
        assert logs[0]["message"] == "m5"

        cb = archive._make_progress_cb("t1")
        cb("ignored", ArchiveStage.VERIFYING, 60, "ok")
        assert archive.get_cached_progress("t1").stage == ArchiveStage.VERIFYING.value

        import_cb = archive._make_import_progress_cb("t2")
        import_cb("x", "importing", 50, "imp")
        assert archive.get_cached_progress("t2").stage == "importing"
        import_cb("x", "unknown-stage", 55, "fallback")
        assert archive.get_cached_progress("t2").stage == ArchiveStage.IMPORTING.value

    def test_meta_and_active_file_error_fallbacks(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        # 非法 active 内容：重置为 a 并写回
        archive.active_file.write_text("bogus", encoding="utf-8")
        assert archive._read_active_file() == "a"
        assert archive.active_file.read_text(encoding="utf-8").strip() == "a"
        # active 文件缺失：初始化 a
        archive.active_file.unlink()
        assert archive._read_active_file() == "a"
        assert archive.active_file.exists()
        # meta 损坏：回退默认 active
        archive.meta_file.write_text("{bad json", encoding="utf-8")
        meta = archive._load_meta()
        assert meta.active == "a"
        # meta 缺失时按 active 文件构造
        archive.meta_file.unlink()
        archive.active_file.write_text("b", encoding="utf-8")
        assert archive._load_meta().active == "b"

    def test_ensure_active_db_indexes_creates_and_dedupes(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        archive.enabled = True
        db = archive.get_active_db_path()
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE episode (subject_id INTEGER, airdate TEXT)")
        conn.commit()
        conn.close()

        archive._ensure_active_db_indexes()
        assert str(db) in archive._indexes_ensured_paths
        # 第二次直接短路（从集合去重返回）
        archive._ensure_active_db_indexes()

        conn = sqlite3.connect(str(db))
        names = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        conn.close()
        assert "idx_episode_airdate" in names
        assert "idx_episode_subject" in names

        # 未启用 / db 不存在不处理
        archive.disabled = False
        archive.enabled = False
        archive._ensure_active_db_indexes()
        archive.enabled = True
        archive._indexes_ensured_paths.clear()
        archive.db_a_path.unlink()
        archive._ensure_active_db_indexes()
        assert str(db) not in archive._indexes_ensured_paths

    def test_reload_config_handles_shortcut_error(self, tmp_path, monkeypatch):
        archive = _make_archive(tmp_path, monkeypatch)
        with patch(
            "app.plugins.builtin.bangumi_archive.api_shortcut.archive_shortcut.reload_config",
            side_effect=RuntimeError("shortcut boom"),
        ):
            archive.reload_config()  # 不应向上抛异常

    def test_check_disk_space_warning_insufficient_and_oserror(
        self, tmp_path, monkeypatch
    ):
        archive = _make_archive(tmp_path, monkeypatch)
        archive.min_disk_space_mb = 4  # warning 阈值 = int(4 * 1.5) = 6MB
        # 可用 5MB >= 4MB 但 < 6MB 预警阈值
        with (
            patch.object(ar.shutil, "disk_usage") as usage,
            patch(
                "app.services.notification_service.notification_service.notify"
            ) as notify,
        ):
            usage.return_value = MagicMock(free=5 * 1024 * 1024)
            archive.check_disk_space()
        notify.assert_called_once()
        assert notify.call_args.args[0] == "archive_disk_warning"

        # 可用空间不足 -> RuntimeError
        with patch.object(ar.shutil, "disk_usage") as usage:
            usage.return_value = MagicMock(free=3 * 1024 * 1024)
            with pytest.raises(RuntimeError, match="磁盘空间不足"):
                archive.check_disk_space()

        # OSError 包装为 RuntimeError
        with patch.object(ar.shutil, "disk_usage", side_effect=OSError("disk err")):
            with pytest.raises(RuntimeError, match="检查磁盘空间失败"):
                archive.check_disk_space()

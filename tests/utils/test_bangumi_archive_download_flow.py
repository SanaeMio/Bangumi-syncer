"""Bangumi Archive 下载/校验与进度流程测试（全 mock，无真实网络/大文件）。"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.plugins.builtin.bangumi_archive.archive import _download as dl
from app.plugins.builtin.bangumi_archive.archive._archive import (
    ArchiveStage,
)


def _resp(status=200, json_data=None, headers=None, chunks=None):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = headers or {}
    if json_data is not None:
        resp.json.return_value = json_data
    if chunks is not None:

        async def _aiter(chunk_size=8192):
            for c in chunks:
                yield c

        resp.aiter_bytes = _aiter
    return resp


class _StreamCM:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *_exc):
        return False


class _FakeHttpClient:
    """兼容 AsyncHttpClient(...).prefix(...) 的异步上下文管理器。"""

    def __init__(self, *, get_handler=None, stream_handler=None):
        self.get_handler = get_handler
        self.stream_handler = stream_handler
        self.calls = []

    def prefix(self, *_a, **_k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, url):
        self.calls.append(url)
        if self.get_handler:
            result = self.get_handler(url)
            if asyncio.iscoroutine(result):
                return await result
            return result
        return _resp(200, {})

    def stream(self, method, url):
        self.calls.append((method, url))
        result = self.stream_handler(url) if self.stream_handler else _resp(200)
        if asyncio.iscoroutine(result):
            raise AssertionError("stream handler should return response")
        return _StreamCM(result)


class TestHelpers:
    def test_fmt_size_boundaries(self):
        assert dl._fmt_size(0) == "0B"
        assert dl._fmt_size(1023) == "1023B"
        assert dl._fmt_size(1024) == "1KB"
        assert dl._fmt_size(1024 * 1024 - 1).endswith("KB")
        assert dl._fmt_size(1024 * 1024) == "1MB"
        assert dl._fmt_size(5 * 1024 * 1024) == "5MB"

    def test_emit_calls_callback_only_when_present(self):
        events = []
        cb = lambda *args: events.append(args)  # noqa: E731
        d = dl.ArchiveDownloader(progress_cb=cb)
        d._emit("t", ArchiveStage.DOWNLOADING, 20, "m")
        assert events == [("t", ArchiveStage.DOWNLOADING, 20, "m")]
        dl.ArchiveDownloader()._emit("t", ArchiveStage.DOWNLOADING, 20, "m")


class TestFetchLatest:
    @pytest.mark.asyncio
    async def test_fetch_latest_success(self):
        clients = []

        def make_client(**kwargs):
            def handler(url):
                clients.append((url, kwargs))
                return _resp(200, {"created_at": "2026-01-01", "name": "x.zip"})

            return _FakeHttpClient(get_handler=handler)

        downloader = dl.ArchiveDownloader()
        with patch.object(dl, "AsyncHttpClient", side_effect=make_client):
            data = await downloader.fetch_latest("https://gh/latest.json")

        assert data["name"] == "x.zip"
        assert [c[0] for c in clients] == ["https://gh/latest.json"]

    @pytest.mark.asyncio
    async def test_fetch_latest_failure_raises_error(self):
        def make_client(**_kwargs):
            return _FakeHttpClient(get_handler=lambda url: _resp(500, json_data={}))

        downloader = dl.ArchiveDownloader()
        with patch.object(dl, "AsyncHttpClient", side_effect=make_client):
            with pytest.raises(RuntimeError, match="拉取 latest.json 失败"):
                await downloader.fetch_latest("https://gh/latest.json")

    @pytest.mark.asyncio
    async def test_invalid_json_counts_as_failure(self):
        def make_client(**_kwargs):
            resp = _resp(200)
            resp.json.side_effect = ValueError("bad json")
            return _FakeHttpClient(get_handler=lambda url: resp)

        downloader = dl.ArchiveDownloader()
        with patch.object(dl, "AsyncHttpClient", side_effect=make_client):
            with pytest.raises(RuntimeError):
                await downloader.fetch_latest("https://gh/latest.json")


class TestFetchLatestMirror:
    @pytest.mark.asyncio
    async def test_mirror_fallback_and_proxy_policy(self):
        mirror = "https://gh-proxy.com/"
        official = (
            "https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json"
        )
        calls = []

        def make_client(**kwargs):
            calls.append(kwargs)

            def handler(url):
                if url.startswith(mirror):
                    return _resp(500, json_data={})
                return _resp(200, {"created_at": "2026-01-01", "name": "x.zip"})

            return _FakeHttpClient(get_handler=handler)

        def cfg(section, key, fallback=None):
            values = {
                ("dev", "github_mirror"): mirror,
                ("dev", "github_mirror_use_proxy"): False,
            }
            return values.get((section, key), fallback)

        downloader = dl.ArchiveDownloader(http_proxy="http://p")
        with (
            patch("app.utils.github_mirror.config_manager.get", side_effect=cfg),
            patch.object(dl, "AsyncHttpClient", side_effect=make_client),
        ):
            data = await downloader.fetch_latest(official)

        assert data["name"] == "x.zip"
        assert calls[0]["proxy"] is None
        assert calls[1]["proxy"] == "http://p"

    @pytest.mark.asyncio
    async def test_mirror_uses_proxy_when_enabled(self):
        mirror = "https://gh-proxy.com/"
        official = (
            "https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json"
        )
        calls = []

        def make_client(**kwargs):
            calls.append(kwargs)
            return _FakeHttpClient(
                get_handler=lambda url: _resp(
                    200, {"created_at": "2026-01-01", "name": "x.zip"}
                )
            )

        def cfg(section, key, fallback=None):
            values = {
                ("dev", "github_mirror"): mirror,
                ("dev", "github_mirror_use_proxy"): True,
            }
            return values.get((section, key), fallback)

        downloader = dl.ArchiveDownloader(http_proxy="http://p")
        with (
            patch("app.utils.github_mirror.config_manager.get", side_effect=cfg),
            patch.object(dl, "AsyncHttpClient", side_effect=make_client),
        ):
            await downloader.fetch_latest(official)

        assert calls[0]["proxy"] == "http://p"


class TestDownload:
    @pytest.mark.asyncio
    async def test_missing_download_url_raises(self):
        d = dl.ArchiveDownloader()
        with pytest.raises(RuntimeError, match="browser_download_url"):
            await d.download({}, "task", Path("tmp"))

    @pytest.mark.asyncio
    async def test_success_first_source_emits_and_creates_path(self, tmp_path):
        events = []
        d = dl.ArchiveDownloader(progress_cb=lambda *a: events.append(a))
        latest = {
            "browser_download_url": "https://gh/dump.zip",
            "name": "dump.zip",
        }

        async def fake_single(url, zip_path, task_id, proxy=None):
            zip_path.write_bytes(b"data")

        with patch.object(d, "_download_single", side_effect=fake_single):
            zip_path = await d.download(latest, "task-1", tmp_path)

        assert zip_path == tmp_path / "task-1" / "dump.zip"
        assert zip_path.read_bytes() == b"data"
        assert events == []

    @pytest.mark.asyncio
    async def test_default_filename_when_name_missing(self, tmp_path):
        d = dl.ArchiveDownloader()
        latest = {"browser_download_url": "https://gh/dump.zip"}

        async def fake_single(url, zip_path, task_id, proxy=None):
            zip_path.write_bytes(b"x")

        with patch.object(d, "_download_single", side_effect=fake_single):
            zip_path = await d.download(latest, "t", tmp_path)
        assert zip_path.name == "dump.zip"

    @pytest.mark.asyncio
    async def test_retry_sleep_mocked_and_retry_progress(self, tmp_path):
        events = []
        d = dl.ArchiveDownloader(progress_cb=lambda *a: events.append(a))
        latest = {
            "browser_download_url": "https://gh/dump.zip",
            "name": "dump.zip",
        }
        attempts = {"n": 0}

        async def fake_single(url, zip_path, task_id, proxy=None):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise httpx.TimeoutException("slow")
            if attempts["n"] == 2:
                raise httpx.ConnectError("down")
            zip_path.write_bytes(b"ok")

        with (
            patch.object(d, "_download_single", side_effect=fake_single),
            patch.object(dl.asyncio, "sleep", new=AsyncMock()),
        ):
            result = await d.download(latest, "t", tmp_path)

        assert result.read_bytes() == b"ok"
        assert attempts["n"] == 3
        stages = [e[1] for e in events]
        assert ArchiveStage.DOWNLOAD_RETRY in stages

    @pytest.mark.asyncio
    async def test_all_sources_fail_cleans_task_dir_and_raises_proxy_hint(
        self, tmp_path
    ):
        d = dl.ArchiveDownloader()
        latest = {
            "browser_download_url": "https://gh/dump.zip",
            "name": "dump.zip",
        }

        async def always_fail(url, zip_path, task_id, proxy=None):
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            zip_path.write_bytes(b"partial")
            raise RuntimeError("boom")

        with (
            patch.object(d, "_download_single", side_effect=always_fail),
            patch.object(dl.asyncio, "sleep", new=AsyncMock()),
        ):
            with pytest.raises(RuntimeError) as ei:
                await d.download(latest, "t", tmp_path)
        assert "下载失败" in str(ei.value)
        assert "已重试 3 次" in str(ei.value)
        assert "http_proxy" in str(ei.value)
        assert not (tmp_path / "t").exists()

    @pytest.mark.asyncio
    async def test_download_mirror_falls_back_official_without_proxy(self, tmp_path):
        mirror = "https://gh-proxy.com/"
        official = (
            "https://github.com/bangumi/Archive/releases/download/archive/dump.zip"
        )
        calls = []

        def cfg(section, key, fallback=None):
            values = {
                ("dev", "github_mirror"): mirror,
                ("dev", "github_mirror_use_proxy"): False,
            }
            return values.get((section, key), fallback)

        d = dl.ArchiveDownloader(http_proxy="http://p")
        latest = {
            "browser_download_url": official,
            "name": "dump.zip",
        }

        async def fake_single(url, zip_path, task_id, proxy=None):
            calls.append((url, proxy))
            if url.startswith(mirror):
                raise RuntimeError("mirror failed")
            zip_path.write_bytes(b"ok")

        with (
            patch("app.utils.github_mirror.config_manager.get", side_effect=cfg),
            patch.object(d, "_download_single", side_effect=fake_single),
            patch.object(dl.asyncio, "sleep", new=AsyncMock()),
        ):
            result = await d.download(latest, "t", tmp_path)

        assert result.read_bytes() == b"ok"
        mirror_calls = [c for c in calls if c[0].startswith(mirror)]
        official_calls = [c for c in calls if c[0] == official]
        assert len(mirror_calls) == 3
        assert all(proxy is None for _, proxy in mirror_calls)
        assert official_calls == [(official, "http://p")]

    @pytest.mark.asyncio
    async def test_failure_with_proxy_omits_proxy_hint(self, tmp_path):
        d = dl.ArchiveDownloader(http_proxy="http://127.0.0.1:7890")

        async def fail(url, zip_path, task_id, proxy=None):
            raise RuntimeError("boom")

        with (
            patch.object(d, "_download_single", side_effect=fail),
            patch.object(dl.asyncio, "sleep", new=AsyncMock()),
        ):
            with pytest.raises(RuntimeError) as ei:
                await d.download(
                    {"browser_download_url": "u", "name": "z.zip"}, "t", tmp_path
                )
        assert "http_proxy" not in str(ei.value)


class TestDownloadSingle:
    @pytest.mark.asyncio
    async def test_success_streams_file_and_emits_progress(self, tmp_path):
        events = []
        chunks = [b"abc", b"defg"]
        resp = _resp(
            200,
            headers={"content-length": str(len(b"abcdefg"))},
            chunks=chunks,
        )
        fake = _FakeHttpClient(stream_handler=lambda url: resp)
        d = dl.ArchiveDownloader(progress_cb=lambda *a: events.append(a))
        zip_path = tmp_path / "dump.zip"
        with patch.object(dl, "AsyncHttpClient", return_value=fake):
            await d._download_single("https://gh/d.zip", zip_path, "task-1")
        assert zip_path.read_bytes() == b"abcdefg"
        assert any(e[1] == ArchiveStage.DOWNLOADING for e in events)

    @pytest.mark.asyncio
    async def test_non_200_raises(self, tmp_path):
        resp = _resp(404)
        fake = _FakeHttpClient(stream_handler=lambda url: resp)
        d = dl.ArchiveDownloader()
        with patch.object(dl, "AsyncHttpClient", return_value=fake):
            with pytest.raises(RuntimeError, match="HTTP 404"):
                await d._download_single("https://x", tmp_path / "z.zip", "t")

    @pytest.mark.asyncio
    async def test_unknown_length_with_chunks(self, tmp_path):
        events = []
        resp = _resp(200, headers={}, chunks=[b"0123456789"])
        fake = _FakeHttpClient(stream_handler=lambda url: resp)
        d = dl.ArchiveDownloader(progress_cb=lambda *a: events.append(a))
        with patch.object(dl, "AsyncHttpClient", return_value=fake):
            await d._download_single("https://x", tmp_path / "z.zip", "t")
        assert (tmp_path / "z.zip").read_bytes() == b"0123456789"
        # 未知总大小且首块 <100MB 时不推送进度，但文件应完整
        assert events == []


class TestVerifySha256:
    @pytest.mark.asyncio
    async def test_empty_digest_skips(self, tmp_path):
        p = tmp_path / "z.zip"
        p.write_bytes(b"abc")
        await dl.ArchiveDownloader().verify_sha256(p, "")

    @pytest.mark.asyncio
    async def test_valid_digest_and_progress(self, tmp_path):
        p = tmp_path / "z.zip"
        data = b"hello archive"
        p.write_bytes(data)
        expected = hashlib.sha256(data).hexdigest()
        events = []
        d = dl.ArchiveDownloader(progress_cb=lambda *a: events.append(a))
        await d.verify_sha256(p, f"sha256:{expected}", task_id="t")
        assert events and events[-1][1] == ArchiveStage.VERIFYING

    @pytest.mark.asyncio
    async def test_invalid_digest_format_raises(self, tmp_path):
        p = tmp_path / "z.zip"
        p.write_bytes(b"x")
        with pytest.raises(RuntimeError, match="digest 格式非法"):
            await dl.ArchiveDownloader().verify_sha256(p, "md5:abc")

    @pytest.mark.asyncio
    async def test_mismatch_raises(self, tmp_path):
        p = tmp_path / "z.zip"
        p.write_bytes(b"x")
        with pytest.raises(RuntimeError, match="SHA256 校验失败"):
            await dl.ArchiveDownloader().verify_sha256(p, "sha256:deadbeef")

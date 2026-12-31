"""FongmiSyncService 设备解析与调试接口补充测试（全 mock）。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.sync import SyncResponse
from app.plugins.builtin.fongmi.models import FongmiDevice, FongmiWatchRecord
from app.plugins.builtin.fongmi.sync_service import fongmi_sync_service


def _device(ip="192.168.1.10", name="客厅盒") -> FongmiDevice:
    return FongmiDevice(ip=ip, port=9978, uuid="u", name=name, device_type=1)


def _record(**overrides) -> FongmiWatchRecord:
    base = dict(
        device_ip="192.168.1.10",
        device_name="客厅盒",
        title="测试番",
        episode=1,
        season=1,
        episode_url="http://x/S01E001.mp4",
        artist=None,
        release_date="",
    )
    base.update(overrides)
    return FongmiWatchRecord(**base)


class TestResolveDevices:
    @pytest.mark.asyncio
    async def test_manual_entries_success_none_and_exception(self):
        d = _device()
        with patch(
            "app.plugins.builtin.fongmi.sync_service.parse_device_entry",
            new=AsyncMock(side_effect=[d, None, RuntimeError("timeout")]),
        ):
            devices = await fongmi_sync_service._resolve_devices(
                {
                    "devices": "192.168.1.10, 192.168.1.11, 192.168.1.12",
                    "auto_scan": False,
                    "subnet": "",
                }
            )
        assert devices == [d]

    @pytest.mark.asyncio
    async def test_manual_entries_cancelled_error_propagates(self):
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.parse_device_entry",
                new=AsyncMock(side_effect=[asyncio.CancelledError()]),
            ),
            pytest.raises(asyncio.CancelledError),
        ):
            await fongmi_sync_service._resolve_devices(
                {"devices": "192.168.1.10", "auto_scan": False, "subnet": ""}
            )

    @pytest.mark.asyncio
    async def test_auto_scan_merges_without_duplicate_ips(self):
        manual = _device("192.168.1.10", "手动")
        scanned_new = _device("192.168.1.20", "扫描")
        scanned_dup = _device("192.168.1.10", "重复")
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.parse_device_entry",
                new=AsyncMock(return_value=manual),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.discover_devices",
                new=AsyncMock(return_value=[scanned_dup, scanned_new]),
            ) as discover,
        ):
            devices = await fongmi_sync_service._resolve_devices(
                {
                    "devices": "192.168.1.10",
                    "auto_scan": True,
                    "subnet": " 192.168.1 ",
                }
            )
        assert [d.ip for d in devices] == ["192.168.1.10", "192.168.1.20"]
        discover.assert_awaited_once_with("192.168.1")

    @pytest.mark.asyncio
    async def test_no_manual_no_scan_returns_empty(self):
        assert (
            await fongmi_sync_service._resolve_devices(
                {"devices": "", "auto_scan": False, "subnet": ""}
            )
            == []
        )


class TestRunSyncExtra:
    @pytest.mark.asyncio
    async def test_empty_records_notifies_and_default_min_percent(self):
        fongmi_sync_service._synced_keys.clear()
        cfg = {
            "enabled": True,
            "devices": "",
            "auto_scan": False,
            "subnet": "",
            "min_percent": None,
        }
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.config_manager.get_fongmi_config",
                return_value=cfg,
            ),
            patch.object(
                fongmi_sync_service,
                "_resolve_devices",
                new=AsyncMock(return_value=[_device()]),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_completed_records",
                new=AsyncMock(return_value=[]),
            ) as fetch,
            patch(
                "app.plugins.builtin.fongmi.sync_service.notify_source_event"
            ) as notify,
        ):
            result = await fongmi_sync_service.run_sync()
        assert result.success is True
        assert result.synced_count == 0
        fetch.assert_awaited_once()
        assert fetch.call_args.args[1] == 95
        notify.assert_called_once()
        assert notify.call_args.args[:2] == ("fongmi", "empty")

    @pytest.mark.asyncio
    async def test_sync_failure_and_ignored_and_exception_paths(self):
        fongmi_sync_service._synced_keys.clear()
        recs = [
            _record(episode_url="u1"),
            _record(episode_url="u2"),
            _record(episode_url="u3"),
        ]
        responses = iter(
            [
                SyncResponse(status="success", message="ok"),
                SyncResponse(status="ignored", message="skip"),
                SyncResponse(status="error", message="failed"),
            ]
        )

        async def fake_to_thread(*_a, **_kw):
            return next(responses)

        cfg = {"enabled": True, "min_percent": 90}
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.config_manager.get_fongmi_config",
                return_value=cfg,
            ),
            patch.object(
                fongmi_sync_service,
                "_resolve_devices",
                new=AsyncMock(return_value=[_device()]),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_completed_records",
                new=AsyncMock(return_value=recs),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.asyncio.to_thread",
                side_effect=fake_to_thread,
            ),
        ):
            result = await fongmi_sync_service.run_sync()
        assert result.success is False
        assert (result.synced_count, result.skipped_count, result.error_count) == (
            1,
            1,
            1,
        )

    @pytest.mark.asyncio
    async def test_sync_exception_counted_as_error(self):
        fongmi_sync_service._synced_keys.clear()
        rec = _record()
        cfg = {"enabled": True, "min_percent": 95}
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.config_manager.get_fongmi_config",
                return_value=cfg,
            ),
            patch.object(
                fongmi_sync_service,
                "_resolve_devices",
                new=AsyncMock(return_value=[_device()]),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_completed_records",
                new=AsyncMock(return_value=[rec]),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.asyncio.to_thread",
                new=AsyncMock(side_effect=RuntimeError("thread boom")),
            ),
        ):
            result = await fongmi_sync_service.run_sync()
        assert result.success is False
        assert result.error_count == 1


class TestDebugMethods:
    @pytest.mark.asyncio
    async def test_debug_scan_returns_devices_and_media(self):
        cfg = {"enabled": True, "devices": "", "auto_scan": True}
        media = [{"device_ip": "192.168.1.10", "media": None}]
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.config_manager.get_fongmi_config",
                return_value=cfg,
            ),
            patch.object(
                fongmi_sync_service,
                "_resolve_devices",
                new=AsyncMock(return_value=[_device(), _device("192.168.1.11")]),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_all_media_status",
                new=AsyncMock(return_value=media),
            ) as fetch_all,
        ):
            out = await fongmi_sync_service.debug_scan()
        assert out == {"discovered_devices": 2, "devices": media}
        fetch_all.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_debug_sync_one_fetch_media_none(self):
        class _Client:
            def prefix(self, *_a, **_k):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_e):
                return False

        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.AsyncHttpClient",
                return_value=_Client(),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_media",
                new=AsyncMock(return_value=None),
            ),
        ):
            out = await fongmi_sync_service.debug_sync_one("10.0.0.1", 9978, "")
        assert out["before"]["media"] is None
        assert out["after"]["status"] == "error"
        assert "无法拉取" in out["after"]["message"]

    @pytest.mark.asyncio
    async def test_debug_sync_one_unparseable_media(self):
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.AsyncHttpClient",
                return_value=MagicMock(
                    __aenter__=AsyncMock(return_value=MagicMock(prefix=MagicMock())),
                    __aexit__=AsyncMock(return_value=False),
                ),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_media",
                new=AsyncMock(return_value={"title": "   "}),
            ),
        ):
            out = await fongmi_sync_service.debug_sync_one("10.0.0.1", 9978, "盒")
        assert out["after"]["status"] == "error"
        assert "无法解析" in out["after"]["message"]

    @pytest.mark.asyncio
    async def test_debug_sync_one_success_and_failure_and_exception(self):
        fongmi_sync_service._synced_keys.clear()
        media = {
            "title": "测试番",
            "url": "http://x/Show.S01E02.mp4",
            "duration": 1000,
            "position": 900,
        }
        response = SyncResponse(status="success", message="marked", data={"id": 1})

        class _Client:
            def prefix(self, *_a, **_k):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_e):
                return False

        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.AsyncHttpClient",
                return_value=_Client(),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_media",
                new=AsyncMock(return_value=media),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.asyncio.to_thread",
                new=AsyncMock(return_value=response),
            ),
        ):
            out = await fongmi_sync_service.debug_sync_one("10.0.0.1", 9978, "盒")
        assert out["before"]["episode"] == 2
        assert out["after"] == {
            "status": "success",
            "message": "marked",
            "data": {"id": 1},
        }
        assert (
            "10.0.0.1",
            "http://x/Show.S01E02.mp4",
        ) in fongmi_sync_service._synced_keys

        fail_resp = SyncResponse(status="error", message="nope")
        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.AsyncHttpClient",
                return_value=_Client(),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_media",
                new=AsyncMock(return_value=media),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.asyncio.to_thread",
                new=AsyncMock(return_value=fail_resp),
            ),
        ):
            out2 = await fongmi_sync_service.debug_sync_one("10.0.0.2", 9978, "盒")
        assert out2["after"]["status"] == "error"

        with (
            patch(
                "app.plugins.builtin.fongmi.sync_service.AsyncHttpClient",
                return_value=_Client(),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.fetch_media",
                new=AsyncMock(return_value=media),
            ),
            patch(
                "app.plugins.builtin.fongmi.sync_service.asyncio.to_thread",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            out3 = await fongmi_sync_service.debug_sync_one("10.0.0.3", 9978, "盒")
        assert out3["after"]["status"] == "error"
        assert "同步异常" in out3["after"]["message"]

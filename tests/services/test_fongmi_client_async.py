"""fongmi client 异步发现、探测与 /media 拉取测试（全 mock，不访问局域网）。"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.plugins.builtin.fongmi import client as fc
from app.plugins.builtin.fongmi.models import FongmiDevice


def _device(ip="192.168.1.10", port=9978, name="客厅盒") -> FongmiDevice:
    return FongmiDevice(
        ip=ip,
        port=port,
        uuid="u-1",
        name=name,
        device_type=1,
        version="1.0",
    )


def _resp(status=200, payload=None, json_side_effect=None):
    resp = MagicMock()
    resp.status_code = status
    if json_side_effect is not None:
        resp.json.side_effect = json_side_effect
    else:
        resp.json.return_value = payload
    return resp


class _FakeClient:
    def __init__(self, handler=None):
        self.handler = handler
        self.calls = []
        self.closed = False

    def prefix(self, *_args, **_kwargs):
        return self

    def silent_failure(self):
        return self

    def silent_request(self):
        return self

    async def get(self, url, **_kwargs):
        self.calls.append(url)
        if self.handler is None:
            raise AssertionError(f"unexpected GET {url}")
        return await self.handler(url)

    async def aclose(self):
        self.closed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


def _info(name="客厅盒", uuid="u-1", ip="192.168.1.10", type_=1, version="1.0"):
    return {
        "uuid": uuid,
        "name": name,
        "ip": ip,
        "type": type_,
        "version": version,
    }


class TestDeviceHelpers:
    def test_is_fongmi_device_info(self):
        assert fc._is_fongmi_device_info({"uuid": "x"}) is True
        assert fc._is_fongmi_device_info({"name": "x"}) is True
        assert fc._is_fongmi_device_info({"ip": "x"}) is True
        assert fc._is_fongmi_device_info({"other": 1}) is False

    def test_build_device_defaults_and_coercion(self):
        dev = fc._build_device("10.0.0.2", 9979, {})
        assert dev.ip == "10.0.0.2"
        assert dev.port == 9979
        assert dev.uuid == ""
        assert dev.name == "10.0.0.2"  # 缺 name 回退 ip
        assert dev.device_type == 0
        assert dev.version == ""

        dev2 = fc._build_device("10.0.0.3", 9978, _info(type_="2", version=3))
        assert dev2.device_type == 2
        assert dev2.version == "3"
        assert dev2.name == "客厅盒"

    def test_build_device_invalid_type_raises(self):
        with pytest.raises(ValueError):
            fc._build_device("10.0.0.4", 9978, {"name": "x", "type": "bad"})


class TestProbeDevice:
    @pytest.mark.asyncio
    async def test_success_returns_info(self):
        async def handler(url):
            assert url == "http://10.0.0.2:9978/device"
            return _resp(200, _info())

        client = _FakeClient(handler)
        info, err = await fc._probe_device(client, "10.0.0.2", 9978)
        assert err is None
        assert info and info["uuid"] == "u-1"

    @pytest.mark.asyncio
    async def test_non_200_returns_http_reason(self):
        client = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(404)))
        info, err = await fc._probe_device(client, "10.0.0.2", 9978)
        assert info is None
        assert err == "HTTP 404"

    @pytest.mark.asyncio
    async def test_non_fongmi_json_returns_reason(self):
        client = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(200, {"x": 1})))
        info, err = await fc._probe_device(client, "10.0.0.2", 9978)
        assert info is None
        assert err == "非 fongmi 设备"

    @pytest.mark.asyncio
    async def test_non_dict_json_returns_reason(self):
        client = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(200, ["x"])))
        info, err = await fc._probe_device(client, "10.0.0.2", 9978)
        assert info is None
        assert err == "非 fongmi 设备"

    @pytest.mark.asyncio
    async def test_http_error_and_value_error_are_returned(self):
        async def raise_connect(url):
            raise httpx.ConnectError("refused")

        info, err = await fc._probe_device(_FakeClient(raise_connect), "10.0.0.2", 9978)
        assert info is None and "refused" in err

        bad_json = _FakeClient(
            lambda url: asyncio.sleep(
                0, result=_resp(200, json_side_effect=ValueError("bad"))
            )
        )
        info, err = await fc._probe_device(bad_json, "10.0.0.2", 9978)
        assert info is None and "bad" in err


class TestProbePorts:
    @pytest.mark.asyncio
    async def test_returns_first_hit(self):
        async def handler(url):
            if ":9980/" in url:
                return _resp(200, _info())
            raise httpx.ConnectError("no")

        hit = await fc._probe_ports(
            _FakeClient(handler), "10.0.0.2", [9978, 9979, 9980]
        )
        assert hit is not None
        assert hit[0] == 9980 and hit[1]["uuid"] == "u-1"

    @pytest.mark.asyncio
    async def test_returns_none_when_no_hit(self):
        async def handler(url):
            raise httpx.ConnectError("no")

        hit = await fc._probe_ports(_FakeClient(handler), "10.0.0.2", [9978, 9979])
        assert hit is None

    @pytest.mark.asyncio
    async def test_gather_exception_does_not_break(self):
        client = _FakeClient()
        with patch.object(fc, "_probe_device", side_effect=RuntimeError("boom")):
            # _one catches nothing; gather(return_exceptions=True) returns exceptions only
            hit = await fc._probe_ports(client, "10.0.0.2", [9978])
        assert hit is None


class TestDiscoverDevices:
    @pytest.mark.asyncio
    async def test_empty_subnet_returns_empty(self):
        assert await fc.discover_devices("") == []

    @pytest.mark.asyncio
    async def test_scan_finds_devices_and_logs_failure_groups(self):
        discovered = {}

        async def handler(url):
            # http://192.168.5.N:9978/device
            ip = url.split("//", 1)[1].split(":", 1)[0]
            last = int(ip.rsplit(".", 1)[1])
            if last in (3, 7):
                return _resp(200, _info(ip=ip, name=f"dev{last}", uuid=f"u{last}"))
            if last <= 5:
                raise httpx.ConnectError("refused")
            if last <= 8:
                return _resp(500)
            raise httpx.ReadTimeout("timeout")

        fake = _FakeClient(handler)
        with (
            patch.object(fc.logger, "info") as log_info,
            patch.object(fc.logger, "debug") as log_debug,
        ):
            found = await fc.discover_devices("192.168.5", base_client=fake)

        assert {d.ip for d in found} == {"192.168.5.3", "192.168.5.7"}
        assert all(d.port == 9978 for d in found)
        assert len(fake.calls) == 254
        info_text = " ".join(str(c.args[0]) for c in log_info.call_args_list)
        assert "找到 2 台设备" in info_text
        debug_text = " ".join(str(c.args[0]) for c in log_debug.call_args_list)
        assert "等" in debug_text  # 同一错误 >3 个目标时带省略提示
        assert "refused" in debug_text
        assert discovered == {}

    @pytest.mark.asyncio
    async def test_scan_no_devices_and_uses_owned_client(self):
        async def handler(url):
            raise httpx.ConnectError("refused")

        fake = _FakeClient(handler)
        with (
            patch.object(fc, "AsyncHttpClient", return_value=fake) as client_cls,
            patch.object(fc.logger, "info") as log_info,
            patch.object(fc.logger, "debug"),
        ):
            found = await fc.discover_devices("10.0.9")

        assert found == []
        assert fake.closed is True
        assert client_cls.call_args.kwargs["max_retries"] == 0
        assert "未发现设备" in str(log_info.call_args.args[0])

    @pytest.mark.asyncio
    async def test_gather_unknown_exception_collected_as_failure(self):
        async def handler(url):
            raise RuntimeError("unexpected")

        fake = _FakeClient(handler)
        # _probe_device 只捕获 HTTPError/ValueError，未知异常透传到 gather 结果
        with (
            patch.object(fc.logger, "debug") as log_debug,
            patch.object(fc.logger, "info"),
        ):
            found = await fc.discover_devices("10.0.8", base_client=fake)
        assert found == []
        # 254 个任务会记录失败汇总
        assert log_debug.call_count >= 1

    @pytest.mark.asyncio
    async def test_scan_cancelled_error_propagates(self):
        async def handler(url):
            raise asyncio.CancelledError()

        fake = _FakeClient(handler)
        with pytest.raises(asyncio.CancelledError):
            await fc.discover_devices("10.0.7", base_client=fake)

    @pytest.mark.asyncio
    async def test_probe_ports_cancelled_error_propagates(self):
        client = _FakeClient()
        with (
            patch.object(fc, "_probe_device", side_effect=asyncio.CancelledError()),
            pytest.raises(asyncio.CancelledError),
        ):
            await fc._probe_ports(client, "10.0.0.2", [9978])


class TestParseDeviceEntry:
    @pytest.mark.asyncio
    async def test_empty_entry(self):
        assert await fc.parse_device_entry("") is None
        assert await fc.parse_device_entry("   ") is None

    @pytest.mark.asyncio
    async def test_explicit_port_hit_and_miss(self):
        async def handler(url):
            if ":9979/" in url:
                return _resp(200, _info(name="explicit"))
            raise httpx.ConnectError("no")

        client = _FakeClient(handler)
        dev = await fc.parse_device_entry("10.0.0.5:9979", base_client=client)
        assert dev is not None and dev.port == 9979 and dev.name == "explicit"
        assert len(client.calls) == 1

        client2 = _FakeClient(handler)
        dev2 = await fc.parse_device_entry("10.0.0.5:9988", base_client=client2)
        assert dev2 is None
        assert len(client2.calls) == 1

    @pytest.mark.asyncio
    async def test_default_port_hit(self):
        async def handler(url):
            assert ":9978/" in url
            return _resp(200, _info(ip="10.0.0.6"))

        client = _FakeClient(handler)
        dev = await fc.parse_device_entry("10.0.0.6", base_client=client)
        assert dev is not None and dev.ip == "10.0.0.6" and dev.port == 9978
        assert len(client.calls) == 1

    @pytest.mark.asyncio
    async def test_default_miss_scans_other_ports_and_finds_hit(self):
        async def handler(url):
            if ":9990/" in url:
                return _resp(200, _info(ip="10.0.0.7", name="nonstd"))
            raise httpx.ConnectError("no")

        client = _FakeClient(handler)
        dev = await fc.parse_device_entry("10.0.0.7", base_client=client)
        assert dev is not None and dev.port == 9990 and dev.name == "nonstd"
        # 1 次默认端口 + 其余 20 个端口
        assert len(client.calls) == 21

    @pytest.mark.asyncio
    async def test_default_miss_scans_all_ports_no_hit_and_owned_client_closed(self):
        async def handler(url):
            raise httpx.ConnectError("no")

        client = _FakeClient(handler)
        with patch.object(fc, "AsyncHttpClient", return_value=client):
            dev = await fc.parse_device_entry("10.0.0.8")
        assert dev is None
        assert client.closed is True
        assert len(client.calls) == 21

    @pytest.mark.asyncio
    async def test_non_numeric_port_treated_as_host(self):
        async def handler(url):
            return _resp(200, _info(ip="10.0.0.9"))

        client = _FakeClient(handler)
        dev = await fc.parse_device_entry("10.0.0.9:bad", base_client=client)
        # 'bad' 非数字：整体作为 host 探测，命中后保留该 host 文本
        assert dev is not None
        assert dev.ip == "10.0.0.9:bad"
        assert dev.port == 9978


class TestFetchMediaAndRecords:
    @pytest.mark.asyncio
    async def test_fetch_media_variants(self):
        dev = _device()
        media = {"title": "x", "duration": 100, "position": 50}
        client = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(200, media)))
        assert await fc.fetch_media(dev, client) == media

        client_list = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(200, [1])))
        assert await fc.fetch_media(dev, client_list) is None

        client_500 = _FakeClient(lambda url: asyncio.sleep(0, result=_resp(500)))
        assert await fc.fetch_media(dev, client_500) is None

        async def raises(url):
            raise httpx.ConnectError("down")

        assert await fc.fetch_media(dev, _FakeClient(raises)) is None

    def test_media_is_complete_edge_branches(self):
        assert fc.media_is_complete({}, 80) is False
        assert fc.media_is_complete({"title": "x", "duration": 0}, 80) is False
        assert (
            fc.media_is_complete({"title": "x", "duration": fc._LONG_MIN}, 80) is False
        )
        assert (
            fc.media_is_complete({"title": "x", "duration": 100, "position": 0}, 80)
            is False
        )
        assert (
            fc.media_is_complete({"title": "x", "duration": 100, "position": 80}, 80)
            is True
        )

    def test_media_to_record_artist_and_empty_title(self):
        assert fc.media_to_record(_device(), {"title": "  "}) is None
        rec = fc.media_to_record(
            _device(),
            {"title": "剧集", "url": "http://x/Show.S02E03.mp4", "artist": 123},
        )
        assert (
            rec is not None
            and rec.artist == "123"
            and rec.season == 2
            and rec.episode == 3
        )

    def test_media_to_debug_dict_none_and_zero_duration(self):
        dev = _device()
        empty = fc.media_to_debug_dict(dev, None)
        assert empty == {
            "device_ip": dev.ip,
            "device_port": dev.port,
            "device_name": dev.name,
            "media": None,
        }
        dbg = fc.media_to_debug_dict(
            dev,
            {
                "title": "某番 第2集",
                "url": "http://x/某番/第2集.mp4",
                "artist": None,
                "duration": 0,
                "position": 100,
                "state": "playing",
            },
        )
        media = dbg["media"]
        assert media["percent"] == 0.0
        assert media["is_movie"] is False
        assert media["parsed_season"] == 1 and media["parsed_episode"] == 2

        movie_dbg = fc.media_to_debug_dict(
            dev,
            {
                "title": "剧场版",
                "url": "http://x/剧场版/某电影.mp4",
                "duration": 1000,
                "position": 500,
            },
        )
        assert movie_dbg["media"]["is_movie"] is True
        assert movie_dbg["media"]["percent"] == 50.0

    @pytest.mark.asyncio
    async def test_fetch_completed_records_filters_and_skips_errors(self):
        assert await fc.fetch_completed_records([], 90) == []
        devices = [_device(f"10.0.0.{i}", name=f"d{i}") for i in range(1, 5)]
        media_by_ip = {
            "10.0.0.1": {
                "title": "完成番",
                "url": "http://x/Show.S01E01.mp4",
                "duration": 100,
                "position": 96,
            },
            "10.0.0.2": {
                "title": "未完成",
                "url": "http://x/Show.S01E02.mp4",
                "duration": 100,
                "position": 10,
            },
            "10.0.0.3": None,
            "10.0.0.4": RuntimeError("boom"),
        }

        async def fake_fetch(device, client):
            value = media_by_ip[device.ip]
            if isinstance(value, Exception):
                raise value
            return value

        fake_client = _FakeClient()
        with (
            patch.object(fc, "AsyncHttpClient", return_value=fake_client),
            patch.object(fc, "fetch_media", side_effect=fake_fetch),
        ):
            records = await fc.fetch_completed_records(devices, 90)

        assert len(records) == 1
        assert records[0].title == "完成番"
        assert records[0].device_ip == "10.0.0.1"
        assert records[0].episode == 1

    @pytest.mark.asyncio
    async def test_fetch_completed_records_cancelled_error_propagates(self):
        devices = [_device("10.0.0.1", name="d1")]
        fake_client = _FakeClient()
        with (
            patch.object(fc, "AsyncHttpClient", return_value=fake_client),
            patch.object(fc, "fetch_media", side_effect=asyncio.CancelledError()),
            pytest.raises(asyncio.CancelledError),
        ):
            await fc.fetch_completed_records(devices, 90)

    @pytest.mark.asyncio
    async def test_fetch_all_media_status(self):
        assert await fc.fetch_all_media_status([]) == []
        devices = [_device("10.0.0.1", name="d1"), _device("10.0.0.2", name="d2")]
        values = [
            {
                "title": "番",
                "url": "http://x/第1集.mp4",
                "duration": 100,
                "position": 50,
            },
            RuntimeError("boom"),
        ]

        async def fake_fetch(device, client):
            value = values[int(device.ip.rsplit(".", 1)[1]) - 1]
            if isinstance(value, Exception):
                raise value
            return value

        fake_client = _FakeClient()
        with (
            patch.object(fc, "AsyncHttpClient", return_value=fake_client),
            patch.object(fc, "fetch_media", side_effect=fake_fetch),
        ):
            rows = await fc.fetch_all_media_status(devices)

        assert len(rows) == 2
        assert rows[0]["media"]["percent"] == 50.0
        assert rows[1]["media"] is None

    @pytest.mark.asyncio
    async def test_fetch_all_media_status_cancelled_error_propagates(self):
        devices = [_device("10.0.0.1", name="d1")]
        fake_client = _FakeClient()
        with (
            patch.object(fc, "AsyncHttpClient", return_value=fake_client),
            patch.object(fc, "fetch_media", side_effect=asyncio.CancelledError()),
            pytest.raises(asyncio.CancelledError),
        ):
            await fc.fetch_all_media_status(devices)

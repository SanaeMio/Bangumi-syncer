"""公告拉取解析、缓存配置与 HTTP 失败分支补充测试。"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.utils import announcements_fetcher as af


@pytest.fixture(autouse=True)
def _clear_cache():
    af.clear_announcements_cache()
    yield
    af.clear_announcements_cache()


class TestParsingAndConfig:
    def test_parse_payload_validation_and_filtering(self):
        with pytest.raises(ValueError, match="根节点"):
            af._parse_announcements_payload([])
        with pytest.raises(ValueError, match="announcements"):
            af._parse_announcements_payload({})
        items = af._parse_announcements_payload(
            {
                "announcements": [
                    "not-dict",
                    {"id": "", "title": "缺 id"},
                    {"id": "1", "title": ""},
                    {
                        "id": " 2 ",
                        "title": " 标题 ",
                        "level": "",
                        "published_at": " 2026-01-01 ",
                        "body": "正文",
                    },
                ]
            }
        )
        assert items == [
            {
                "id": "2",
                "title": "标题",
                "level": "info",
                "published_at": "2026-01-01",
                "body": "正文",
            }
        ]

    def test_cache_ttl_config_variants(self):
        with patch.object(af.config_manager, "get", return_value="10") as get:
            assert af._cache_ttl_sec() == 10.0
            get.assert_called_with("dev", "announcements_cache_ttl", fallback="")
        with patch.object(af.config_manager, "get", return_value="bad"):
            assert af._cache_ttl_sec() == af.CACHE_TTL_SEC
        with patch.object(af.config_manager, "get", return_value="0"):
            assert af._cache_ttl_sec() == 1.0
        with patch.object(af.config_manager, "get", return_value=""):
            assert af._cache_ttl_sec() == af.CACHE_TTL_SEC

    def test_script_proxy_and_urls(self):
        with patch.object(af.config_manager, "get", return_value=""):
            assert af._get_script_proxy() is None
        with patch.object(af.config_manager, "get", return_value=" http://p "):
            assert af._get_script_proxy() == "http://p"

        with patch.object(af.config_manager, "get", return_value=""):
            urls = af._build_fetch_urls()
        assert urls[0] == af.ANNOUNCEMENTS_RAW_URL
        assert any("jsdelivr.net" in u for u in urls)
        assert all("ghfast" not in u and "gh-proxy" not in u for u in urls)

        with patch.object(
            af.config_manager, "get", return_value="https://custom/ann.json"
        ):
            assert af._build_fetch_urls() == ["https://custom/ann.json"]

    def test_resolve_local_path_and_load_errors(self, tmp_path):
        with patch.object(af.config_manager, "cwd", tmp_path):
            assert af._resolve_local_path("rel.json") == tmp_path / "rel.json"
        abs_path = tmp_path / "abs.json"
        assert af._resolve_local_path(str(abs_path)) == abs_path

        missing = af._load_from_local_file(str(tmp_path / "missing.json"))
        assert missing.ok is False and "不存在" in missing.error

        bad = tmp_path / "bad.json"
        bad.write_text("{bad", encoding="utf-8")
        res = af._load_from_local_file(str(bad))
        assert res.ok is False and res.error

        good = tmp_path / "good.json"
        good.write_text(
            json.dumps({"announcements": [{"id": "1", "title": "t"}]}),
            encoding="utf-8",
        )
        with patch.object(af.config_manager, "cwd", tmp_path):
            ok = af._load_from_local_file("good.json")
        assert ok.ok is True and len(ok.announcements) == 1


class _FakeHttp:
    def __init__(self, resp=None):
        self.resp = resp
        self.init_kwargs = None
        self.get_calls = []

    def prefix(self, *_a, **_k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_e):
        return False

    async def get(self, url):
        self.get_calls.append(url)
        return self.resp


class TestFetchBranches:
    @pytest.mark.asyncio
    async def test_fetch_url_passes_proxy_only_when_set(self):
        resp = MagicMock(status_code=200)
        fake_cls = MagicMock(return_value=_FakeHttp(resp))
        with patch.object(af, "AsyncHttpClient", fake_cls):
            await af._fetch_url("https://u", None)
            await af._fetch_url("https://u", "http://p")
        assert "proxy" not in fake_cls.call_args_list[0].kwargs
        assert fake_cls.call_args_list[1].kwargs["proxy"] == "http://p"

    @pytest.mark.asyncio
    async def test_timeout_request_error_http_error_and_bad_json(self):
        timeout = httpx.TimeoutException("t")
        reqerr = httpx.ConnectError("c")
        r500 = MagicMock(status_code=500)
        r_bad = MagicMock(status_code=200)
        r_bad.json.side_effect = ValueError("bad json")
        with (
            patch.object(
                af, "_build_fetch_urls", return_value=["u1", "u2", "u3", "u4"]
            ),
            patch.object(
                af,
                "_fetch_url",
                new=AsyncMock(side_effect=[timeout, reqerr, r500, r_bad]),
            ),
            patch.object(af, "_get_script_proxy", return_value=None),
        ):
            result = await af.fetch_announcements()
        assert result.ok is False
        assert "bad json" in result.error

    @pytest.mark.asyncio
    async def test_empty_connect_error_message_falls_back_to_exception_type(self):
        err = httpx.ConnectError("")
        with (
            patch.object(af, "_build_fetch_urls", return_value=["u1"]),
            patch.object(af, "_fetch_url", new=AsyncMock(side_effect=err)),
            patch.object(af, "_get_script_proxy", return_value=None),
        ):
            result = await af.fetch_announcements()
        assert result.ok is False
        assert "ConnectError" in (result.error or "")

    @pytest.mark.asyncio
    async def test_local_file_short_circuits_before_http(self):
        local = af.AnnouncementsFetchResult(
            ok=True, announcements=[{"id": "1"}], remote_loaded=True
        )
        with (
            patch.object(
                af.config_manager,
                "get",
                side_effect=lambda sec, key, fallback="": (
                    "local.json" if key == "announcements_file" else fallback
                ),
            ),
            patch.object(af, "_load_from_local_file", return_value=local) as load,
            patch.object(af, "_fetch_url") as fetch,
        ):
            result = await af.fetch_announcements()
        assert result is local
        load.assert_called_once_with("local.json")
        fetch.assert_not_called()

"""公告拉取：本地文件、HTTP 多源、缓存与失败兜底。"""

import json
from unittest.mock import patch

import httpx
import pytest
import respx

from app.utils import announcements_fetcher as af


@pytest.fixture(autouse=True)
def _clear_cache():
    af.clear_announcements_cache()
    yield
    af.clear_announcements_cache()


SAMPLE_JSON = {
    "announcements": [
        {
            "id": "test-1",
            "title": "测试公告",
            "level": "info",
            "published_at": "2026-06-08T12:00:00+08:00",
            "body": "正文",
        }
    ]
}


@pytest.mark.asyncio
async def test_fetch_from_local_file(tmp_path):
    path = tmp_path / "ann.json"
    path.write_text(json.dumps(SAMPLE_JSON), encoding="utf-8")

    def _cfg(section, key, fallback=""):
        if key == "announcements_file":
            return str(path)
        return fallback

    with patch.object(af.config_manager, "get", side_effect=_cfg):
        result = await af.fetch_announcements()

    assert result.ok is True
    assert result.remote_loaded is True
    assert len(result.announcements) == 1
    assert result.announcements[0]["id"] == "test-1"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_http_success_uses_cache():
    route = respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(
        return_value=httpx.Response(200, json=SAMPLE_JSON)
    )

    with patch.object(af.config_manager, "get", return_value=""):
        first = await af.fetch_announcements()
        second = await af.fetch_announcements()

    assert first.ok is True
    assert first.from_cache is False
    assert second.from_cache is True
    assert len(respx.calls) == 1
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_fetch_http_fallback_chain():
    respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(return_value=httpx.Response(500))
    fastly_url, cdn_url = af.ANNOUNCEMENTS_CDN_URLS
    respx.get(fastly_url).mock(return_value=httpx.Response(500))
    respx.get(cdn_url).mock(return_value=httpx.Response(200, json=SAMPLE_JSON))

    with patch.object(af.config_manager, "get", return_value=""):
        result = await af.fetch_announcements()

    assert result.ok is True
    assert result.announcements[0]["title"] == "测试公告"
    assert len(respx.calls) == 3


@pytest.mark.asyncio
@respx.mock
async def test_fetch_all_sources_fail():
    respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(return_value=httpx.Response(500))
    for url in af.ANNOUNCEMENTS_CDN_URLS:
        respx.get(url).mock(return_value=httpx.Response(500))

    with patch.object(af.config_manager, "get", return_value=""):
        result = await af.fetch_announcements()

    assert result.ok is False
    assert result.announcements == []
    assert result.remote_loaded is False


@pytest.mark.asyncio
@respx.mock
async def test_all_sources_fail_returns_stale_cache_and_backs_off():
    raw_route = respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(
        side_effect=[
            httpx.Response(200, json=SAMPLE_JSON),
            httpx.Response(500),
        ]
    )
    for url in af.ANNOUNCEMENTS_CDN_URLS:
        respx.get(url).mock(return_value=httpx.Response(500))

    with patch.object(af.config_manager, "get", return_value=""):
        first = await af.fetch_announcements()
        assert first.ok is True
        af._cache_expires_monotonic = 0.0

        second = await af.fetch_announcements()
        assert second.ok is False
        assert second.from_cache is True
        assert len(second.announcements) == 1
        assert second.error
        calls_after_failure = len(respx.calls)

        third = await af.fetch_announcements()
        assert third.ok is False
        assert third.from_cache is True
        assert third.error
        assert len(third.announcements) == 1
        assert len(respx.calls) == calls_after_failure

    # 冷却期内不会重复请求首个源
    assert raw_route.call_count == 2


def _patch_af_cfg(values: dict):
    def fake_get(section, key, fallback=""):
        if (section, key) in values:
            return values[(section, key)]
        return fallback

    return patch.object(af.config_manager, "get", side_effect=fake_get)


def test_build_fetch_urls_with_mirror():
    mirror = "https://gh-proxy.com/"
    with _patch_af_cfg({("dev", "github_mirror"): mirror}):
        urls = af._build_fetch_urls()
    assert urls[0] == f"{mirror}{af.ANNOUNCEMENTS_RAW_URL}"
    assert urls[1] == af.ANNOUNCEMENTS_RAW_URL
    assert urls[2:] == list(af.ANNOUNCEMENTS_CDN_URLS)


@pytest.mark.asyncio
@respx.mock
async def test_fetch_announcements_prefers_mirror():
    mirror = "https://gh-proxy.com/"
    mirror_route = respx.get(f"{mirror}{af.ANNOUNCEMENTS_RAW_URL}").mock(
        return_value=httpx.Response(200, json=SAMPLE_JSON)
    )
    raw_route = respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(
        return_value=httpx.Response(500)
    )

    with _patch_af_cfg({("dev", "github_mirror"): mirror}):
        result = await af.fetch_announcements()

    assert result.ok is True
    assert mirror_route.call_count == 1
    assert raw_route.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_fetch_announcements_mirror_failure_falls_back_raw():
    mirror = "https://gh-proxy.com/"
    mirror_route = respx.get(f"{mirror}{af.ANNOUNCEMENTS_RAW_URL}").mock(
        return_value=httpx.Response(500)
    )
    raw_route = respx.get(af.ANNOUNCEMENTS_RAW_URL).mock(
        return_value=httpx.Response(200, json=SAMPLE_JSON)
    )

    with _patch_af_cfg({("dev", "github_mirror"): mirror}):
        result = await af.fetch_announcements()

    assert result.ok is True
    assert mirror_route.call_count == 1
    assert raw_route.call_count == 1

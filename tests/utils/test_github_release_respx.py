"""github_release 对外请求（respx）。"""

import re
from unittest.mock import patch

import httpx
import pytest
import respx

from app.utils import github_release


@pytest.fixture(autouse=True)
def _clear_cache():
    github_release.clear_github_release_cache()
    yield
    github_release.clear_github_release_cache()


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_success():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "tag_name": "v1.2.3",
                "html_url": "https://example.com/r",
                "name": "R",
                "body": "x",
                "published_at": "2026-01-01T00:00:00Z",
            },
        )
    )
    r = await github_release.fetch_latest_release()
    assert r.ok
    assert r.tag_name == "v1.2.3"
    assert r.html_url == "https://example.com/r"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_connect_error():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        side_effect=httpx.ConnectError("refused")
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert r.error


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_timeout():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        side_effect=httpx.TimeoutException("timeout")
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "超时" in (r.error or "")


def test_strip_tag_for_semver():
    assert github_release.strip_tag_for_semver("v1.2.3") == "1.2.3"
    assert github_release.strip_tag_for_semver("V0.1.0-rc.1") == "0.1.0-rc.1"
    assert github_release.strip_tag_for_semver("2.0.0") == "2.0.0"
    assert github_release.strip_tag_for_semver("") == ""


def test_parse_release_row_skips_draft_and_invalid():
    assert (
        github_release._parse_release_row(
            {
                "tag_name": "v9.0.0",
                "draft": True,
                "html_url": "https://example.com",
            }
        )
        is None
    )
    assert github_release._parse_release_row(None) is None
    assert github_release._parse_release_row({"draft": False}) is None
    row = github_release._parse_release_row(
        {
            "tag_name": "v1.0.0-beta.1",
            "draft": False,
            "html_url": "https://example.com/r",
            "name": "B",
            "body": "x",
            "published_at": "2026-01-01T00:00:00Z",
        }
    )
    assert row is not None
    assert row.semver == "1.0.0-beta.1"
    assert row.tag_name == "v1.0.0-beta.1"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_orders_newest_first_with_prerelease():
    rel_json = [
        {
            "tag_name": "v1.0.0-beta",
            "draft": False,
            "html_url": "https://example.com/beta",
            "name": "beta",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v1.0.0-rc.2",
            "draft": False,
            "html_url": "https://example.com/rc2",
            "name": "rc2",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v1.0.0",
            "draft": False,
            "html_url": "https://example.com/stable",
            "name": "stable",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v0.9.0",
            "draft": False,
            "html_url": "https://example.com/old",
            "name": "old",
            "body": "",
            "published_at": None,
        },
    ]
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rel_json)
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0-beta")
    assert err is None
    assert [x.semver for x in items] == ["1.0.0", "1.0.0-rc.2"]


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_deduplicates_same_semver():
    rel_json = [
        {
            "tag_name": "v2.0.0",
            "draft": False,
            "html_url": "https://example.com/a",
            "name": "first",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v2.0.0",
            "draft": False,
            "html_url": "https://example.com/b",
            "name": "second",
            "body": "",
            "published_at": None,
        },
    ]
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rel_json)
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert err is None
    assert len(items) == 1
    assert items[0].semver == "2.0.0"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_second_call_uses_memory_cache_single_http():
    route = respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(200, json={"tag_name": "v1.0.0"})
    )
    r1 = await github_release.fetch_latest_release()
    r2 = await github_release.fetch_latest_release()
    assert r1.ok and r2.ok
    assert r2.from_cache is True
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_sends_if_none_match_and_handles_304():
    route = respx.get(github_release.GITHUB_LATEST_URL).mock(
        side_effect=[
            httpx.Response(
                200,
                json={"tag_name": "v3.1.0", "name": "A"},
                headers={"ETag": '"etag1"'},
            ),
            httpx.Response(304),
        ]
    )
    r1 = await github_release.fetch_latest_release()
    assert r1.ok and r1.tag_name == "v3.1.0"
    github_release._cache_expires_monotonic = 0.0
    r2 = await github_release.fetch_latest_release()
    assert r2.from_cache is True
    assert r2.tag_name == "v3.1.0"
    assert route.call_count == 2
    assert route.calls[1].request.headers.get("If-None-Match") == '"etag1"'


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_304_without_cached_body_returns_status_error():
    github_release.clear_github_release_cache()
    respx.get(github_release.GITHUB_LATEST_URL).mock(return_value=httpx.Response(304))
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "304" in (r.error or "")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_404():
    respx.get(github_release.GITHUB_LATEST_URL).mock(return_value=httpx.Response(404))
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "未找到" in (r.error or "")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_unexpected_status():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(502, text="bad")
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "502" in (r.error or "")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_403():
    respx.get(github_release.GITHUB_LATEST_URL).mock(return_value=httpx.Response(403))
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "403" in (r.error or "") or "拒绝" in (r.error or "")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_200_missing_tag_name():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(200, json={"name": "only"})
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "tag_name" in (r.error or "")
    assert github_release._cache_body is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_200_body_not_json():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(200, content=b"not json")
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "JSON" in (r.error or "")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_200_json_not_object():
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(200, json=[])
    )
    r = await github_release.fetch_latest_release()
    assert not r.ok
    assert "格式异常" in (r.error or "")


def test_build_result_from_payload_missing_tag_name():
    r = github_release._build_result_from_payload({"name": "x"}, from_cache=True)
    assert not r.ok
    assert "tag_name" in (r.error or "")
    assert r.from_cache is True

    r2 = github_release._build_result_from_payload({"tag_name": 123}, from_cache=False)
    assert not r2.ok


def test_parse_release_row_empty_semver_after_strip_v():
    assert github_release._parse_release_row({"tag_name": "v", "draft": False}) is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_403_returns_partial_error():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(403)
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert items == []
    assert err and "限流" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_non_200_returns_error():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(501)
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert items == []
    assert err and "501" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_invalid_json_body():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, content=b"{")
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert items == []
    assert err and "JSON" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_skips_row_when_compare_raises():
    rel_json = [
        {
            "tag_name": "v2.0.0",
            "draft": False,
            "html_url": "https://example.com/a",
            "name": "ok",
            "body": "",
            "published_at": None,
        },
    ]
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rel_json)
    )
    with patch(
        "app.utils.github_release.is_strictly_newer",
        side_effect=RuntimeError("boom"),
    ):
        items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert err is None
    assert items == []


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_timeout():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        side_effect=httpx.TimeoutException("t")
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert items == []
    assert err and "超时" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_empty_first_page_stops():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=[])
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert err is None
    assert items == []


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_skips_unparseable_rows():
    rel_json = [
        {"draft": False},
        {
            "tag_name": "v2.0.0",
            "draft": False,
            "html_url": "https://example.com/a",
            "name": "ok",
            "body": "",
            "published_at": None,
        },
    ]
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rel_json)
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert err is None
    assert len(items) == 1
    assert items[0].semver == "2.0.0"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_connect_error():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        side_effect=httpx.ConnectError("e")
    )
    items, err = await github_release.fetch_newer_releases_than("1.0.0")
    assert items == []
    assert err and "网络错误" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_releases_in_minor_line_filters_and_orders():
    rel_json = [
        {
            "tag_name": "v3.12.0",
            "draft": False,
            "html_url": "https://example.com/3120",
            "name": "3120",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v3.11.1",
            "draft": False,
            "html_url": "https://example.com/3111",
            "name": "3111",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v3.11.0",
            "draft": False,
            "html_url": "https://example.com/3110",
            "name": "3110",
            "body": "",
            "published_at": None,
        },
        {
            "tag_name": "v3.10.5",
            "draft": False,
            "html_url": "https://example.com/3105",
            "name": "3105",
            "body": "",
            "published_at": None,
        },
    ]
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rel_json)
    )
    items, err = await github_release.fetch_releases_in_minor_line("3.11.1")
    assert err is None
    assert [x.semver for x in items] == ["3.11.1", "3.11.0"]


@pytest.mark.asyncio
@respx.mock
async def test_fetch_releases_in_minor_line_403_returns_partial_error():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(403)
    )
    items, err = await github_release.fetch_releases_in_minor_line("3.11.1")
    assert items == []
    assert err and "限流" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_releases_in_minor_line_timeout():
    respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        side_effect=httpx.TimeoutException("t")
    )
    items, err = await github_release.fetch_releases_in_minor_line("3.11.1")
    assert items == []
    assert err and "超时" in err


@pytest.mark.asyncio
@respx.mock
async def test_fetch_releases_in_minor_line_second_call_uses_cache():
    route = respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "tag_name": "v3.11.1",
                    "draft": False,
                    "html_url": "https://example.com/a",
                    "name": "a",
                    "body": "",
                    "published_at": None,
                }
            ],
        )
    )
    r1, _ = await github_release.fetch_releases_in_minor_line("3.11.1")
    r2, _ = await github_release.fetch_releases_in_minor_line("3.11.0")
    assert len(r1) == 1
    assert len(r2) == 1
    assert route.call_count == 1


# ===== Atom 主源、代理配置与失败冷却 =====


def _atom_xml(entries: list[tuple[str, str, str, str]]) -> str:
    from xml.sax.saxutils import escape

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom">'
    ]
    for tag, title, body, updated in entries:
        href = f"https://github.com/SanaeMio/Bangumi-syncer/releases/tag/{tag}"
        parts.append(
            f"<entry><id>tag:github.com,2008:Repository/1/{tag}</id>"
            f"<updated>{updated}</updated>"
            f'<link rel="alternate" type="text/html" href="{href}"/>'
            f"<title>{escape(title)}</title>"
            f'<content type="html">{escape(body)}</content></entry>'
        )
    parts.append("</feed>")
    return "".join(parts)


def _mock_atom(entries: list[tuple[str, str, str, str]]):
    return respx.get(github_release.GITHUB_RELEASES_ATOM_URL).mock(
        return_value=httpx.Response(200, text=_atom_xml(entries))
    )


def test_github_http_kwargs_reads_proxy_and_ssl_verify():
    def cfg(section, key, fallback=None):
        return {"script_proxy": " http://p ", "ssl_verify": "false"}.get(key, fallback)

    with patch.object(github_release.config_manager, "get", side_effect=cfg):
        assert github_release.github_http_kwargs() == {
            "proxy": "http://p",
            "verify": False,
        }

    with patch.object(github_release.config_manager, "get", return_value=""):
        assert github_release.github_http_kwargs() == {"verify": True}


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_prefers_atom_and_caches():
    atom_route = _mock_atom(
        [
            ("v3.12.0-rc.1", "RC", "<h2>RC</h2>", "2026-08-01T00:00:00Z"),
            ("v3.11.3", "Stable", "<h2>Stable</h2>", "2026-07-07T00:00:00Z"),
        ]
    )
    api_route = respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(500)
    )

    r = await github_release.fetch_latest_release()
    r2 = await github_release.fetch_latest_release()

    assert r.ok
    assert r.tag_name == "v3.11.3"
    assert r.body_is_html is True
    assert r.body == "<h2>Stable</h2>"
    assert r2.ok and r2.tag_name == "v3.11.3"
    assert atom_route.call_count == 1
    assert api_route.call_count == 0
    req = atom_route.calls[0].request
    assert req.headers["user-agent"] == github_release.GITHUB_USER_AGENT
    assert req.headers["accept"] == "application/atom+xml"


@pytest.mark.asyncio
@respx.mock
async def test_fetch_newer_releases_than_uses_atom_without_api():
    _mock_atom(
        [
            ("v1.2.0", "1.2", "<p>2</p>", "2026-02-01T00:00:00Z"),
            ("v1.1.0", "1.1", "<p>1</p>", "2026-01-01T00:00:00Z"),
        ]
    )
    api_route = respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(500)
    )

    items, err = await github_release.fetch_newer_releases_than("1.0.0")

    assert err is None
    assert [x.semver for x in items] == ["1.2.0", "1.1.0"]
    assert all(x.body_is_html for x in items)
    assert api_route.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_atom_incomplete_newer_falls_back_to_api_supplement():
    atom_entries = [
        (f"v1.{n}.0", f"1.{n}", "", "2026-01-01T00:00:00Z") for n in range(1, 11)
    ]
    _mock_atom(atom_entries)
    api_row = {
        "tag_name": "v1.0.0",
        "draft": False,
        "html_url": "https://example.com/100",
        "name": "100",
        "body": "",
        "published_at": None,
    }
    api_route = respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(
            200,
            json=[
                *[
                    {
                        "tag_name": f"v1.{n}.0",
                        "draft": False,
                        "html_url": None,
                        "name": None,
                        "body": "",
                        "published_at": None,
                    }
                    for n in range(1, 11)
                ],
                api_row,
            ],
        )
    )

    items, err = await github_release.fetch_newer_releases_than("1.0.0")

    assert err is None
    assert api_route.call_count == 1
    assert [x.semver for x in items] == [f"1.{n}.0" for n in range(10, 0, -1)]


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_403_sets_cooldown_and_skips_repeat_api_call():
    _mock_atom([])
    api_route = respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(403)
    )

    r1 = await github_release.fetch_latest_release()
    r2 = await github_release.fetch_latest_release()

    assert not r1.ok and "限流" in (r1.error or "")
    assert not r2.ok
    assert api_route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_returns_stale_cache_on_api_failure():
    _mock_atom([])
    api_route = respx.get(github_release.GITHUB_LATEST_URL).mock(
        side_effect=[
            httpx.Response(200, json={"tag_name": "v1.0.0"}),
            httpx.Response(500),
        ]
    )

    first = await github_release.fetch_latest_release()
    assert first.ok and first.tag_name == "v1.0.0"
    github_release._cache_expires_monotonic = 0.0

    second = await github_release.fetch_latest_release()

    assert second.ok
    assert second.tag_name == "v1.0.0"
    assert second.from_cache is True
    assert api_route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_304_refreshes_cache_expiry():
    _mock_atom([])
    respx.get(github_release.GITHUB_LATEST_URL).mock(
        side_effect=[
            httpx.Response(200, json={"tag_name": "v3.1.0"}, headers={"ETag": '"e1"'}),
            httpx.Response(304),
        ]
    )

    await github_release.fetch_latest_release()
    github_release._cache_expires_monotonic = 0.0
    r = await github_release.fetch_latest_release()

    assert r.ok and r.from_cache is True
    assert github_release._cache_expires_monotonic > 0.0


@pytest.mark.asyncio
async def test_fetch_latest_passes_proxy_and_verify():
    instances = []

    class FakeHttp:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            instances.append(self)

        def prefix(self, *_a, **_k):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                text=_atom_xml(
                    [("v1.0.0", "1.0", "<p>ok</p>", "2026-01-01T00:00:00Z")]
                ),
            )

    def cfg(section, key, fallback=None):
        return {"script_proxy": "http://p", "ssl_verify": False}.get(key, fallback)

    with (
        patch.object(github_release, "AsyncHttpClient", FakeHttp),
        patch.object(github_release.config_manager, "get", side_effect=cfg),
    ):
        r = await github_release.fetch_latest_release()

    assert r.ok and r.tag_name == "v1.0.0"
    assert instances[0].kwargs["proxy"] == "http://p"
    assert instances[0].kwargs["verify"] is False


@pytest.mark.asyncio
@respx.mock
async def test_shared_releases_cache_between_newer_and_minor_line():
    _mock_atom([])
    rows = [
        {
            "tag_name": tag,
            "draft": False,
            "html_url": None,
            "name": tag,
            "body": "",
            "published_at": None,
        }
        for tag in ("v3.11.1", "v3.11.0", "v3.10.0")
    ]
    api_route = respx.get(url=re.compile(r".*/Bangumi-syncer/releases\?.*")).mock(
        return_value=httpx.Response(200, json=rows)
    )

    newer, err1 = await github_release.fetch_newer_releases_than("3.10.0")
    minor, err2 = await github_release.fetch_releases_in_minor_line("3.11.0")

    assert err1 is None and err2 is None
    assert [x.semver for x in newer] == ["3.11.1", "3.11.0"]
    assert [x.semver for x in minor] == ["3.11.1", "3.11.0"]
    assert api_route.call_count == 1


@pytest.mark.asyncio
async def test_fetch_latest_handles_invalid_proxy_without_raising():
    class RaisingHttp:
        def __init__(self, **_kwargs):
            raise ValueError("Invalid proxy URL")

    with patch.object(github_release, "AsyncHttpClient", RaisingHttp):
        r = await github_release.fetch_latest_release()

    assert r.ok is False
    assert "配置异常" in (r.error or "")


def _patch_mirror_cfg(values: dict):
    def fake_get(section, key, fallback=None):
        if (section, key) in values:
            return values[(section, key)]
        return fallback

    return patch.object(github_release.config_manager, "get", side_effect=fake_get)


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_prefers_mirror_atom_and_falls_back_official():
    mirror = "https://gh-proxy.com/"
    mirror_route = respx.get(f"{mirror}{github_release.GITHUB_RELEASES_ATOM_URL}").mock(
        return_value=httpx.Response(503)
    )
    official_route = respx.get(github_release.GITHUB_RELEASES_ATOM_URL).mock(
        return_value=httpx.Response(
            200,
            text=_atom_xml(
                [("v9.0.0", "Nine", "<p>notes</p>", "2026-01-01T00:00:00Z")]
            ),
        )
    )

    with _patch_mirror_cfg({("dev", "github_mirror"): mirror}):
        r = await github_release.fetch_latest_release()

    assert r.ok
    assert r.tag_name == "v9.0.0"
    assert mirror_route.call_count == 1
    assert official_route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_uses_mirror_api_after_atom_failure():
    mirror = "https://gh-proxy.com/"
    respx.get(f"{mirror}{github_release.GITHUB_RELEASES_ATOM_URL}").mock(
        return_value=httpx.Response(503)
    )
    respx.get(github_release.GITHUB_RELEASES_ATOM_URL).mock(
        return_value=httpx.Response(503)
    )
    mirror_api = respx.get(f"{mirror}{github_release.GITHUB_LATEST_URL}").mock(
        return_value=httpx.Response(200, json={"tag_name": "v9.1.0"})
    )
    official_api = respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(500)
    )

    with _patch_mirror_cfg({("dev", "github_mirror"): mirror}):
        r = await github_release.fetch_latest_release()

    assert r.ok
    assert r.tag_name == "v9.1.0"
    assert mirror_api.call_count == 1
    assert official_api.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_fetch_latest_falls_back_official_api_when_mirror_api_fails():
    mirror = "https://gh-proxy.com/"
    respx.get(f"{mirror}{github_release.GITHUB_RELEASES_ATOM_URL}").mock(
        return_value=httpx.Response(503)
    )
    respx.get(github_release.GITHUB_RELEASES_ATOM_URL).mock(
        return_value=httpx.Response(503)
    )
    mirror_api = respx.get(f"{mirror}{github_release.GITHUB_LATEST_URL}").mock(
        return_value=httpx.Response(503)
    )
    official_api = respx.get(github_release.GITHUB_LATEST_URL).mock(
        return_value=httpx.Response(200, json={"tag_name": "v9.2.0"})
    )

    with _patch_mirror_cfg({("dev", "github_mirror"): mirror}):
        r = await github_release.fetch_latest_release()

    assert r.ok
    assert r.tag_name == "v9.2.0"
    assert mirror_api.call_count == 1
    assert official_api.call_count == 1


@pytest.mark.asyncio
async def test_fetch_latest_atom_mirror_proxy_switch():
    mirror = "https://gh-proxy.com/"

    class FakeHttp:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            FakeHttp.instances.append(self)

        def prefix(self, *_a, **_k):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                text=_atom_xml(
                    [("v1.0.0", "One", "<p>ok</p>", "2026-01-01T00:00:00Z")]
                ),
            )

    def make_cfg(use_proxy):
        def cfg(section, key, fallback=None):
            values = {
                ("dev", "github_mirror"): mirror,
                ("dev", "script_proxy"): "http://p",
                ("dev", "ssl_verify"): True,
                ("dev", "github_mirror_use_proxy"): use_proxy,
            }
            return values.get((section, key), fallback)

        return cfg

    with (
        patch.object(github_release, "AsyncHttpClient", FakeHttp),
        patch.object(github_release.config_manager, "get", side_effect=make_cfg(False)),
    ):
        r = await github_release.fetch_latest_release()
    assert r.ok
    assert "proxy" not in FakeHttp.instances[0].kwargs
    assert FakeHttp.instances[0].kwargs["verify"] is True

    github_release.clear_github_release_cache()
    FakeHttp.instances.clear()
    with (
        patch.object(github_release, "AsyncHttpClient", FakeHttp),
        patch.object(github_release.config_manager, "get", side_effect=make_cfg(True)),
    ):
        r2 = await github_release.fetch_latest_release()
    assert r2.ok
    assert FakeHttp.instances[0].kwargs["proxy"] == "http://p"

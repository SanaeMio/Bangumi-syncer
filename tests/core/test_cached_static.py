"""静态资源缓存头与 GZip 压缩测试。

带 `?v=` 的静态资源 URL 版本一变更就换地址，可以长缓存 + immutable；
不带查询串的裸地址退回 1 小时，避免版本切换后仍命中旧缓存。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.cached_static import (
    _DEFAULT_CACHE_CONTROL,
    _IMMUTABLE_CACHE_CONTROL,
    CachedStaticFiles,
    _has_version_query,
)

_CSS_PATH = ("/static", "css/theme-base.css")
_REPO = Path(__file__).resolve().parents[2]


def _client() -> TestClient:
    app = FastAPI()
    app.mount("/static", CachedStaticFiles(directory="static"), name="static")
    return TestClient(app)


def test_has_version_query():
    assert _has_version_query({"query_string": b"v=1.2.3"}) is True
    assert _has_version_query({"query_string": b"foo=1&v=1.2.3"}) is True
    # 空值 / 缺参数 / 无查询串都不算带版本
    assert _has_version_query({"query_string": b"v="}) is False
    assert _has_version_query({"query_string": b"other=1"}) is False
    assert _has_version_query({}) is False
    assert _has_version_query({"query_string": b""}) is False


def test_versioned_static_gets_immutable_cache_header():
    path, name = _CSS_PATH
    resp = _client().get(f"{path}/{name}?v=1.2.3")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == _IMMUTABLE_CACHE_CONTROL
    assert "immutable" in resp.headers["cache-control"]
    assert "max-age=31536000" in resp.headers["cache-control"]


def test_bare_static_url_gets_short_cache_header():
    path, name = _CSS_PATH
    resp = _client().get(f"{path}/{name}")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == _DEFAULT_CACHE_CONTROL
    assert "immutable" not in resp.headers["cache-control"]


def test_static_response_keeps_etag_and_last_modified():
    """缓存头是增量补充，ETag / Last-Modified 仍由 StaticFiles 自带。"""
    path, name = _CSS_PATH
    resp = _client().get(f"{path}/{name}")
    assert resp.headers.get("etag")
    assert resp.headers.get("last-modified")


def test_not_modified_keeps_immutable_cache_header():
    """304 复用 ETag 时应带同一份 Cache-Control，浏览器不会再回源抢新的。"""
    client = _client()
    path, name = _CSS_PATH
    first = client.get(f"{path}/{name}?v=1.2.3")
    etag = first.headers["etag"]
    second = client.get(f"{path}/{name}?v=1.2.3", headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.headers["cache-control"] == _IMMUTABLE_CACHE_CONTROL


def test_missing_static_file_still_404():
    """缓存处理只作用在正常响应上，不存在的文件依旧 404。"""
    resp = _client().get("/static/css/not-exist.css?v=1.2.3")
    assert resp.status_code == 404


def test_static_v_query_includes_file_mtime():
    """开发态静态文件改动后查询版本随 mtime 变化，避免 immutable 旧缓存。"""
    from app.core.web_templates import get_templates

    static_v = get_templates().env.filters["static_v"]
    url = static_v("/static/css/theme-base.css")
    asset = _REPO / "static" / "css" / "theme-base.css"
    assert "?v=" in url
    assert url.endswith(f".{asset.stat().st_mtime_ns}")

"""带缓存头的静态文件服务。

`/static` 下的资源由 `web_templates._static_v` 统一加上 `?v=<版本>` 查询串，
版本变了 URL 就变，因此带 `v=` 的请求可以放心长缓存 + `immutable`；
不带查询串的裸地址（手工打开、外部引用）退回 1 小时，避免版本切换后仍命中旧缓存。
"""

from __future__ import annotations

import urllib.parse

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

# 带版本串：版本变了 URL 必然变，可永久缓存
_IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
# 裸地址：保留 1 小时，文件更新后最多 1 小时内可见
_DEFAULT_CACHE_CONTROL = "public, max-age=3600"


def _has_version_query(scope: Scope) -> bool:
    """请求是否带非空的 `v` 查询参数。"""
    raw = scope.get("query_string", b"")
    if not raw:
        return False
    query = urllib.parse.parse_qs(raw.decode("latin-1"))
    return any(value for value in query.get("v", []))


class CachedStaticFiles(StaticFiles):
    """按查询参数分档写 Cache-Control 的 StaticFiles。

    ETag / Last-Modified 由 StaticFiles 自带的 FileResponse 生成，配合
    304 走 `is_not_modified` 判定，这里只补 Cache-Control。
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if _has_version_query(scope):
            response.headers["Cache-Control"] = _IMMUTABLE_CACHE_CONTROL
        else:
            response.headers["Cache-Control"] = _DEFAULT_CACHE_CONTROL
        return response

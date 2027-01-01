"""社区插件市场：GitHub Topic + 可选 registry_urls。"""

from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import quote

from app.core.logging import logger
from app.utils.github_mirror import github_url_candidates

_cache: dict[str, Any] = {"items": [], "fetched_at": 0.0, "etag": ""}
_lock = threading.Lock()
_inflight: threading.Event | None = None


def _ttl() -> int:
    try:
        from app.core.config import config_manager

        return int(
            config_manager.get("plugins", "marketplace_cache_ttl", fallback=3600)
            or 3600
        )
    except Exception:
        return 3600


def _topic() -> str:
    try:
        from app.core.config import config_manager

        return str(
            config_manager.get(
                "plugins", "github_topic", fallback="bangumi-syncer-plugin"
            )
            or "bangumi-syncer-plugin"
        )
    except Exception:
        return "bangumi-syncer-plugin"


def _token() -> str:
    import os

    env = os.environ.get("PLUGINS_GITHUB_TOKEN", "").strip()
    if env:
        return env
    try:
        from app.core.config import config_manager
        from app.core.config_secret_crypto import decrypt_if_sensitive

        raw = config_manager.get("plugins", "github_token", fallback="") or ""
        return decrypt_if_sensitive("plugins", "github_token", str(raw)) or ""
    except Exception:
        return ""


def _registry_urls() -> list[str]:
    try:
        from app.core.config import config_manager

        raw = config_manager.get("plugins", "registry_urls", fallback="") or ""
    except Exception:
        return []
    return [item.strip() for item in str(raw).split(",") if item.strip()]


def list_marketplace(*, force: bool = False) -> dict[str, Any]:
    now = time.time()
    with _lock:
        if not force and _cache["items"] and now - _cache["fetched_at"] < _ttl():
            return {
                "items": list(_cache["items"]),
                "cached": True,
                "topic": _topic(),
                "error": "",
            }
    items, error = _fetch()
    with _lock:
        if items or not _cache["items"]:
            _cache["items"] = items
            _cache["fetched_at"] = now
    return {"items": items, "cached": False, "topic": _topic(), "error": error}


def _fetch() -> tuple[list[dict[str, Any]], str]:
    items: list[dict[str, Any]] = []
    error = ""
    try:
        items.extend(_fetch_github_topic())
    except Exception as exc:
        error = str(exc)
        logger.warning(f"拉取社区插件目录失败: {exc}")
    for url in _registry_urls():
        try:
            items.extend(_fetch_registry(url))
        except Exception as exc:
            logger.warning(f"拉取插件索引失败: {url} {exc}")
            if not error:
                error = str(exc)
    dedup: dict[str, dict[str, Any]] = {}
    for item in items:
        plugin_id = str(item.get("id") or "")
        if plugin_id:
            dedup[plugin_id] = item
    return list(dedup.values()), error


def _fetch_github_topic() -> list[dict[str, Any]]:
    import httpx

    topic = _topic()
    api = f"https://api.github.com/search/repositories?q=topic:{quote(topic)}&sort=updated"
    url = github_url_candidates(api)[0]
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "bangumi-syncer"}
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 403:
            raise RuntimeError("GitHub 接口限流，可配置镜像或填写令牌")
        resp.raise_for_status()
        data = resp.json()
    items: list[dict[str, Any]] = []
    for repo in data.get("items") or []:
        full = repo.get("full_name") or ""
        items.append(
            {
                "id": (full.replace("/", "-").lower() if full else ""),
                "name": repo.get("name") or full,
                "description": repo.get("description") or "",
                "source_spec": f"github:{full}",
                "homepage": repo.get("html_url") or "",
                "stars": repo.get("stargazers_count") or 0,
                "updated_at": repo.get("updated_at") or "",
            }
        )
    return items


def _fetch_registry(url: str) -> list[dict[str, Any]]:
    import httpx

    from app.plugins.policy import assert_public_http_url

    assert_public_http_url(url)
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, headers={"User-Agent": "bangumi-syncer"})
        resp.raise_for_status()
        data = resp.json()
    if isinstance(data, dict):
        data = data.get("plugins") or data.get("items") or []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _github_spec(owner: str, repo: str, ref: str, raw: str) -> dict[str, str]:
    from app.plugins.policy import validate_github_source

    name = (repo or "").strip().removesuffix(".git")
    try:
        validate_github_source(owner, name, ref or "HEAD")
    except ValueError:
        return {"kind": "unknown", "raw": raw}
    return {"kind": "github", "owner": owner, "repo": name, "ref": ref or "HEAD"}


def parse_source_spec(spec: str) -> dict[str, str]:
    """识别 github:owner/repo、https://github.com/owner/repo 或 owner/repo。"""
    import re
    from urllib.parse import unquote, urlparse

    text = (spec or "").strip()
    raw = text
    if not text:
        return {"kind": "unknown", "raw": raw}
    if text.startswith("github:"):
        rest = text[7:]
        ref = "HEAD"
        repo = rest
        if "#" in rest:
            repo, ref = rest.split("#", 1)
        owner, _, name = repo.partition("/")
        return _github_spec(owner, name, ref, raw)
    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or "").lower()
    if host in {"github.com", "www.github.com"}:
        parts = [p for p in unquote(parsed.path or "").strip("/").split("/") if p]
        if len(parts) >= 2:
            ref = "HEAD"
            if len(parts) >= 4 and parts[2] in {"tree", "releases", "commit"}:
                ref = "/".join(parts[3:]) or "HEAD"
            elif parsed.fragment:
                ref = parsed.fragment
            return _github_spec(parts[0], parts[1], ref, raw)
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:#[A-Za-z0-9._/#-]+)?", text):
        repo, _, ref = text.partition("#")
        owner, _, name = repo.partition("/")
        return _github_spec(owner, name, ref or "HEAD", raw)
    if text.startswith(("http://", "https://")):
        return {"kind": "url", "url": text}
    return {"kind": "unknown", "raw": raw}


def download_github_zip(owner: str, repo: str, ref: str = "HEAD") -> bytes:
    from urllib.parse import urlparse

    import httpx

    from app.plugins.installer import MAX_ZIP_COMPRESSED, PluginInstallError
    from app.plugins.policy import validate_github_source

    validate_github_source(owner, repo, ref)
    url = f"https://github.com/{owner}/{repo}/archive/{ref}.zip"
    mirrored = github_url_candidates(url)[0]
    headers = {"User-Agent": "bangumi-syncer"}
    token = _token()
    host = (urlparse(mirrored).hostname or "").lower()
    if token and host in {
        "github.com",
        "www.github.com",
        "codeload.github.com",
        "api.github.com",
    }:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        with client.stream("GET", mirrored, headers=headers) as resp:
            resp.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > MAX_ZIP_COMPRESSED:
                    raise PluginInstallError("压缩包过大")
                chunks.append(chunk)
            return b"".join(chunks)

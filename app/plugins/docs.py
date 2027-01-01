"""插件说明与更新日志：包内 Markdown，或 GitHub README / Release。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from app.core.logging import logger
from app.plugins.models import PluginOrigin
from app.plugins.policy import resolve_plugin_doc
from app.utils.release_markdown import markdown_to_safe_html

README_NAMES = ("README.md", "readme.md", "Readme.md")
CHANGELOG_NAMES = (
    "CHANGELOG.md",
    "changelog.md",
    "CHANGES.md",
    "CHANGELOG",
)
MAX_DOC_BYTES = 256 * 1024
_CACHE_TTL = 600.0
HOST_RELEASES_PAGE = "https://github.com/SanaeMio/Bangumi-syncer/releases"
HOST_CHANGELOG_HINT = "内置插件随主程序一起发版，更新说明见主程序发行说明。"

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def _read_local(path: Path) -> str:
    data = path.read_bytes()
    if len(data) > MAX_DOC_BYTES:
        data = data[:MAX_DOC_BYTES]
    return data.decode("utf-8", errors="replace")


def _empty(
    *,
    readme_hint: str = "",
    changelog_hint: str = "",
    changelog_link: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "readme_html": "",
        "changelog_html": "",
        "readme_hint": readme_hint,
        "changelog_hint": changelog_hint,
        "changelog_link": changelog_link or {},
    }


def docs_from_package(
    package_dir: Path, *, origin: PluginOrigin | str = PluginOrigin.community
) -> dict[str, Any]:
    """已安装插件：读包根目录 README / CHANGELOG。"""
    out = _empty()
    readme = resolve_plugin_doc(package_dir, README_NAMES)
    if readme is not None:
        out["readme_html"] = markdown_to_safe_html(_read_local(readme))
    else:
        out["readme_hint"] = "这个插件没有 README。"
    changelog = resolve_plugin_doc(package_dir, CHANGELOG_NAMES)
    if changelog is not None:
        out["changelog_html"] = markdown_to_safe_html(_read_local(changelog))
        return out
    kind = origin.value if isinstance(origin, PluginOrigin) else str(origin)
    if kind == PluginOrigin.builtin.value:
        out["changelog_hint"] = HOST_CHANGELOG_HINT
        out["changelog_link"] = {
            "href": HOST_RELEASES_PAGE,
            "label": "主程序发行说明",
        }
    else:
        out["changelog_hint"] = "这个插件没有 CHANGELOG.md。"
    return out


def _github_headers() -> dict[str, str]:
    from app.plugins.marketplace import _token

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "bangumi-syncer",
    }
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _http_get(url: str, *, timeout: float = 20.0) -> tuple[int, str]:
    import httpx

    from app.utils.github_mirror import github_url_candidates

    headers = _github_headers()
    last_status = 0
    last_text = ""
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for candidate in github_url_candidates(url):
            resp = client.get(candidate, headers=headers)
            last_status = resp.status_code
            last_text = resp.text
            if resp.status_code == 200:
                if len(resp.content) > MAX_DOC_BYTES:
                    return 200, resp.content[:MAX_DOC_BYTES].decode(
                        "utf-8", errors="replace"
                    )
                return 200, last_text
            if resp.status_code not in {403, 404}:
                resp.raise_for_status()
    return last_status, last_text


def _fetch_github_file(owner: str, repo: str, ref: str, names: tuple[str, ...]) -> str:
    ref = ref or "HEAD"
    for name in names:
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{name}"
        try:
            status, text = _http_get(url)
        except Exception as exc:
            logger.warning(f"拉取插件文档失败: {url} {exc}")
            continue
        if status == 200 and text.strip():
            return text
    return ""


def _fetch_github_releases(owner: str, repo: str) -> str:
    url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=8"
    try:
        status, text = _http_get(url)
    except Exception as exc:
        logger.warning(f"拉取插件 Release 失败: {url} {exc}")
        return ""
    if status != 200 or not text.strip():
        return ""
    import json

    try:
        rows = json.loads(text)
    except json.JSONDecodeError:
        return ""
    if not isinstance(rows, list) or not rows:
        return ""
    parts: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("name") or row.get("tag_name") or "").strip()
        published = str(row.get("published_at") or "")[:10]
        body = str(row.get("body") or "").strip()
        heading = title or "版本"
        if published:
            heading = f"{heading}（{published}）"
        parts.append(f"## {heading}\n\n{body or '无说明。'}")
    return "\n\n".join(parts)


def docs_from_github(owner: str, repo: str, ref: str = "HEAD") -> dict[str, Any]:
    key = f"gh:{owner}/{repo}#{ref or 'HEAD'}"
    now = time.time()
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return dict(cached[1])
    out = _empty()
    readme = _fetch_github_file(owner, repo, ref, README_NAMES)
    if readme.strip():
        out["readme_html"] = markdown_to_safe_html(readme)
    else:
        out["readme_hint"] = "仓库根目录没有 README.md。"
    changelog = _fetch_github_file(owner, repo, ref, CHANGELOG_NAMES)
    if changelog.strip():
        out["changelog_html"] = markdown_to_safe_html(changelog)
    else:
        releases = _fetch_github_releases(owner, repo)
        if releases.strip():
            out["changelog_html"] = markdown_to_safe_html(releases)
        else:
            out["changelog_hint"] = "仓库没有 CHANGELOG.md，也还没有 GitHub Release。"
    with _lock:
        _cache[key] = (now, dict(out))
    return out


def docs_from_source_spec(spec: str) -> dict[str, Any]:
    from app.plugins.marketplace import parse_source_spec

    parsed = parse_source_spec(spec)
    if parsed.get("kind") != "github":
        raise ValueError("只支持 GitHub 仓库的说明与更新日志")
    return docs_from_github(
        parsed["owner"], parsed["repo"], parsed.get("ref") or "HEAD"
    )

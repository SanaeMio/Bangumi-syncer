"""查询 GitHub 仓库 release 信息（Releases Atom 源优先，API 兜底/补充）。"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import httpx

from ..core.config import config_manager
from ..core.logging import logger
from .github_mirror import github_http_kwargs_for_url, github_url_candidates
from .http_base import AsyncHttpClient
from .semver_util import (
    is_strictly_newer,
    minor_version_line,
    same_minor_line,
    version_sort_key,
)

GITHUB_LATEST_URL = (
    "https://api.github.com/repos/SanaeMio/Bangumi-syncer/releases/latest"
)
GITHUB_RELEASES_URL = "https://api.github.com/repos/SanaeMio/Bangumi-syncer/releases"
GITHUB_RELEASES_ATOM_URL = "https://github.com/SanaeMio/Bangumi-syncer/releases.atom"
GITHUB_USER_AGENT = (
    "SanaeMio/Bangumi-syncer (https://github.com/SanaeMio/Bangumi-syncer)"
)
REQUEST_TIMEOUT = 15.0
ATOM_TIMEOUT = 10.0
CACHE_TTL_SEC = 300.0
RELEASES_LIST_TIMEOUT = 20.0
ATOM_FEED_LIMIT = 10
_ATOM_FAILURE_COOLDOWN_SEC = 60.0
_API_DEFAULT_COOLDOWN_SEC = 60.0
_API_RATE_LIMIT_COOLDOWN_SEC = 600.0

_cache_body: dict[str, Any] | None = None
_cache_expires_monotonic: float = 0.0
_cache_etag: str | None = None

# Atom 发行记录缓存（最近 10 条 release）
_atom_cache_data: list[ReleaseListItem] | None = None
_atom_cache_expires: float = 0.0
_atom_failure_until: float = 0.0
_atom_failure_error: str | None = None

# GitHub API 失败冷却：冷却期内不再请求 API，避免持续撞限流
_api_blocked_until: float = 0.0
_api_blocked_error: str | None = None

# /releases 原始列表共享缓存（与当前版本无关）
_releases_list_cache_key: tuple[int, int] | None = None
_releases_list_cache_data: list[ReleaseListItem] | None = None
_releases_list_cache_expires: float = 0.0
_releases_list_etag: str | None = None


@dataclass
class LatestReleaseResult:
    ok: bool
    tag_name: str | None = None
    html_url: str | None = None
    name: str | None = None
    body: str | None = None
    published_at: str | None = None
    error: str | None = None
    from_cache: bool = False
    body_is_html: bool = False


@dataclass
class ReleaseListItem:
    """单条 Release，semver 为去 v 后的比较串。"""

    tag_name: str
    semver: str
    html_url: str | None
    name: str | None
    body: str | None
    published_at: str | None
    body_is_html: bool = False


def _strip_tag_version(tag_name: str) -> str:
    t = (tag_name or "").strip()
    if t.startswith("v") or t.startswith("V"):
        return t[1:].strip()
    return t


def strip_tag_for_semver(tag_name: str) -> str:
    return _strip_tag_version(tag_name)


def github_http_kwargs() -> dict[str, Any]:
    """读取 [dev] script_proxy / ssl_verify，供所有 GitHub 请求复用。"""
    proxy = config_manager.get("dev", "script_proxy", fallback="")
    proxy = str(proxy or "").strip() or None
    raw_verify = config_manager.get("dev", "ssl_verify", fallback=True)
    if isinstance(raw_verify, str):
        ssl_verify = raw_verify.strip().lower() not in ("0", "false", "off", "no")
    else:
        ssl_verify = bool(raw_verify)
    kwargs: dict[str, Any] = {"verify": ssl_verify}
    if proxy:
        kwargs["proxy"] = proxy
    return kwargs


def _api_error_for_status(status: int) -> str:
    if status == 403:
        return "GitHub API 拒绝访问（可能触发限流）"
    if status == 429:
        return "GitHub API 请求过于频繁（429）"
    if status == 404:
        return "未找到 latest release"
    return f"GitHub 返回状态码 {status}"


def _cooldown_seconds_from_response(resp: httpx.Response, status: int) -> float:
    retry_after = resp.headers.get("Retry-After")
    if retry_after:
        try:
            return max(1.0, float(retry_after))
        except ValueError:
            pass
    reset_at = resp.headers.get("X-RateLimit-Reset")
    if reset_at:
        try:
            wait = float(reset_at) - time.time()
            if wait > 0:
                return max(1.0, wait)
        except ValueError:
            pass
    if status in (403, 429):
        return _API_RATE_LIMIT_COOLDOWN_SEC
    return _API_DEFAULT_COOLDOWN_SEC


def _record_api_failure(message: str, *, resp: httpx.Response | None = None) -> None:
    global _api_blocked_until, _api_blocked_error
    status = resp.status_code if resp is not None else 0
    delay = (
        _cooldown_seconds_from_response(resp, status)
        if resp is not None
        else _API_DEFAULT_COOLDOWN_SEC
    )
    _api_blocked_until = time.monotonic() + delay
    _api_blocked_error = message


def _clear_api_failure() -> None:
    global _api_blocked_until, _api_blocked_error
    _api_blocked_until = 0.0
    _api_blocked_error = None


def _api_blocked_error_or_none() -> str | None:
    if time.monotonic() < _api_blocked_until:
        return _api_blocked_error or "GitHub API 暂时不可用"
    return None


def _latest_failure_result(err: str) -> LatestReleaseResult:
    if _cache_body is not None:
        return _build_result_from_payload(_cache_body, from_cache=True)
    return LatestReleaseResult(ok=False, error=err)


# ===== Releases Atom 源 =====


def _extract_tag_from_entry(entry: ET.Element, href: str | None) -> str:
    if href:
        marker = "/releases/tag/"
        if marker in href:
            return unquote(href.split(marker, 1)[1].split("?", 1)[0]).strip()
    entry_id = entry.findtext("{http://www.w3.org/2005/Atom}id") or ""
    if "/" in entry_id:
        return unquote(entry_id.rsplit("/", 1)[-1]).strip()
    return ""


def _parse_atom_feed(xml_text: str) -> list[ReleaseListItem]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ValueError(f"Releases Atom 响应不是合法 XML: {e}") from e

    ns = "{http://www.w3.org/2005/Atom}"
    items: list[ReleaseListItem] = []
    seen_semver: set[str] = set()
    for entry in root.findall(f"{ns}entry"):
        href: str | None = None
        for link in entry.findall(f"{ns}link"):
            if link.get("rel") in (None, "alternate") and link.get("href"):
                href = link.get("href")
                break
        tag = _extract_tag_from_entry(entry, href)
        semver = _strip_tag_version(tag)
        if not semver or semver in seen_semver:
            continue
        seen_semver.add(semver)
        title = (entry.findtext(f"{ns}title") or "").strip() or None
        content = entry.findtext(f"{ns}content")
        updated = (entry.findtext(f"{ns}updated") or "").strip() or None
        items.append(
            ReleaseListItem(
                tag_name=tag,
                semver=semver,
                html_url=href,
                name=title,
                body=content,
                published_at=updated,
                body_is_html=True,
            )
        )
    return items


async def fetch_releases_atom() -> tuple[list[ReleaseListItem], str | None]:
    """拉取并解析 Releases Atom 源（不消耗 GitHub API 限额）。"""
    global _atom_cache_data, _atom_cache_expires
    global _atom_failure_until, _atom_failure_error

    now = time.monotonic()
    if _atom_cache_data is not None and now < _atom_cache_expires:
        return list(_atom_cache_data), None
    if now < _atom_failure_until:
        return list(
            _atom_cache_data or []
        ), _atom_failure_error or "Releases Atom 暂时不可用"

    last_err = "Releases Atom 暂时不可用"
    items: list[ReleaseListItem] | None = None
    for atom_url in github_url_candidates(GITHUB_RELEASES_ATOM_URL):
        try:
            async with AsyncHttpClient(
                label="GitHub-Atom",
                timeout=ATOM_TIMEOUT,
                max_retries=0,
                **github_http_kwargs_for_url(atom_url),
            ).prefix("🐙") as client:
                resp = await client.get(
                    atom_url,
                    headers={
                        "User-Agent": GITHUB_USER_AGENT,
                        "Accept": "application/atom+xml",
                    },
                )
            if resp.status_code != 200:
                raise RuntimeError(f"Releases Atom 返回 HTTP {resp.status_code}")
            items = _parse_atom_feed(resp.text)
            break
        except Exception as e:
            last_err = str(e) or type(e).__name__
            logger.info(f"GitHub Releases Atom 拉取失败 ({atom_url}): {last_err}")

    if items is None:
        _atom_failure_until = time.monotonic() + _ATOM_FAILURE_COOLDOWN_SEC
        _atom_failure_error = last_err
        return list(_atom_cache_data or []), last_err

    _atom_cache_data = items
    _atom_cache_expires = time.monotonic() + CACHE_TTL_SEC
    _atom_failure_until = 0.0
    _atom_failure_error = None
    return list(items), None


def _pick_latest_from_atom(items: list[ReleaseListItem]) -> ReleaseListItem | None:
    if not items:
        return None
    for it in items:
        if "-" not in it.semver:
            return it
    return items[0]


# ===== latest release =====


async def fetch_latest_release() -> LatestReleaseResult:
    """
    获取最新 release：优先 Releases Atom，失败时回退 GitHub API。
    成功响应使用内存缓存；失败时有旧缓存则返回旧缓存。
    """
    global _cache_body, _cache_expires_monotonic, _cache_etag

    now = time.monotonic()
    if _cache_body is not None and now < _cache_expires_monotonic:
        return _build_result_from_payload(_cache_body, from_cache=True)

    atom_items, atom_err = await fetch_releases_atom()
    atom_latest = _pick_latest_from_atom(atom_items)
    if atom_latest is not None:
        return LatestReleaseResult(
            ok=True,
            tag_name=atom_latest.tag_name,
            html_url=atom_latest.html_url,
            name=atom_latest.name,
            body=atom_latest.body,
            published_at=atom_latest.published_at,
            error=atom_err,
            from_cache=bool(atom_err),
            body_is_html=atom_latest.body_is_html,
        )

    blocked = _api_blocked_error_or_none()
    if blocked:
        return _latest_failure_result(blocked)

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": GITHUB_USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if _cache_etag:
        headers["If-None-Match"] = _cache_etag

    r: httpx.Response | None = None
    last_resp: httpx.Response | None = None
    last_err: str | None = None
    for latest_url in github_url_candidates(GITHUB_LATEST_URL):
        try:
            async with AsyncHttpClient(
                label="GitHub",
                timeout=REQUEST_TIMEOUT,
                max_retries=0,
                **github_http_kwargs_for_url(latest_url),
            ).prefix("🐙") as client:
                cand_r = await client.get(latest_url, headers=headers)
        except httpx.TimeoutException:
            last_resp = None
            last_err = "请求 GitHub 超时"
            logger.info(f"GitHub releases/latest 请求超时: {latest_url}")
            continue
        except httpx.RequestError as e:
            last_resp = None
            last_err = "无法连接 GitHub"
            logger.info(f"GitHub releases/latest 网络错误 {latest_url}: {e}")
            continue
        except Exception as e:
            last_resp = None
            last_err = f"GitHub 请求配置异常: {type(e).__name__}"
            logger.info(f"GitHub releases/latest 请求异常 {latest_url}: {e}")
            continue

        if cand_r.status_code == 304 and _cache_body is not None:
            _cache_expires_monotonic = time.monotonic() + CACHE_TTL_SEC
            _clear_api_failure()
            return _build_result_from_payload(_cache_body, from_cache=True)
        if cand_r.status_code == 200:
            r = cand_r
            break
        last_resp = cand_r
        last_err = None
        logger.info(f"GitHub releases/latest 非 200 {latest_url}: {cand_r.status_code}")

    if r is None:
        if last_resp is not None:
            status = last_resp.status_code
            if status == 403:
                err = _api_error_for_status(403)
                logger.warning(
                    "GitHub releases/latest 返回 403: %s", last_resp.text[:200]
                )
                _record_api_failure(err, resp=last_resp)
                return _latest_failure_result(err)
            if status == 429:
                err = _api_error_for_status(429)
                logger.warning("GitHub releases/latest 返回 429")
                _record_api_failure(err, resp=last_resp)
                return _latest_failure_result(err)
            if status == 404:
                return _latest_failure_result("未找到 latest release")
            logger.warning(
                "GitHub releases/latest 返回非预期状态 %s: %s",
                status,
                last_resp.text[:200],
            )
            err = _api_error_for_status(status)
            if status >= 500:
                _record_api_failure(err, resp=last_resp)
            return _latest_failure_result(err)
        err = last_err or "无法连接 GitHub"
        _record_api_failure(err)
        return _latest_failure_result(err)

    try:
        data = r.json()
    except ValueError:
        err = "GitHub 响应不是合法 JSON"
        _record_api_failure(err)
        return _latest_failure_result(err)

    if not isinstance(data, dict):
        err = "GitHub 响应格式异常"
        _record_api_failure(err)
        return _latest_failure_result(err)

    built = _build_result_from_payload(data, from_cache=False)
    if not built.ok:
        _record_api_failure(built.error or "GitHub 响应格式异常")
        return _latest_failure_result(built.error or "GitHub 响应格式异常")

    etag = r.headers.get("ETag")
    if etag:
        _cache_etag = etag
    _cache_body = data
    _cache_expires_monotonic = time.monotonic() + CACHE_TTL_SEC
    _clear_api_failure()

    return built


def _build_result_from_payload(
    data: dict[str, Any], *, from_cache: bool
) -> LatestReleaseResult:
    tag = data.get("tag_name")
    if not tag or not isinstance(tag, str):
        return LatestReleaseResult(
            ok=False, error="响应中缺少 tag_name", from_cache=from_cache
        )
    return LatestReleaseResult(
        ok=True,
        tag_name=tag,
        html_url=data.get("html_url")
        if isinstance(data.get("html_url"), str)
        else None,
        name=data.get("name") if isinstance(data.get("name"), str) else None,
        body=data.get("body") if isinstance(data.get("body"), str) else None,
        published_at=data.get("published_at")
        if isinstance(data.get("published_at"), str)
        else None,
        from_cache=from_cache,
    )


# ===== releases 列表 =====


def _parse_release_row(data: Any) -> ReleaseListItem | None:
    if not isinstance(data, dict):
        return None
    if data.get("draft") is True:
        return None
    tag = data.get("tag_name")
    if not tag or not isinstance(tag, str):
        return None
    semver = _strip_tag_version(tag)
    if not semver:
        return None
    return ReleaseListItem(
        tag_name=tag,
        semver=semver,
        html_url=data.get("html_url")
        if isinstance(data.get("html_url"), str)
        else None,
        name=data.get("name") if isinstance(data.get("name"), str) else None,
        body=data.get("body") if isinstance(data.get("body"), str) else None,
        published_at=data.get("published_at")
        if isinstance(data.get("published_at"), str)
        else None,
    )


def _dedupe_and_sort_releases(items: list[ReleaseListItem]) -> list[ReleaseListItem]:
    by_sem: dict[str, ReleaseListItem] = {}
    for it in items:
        by_sem[it.semver] = it
    uniq = list(by_sem.values())
    uniq.sort(key=lambda x: version_sort_key(x.semver), reverse=True)
    return uniq


def _filter_strictly_newer(
    items: list[ReleaseListItem], current_semver: str
) -> list[ReleaseListItem]:
    out: list[ReleaseListItem] = []
    for item in items:
        try:
            if is_strictly_newer(item.semver, current_semver):
                out.append(item)
        except Exception:
            continue
    return out


def _filter_minor_line(
    items: list[ReleaseListItem], reference_semver: str
) -> list[ReleaseListItem]:
    out: list[ReleaseListItem] = []
    for item in items:
        try:
            if same_minor_line(item.semver, reference_semver):
                out.append(item)
        except (ValueError, TypeError):
            continue
    return out


def _merge_release_items(
    *sources: list[ReleaseListItem],
) -> list[ReleaseListItem]:
    by_sem: dict[str, ReleaseListItem] = {}
    for source in sources:
        for item in source:
            by_sem.setdefault(item.semver, item)
    return list(by_sem.values())


async def _fetch_api_releases_raw(
    *, max_pages: int = 5, per_page: int = 100
) -> tuple[list[ReleaseListItem], str | None]:
    """拉取 GitHub API releases 原始列表，带共享缓存、ETag 与失败冷却。"""
    global _releases_list_cache_key, _releases_list_cache_data
    global _releases_list_cache_expires, _releases_list_etag

    cache_key = (max_pages, per_page)
    now = time.monotonic()
    if (
        _releases_list_cache_key == cache_key
        and _releases_list_cache_data is not None
        and now < _releases_list_cache_expires
    ):
        return list(_releases_list_cache_data), None

    blocked = _api_blocked_error_or_none()
    if blocked:
        if _releases_list_cache_data is not None:
            return list(_releases_list_cache_data), None
        return [], blocked

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": GITHUB_USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    can_revalidate = (
        _releases_list_cache_key == cache_key
        and _releases_list_cache_data is not None
        and bool(_releases_list_etag)
    )
    if can_revalidate:
        headers["If-None-Match"] = _releases_list_etag or ""

    last_resp: httpx.Response | None = None
    last_err: str | None = None
    for base_url in github_url_candidates(GITHUB_RELEASES_URL):
        collected: list[ReleaseListItem] = []
        new_etag: str | None = None
        failed = False
        try:
            async with AsyncHttpClient(
                label="GitHub",
                timeout=RELEASES_LIST_TIMEOUT,
                max_retries=0,
                **github_http_kwargs_for_url(base_url),
            ).prefix("🐙") as client:
                for page in range(1, max_pages + 1):
                    page_headers = headers
                    if page > 1:
                        page_headers = {
                            k: v for k, v in headers.items() if k != "If-None-Match"
                        }
                    r = await client.get(
                        base_url,
                        headers=page_headers,
                        params={"page": page, "per_page": per_page},
                    )
                    if (
                        page == 1
                        and r.status_code == 304
                        and _releases_list_cache_key == cache_key
                        and _releases_list_cache_data is not None
                    ):
                        _releases_list_cache_expires = time.monotonic() + CACHE_TTL_SEC
                        _clear_api_failure()
                        return list(_releases_list_cache_data), None
                    if r.status_code != 200:
                        last_resp = r
                        last_err = None
                        failed = True
                        logger.info(
                            f"GitHub releases 列表非 200 {base_url}: {r.status_code}"
                        )
                        break
                    try:
                        arr = r.json()
                    except ValueError:
                        last_resp = None
                        last_err = "发行列表响应不是合法 JSON"
                        failed = True
                        break
                    if not isinstance(arr, list) or not arr:
                        break
                    for row in arr:
                        item = _parse_release_row(row)
                        if item is not None:
                            collected.append(item)
                    if page == 1:
                        new_etag = r.headers.get("ETag")
                    if len(arr) < per_page:
                        break
        except httpx.TimeoutException:
            last_resp = None
            last_err = "拉取发行列表超时"
            failed = True
            logger.info(f"拉取发行列表超时: {base_url}")
        except httpx.RequestError as e:
            last_resp = None
            last_err = f"拉取发行列表网络错误: {e}"
            failed = True
            logger.info(f"拉取发行列表网络错误 {base_url}: {e}")
        except Exception as e:
            last_resp = None
            last_err = f"发行列表请求配置异常: {type(e).__name__}"
            failed = True
            logger.info(f"发行列表请求异常 {base_url}: {e}")

        if failed:
            continue

        uniq = _dedupe_and_sort_releases(collected)
        _releases_list_cache_key = cache_key
        _releases_list_cache_data = uniq
        _releases_list_cache_expires = time.monotonic() + CACHE_TTL_SEC
        _releases_list_etag = new_etag
        _clear_api_failure()
        return list(uniq), None

    if last_resp is not None:
        if last_resp.status_code == 403:
            err = "无法拉取发行列表（可能触发 GitHub API 限流）"
            _record_api_failure("GitHub API 拒绝访问（可能触发限流）", resp=last_resp)
            if _releases_list_cache_data is not None:
                return list(_releases_list_cache_data), None
            return [], err
        err = f"发行列表请求失败（HTTP {last_resp.status_code}）"
        if last_resp.status_code >= 500:
            _record_api_failure(err, resp=last_resp)
        if _releases_list_cache_data is not None:
            return list(_releases_list_cache_data), None
        return [], err

    err = last_err or "拉取发行列表网络错误"
    _record_api_failure(err)
    if _releases_list_cache_data is not None:
        return list(_releases_list_cache_data), None
    return [], err


def _atom_newer_is_complete(
    atom_items: list[ReleaseListItem], newer_items: list[ReleaseListItem]
) -> bool:
    """启发式判断 Atom feed 是否已覆盖全部“更新”条目。

    假设 feed 按发布时间倒序且发布节奏单调；仅当 10 条全部新于当前版本时
    才认为可能还有更早的更新条目，需要 API 补充。
    """
    if len(atom_items) < ATOM_FEED_LIMIT:
        return True
    # 只要出现一条不晚于当前版本的条目，就说明已经越过“更新”边界
    return len(newer_items) < len(atom_items)


def _atom_minor_line_is_complete(
    atom_items: list[ReleaseListItem], reference_semver: str
) -> bool:
    """启发式判断 Atom feed 是否已覆盖目标 minor 线。

    若 feed 末尾已越过目标 minor 线（出现更老的其他 minor 线）则认为完整；
    旧线热修插入新版本中间等异常发布顺序下可能少补 API，属已知取舍。
    """
    if len(atom_items) < ATOM_FEED_LIMIT:
        return True
    matched = [it for it in atom_items if same_minor_line(it.semver, reference_semver)]
    if not matched:
        return False
    ref_line = minor_version_line(reference_semver)
    return minor_version_line(atom_items[-1].semver) != ref_line


async def fetch_newer_releases_than(
    current_semver: str,
    *,
    max_pages: int = 5,
    per_page: int = 100,
) -> tuple[list[ReleaseListItem], str | None]:
    """
    返回 semver 严格大于 current_semver 的条目，按版本号从新到旧排序。
    优先使用 Releases Atom 缓存；结果可能不完整时再调用 API 补充。
    """
    atom_items, atom_err = await fetch_releases_atom()
    if atom_items:
        newer = _filter_strictly_newer(atom_items, current_semver)
        if _atom_newer_is_complete(atom_items, newer):
            return _dedupe_and_sort_releases(newer), atom_err
        raw, err = await _fetch_api_releases_raw(max_pages=max_pages, per_page=per_page)
        if raw:
            merged = _merge_release_items(raw, atom_items)
            filtered = _filter_strictly_newer(merged, current_semver)
            return _dedupe_and_sort_releases(filtered), err
        return _dedupe_and_sort_releases(newer), err or atom_err

    raw, err = await _fetch_api_releases_raw(max_pages=max_pages, per_page=per_page)
    filtered = _filter_strictly_newer(raw, current_semver)
    return _dedupe_and_sort_releases(filtered), err


async def fetch_releases_in_minor_line(
    reference_semver: str,
    *,
    max_pages: int = 5,
    per_page: int = 100,
) -> tuple[list[ReleaseListItem], str | None]:
    """
    返回与 reference 同 minor 线（如 3.11.x）的条目，按版本号从新到旧排序。
    优先使用 Releases Atom 缓存；结果可能不完整时再调用 API 补充。
    """
    atom_items, atom_err = await fetch_releases_atom()
    if atom_items:
        matched = _filter_minor_line(atom_items, reference_semver)
        if _atom_minor_line_is_complete(atom_items, reference_semver):
            return _dedupe_and_sort_releases(matched), atom_err
        raw, err = await _fetch_api_releases_raw(max_pages=max_pages, per_page=per_page)
        if raw:
            merged = _merge_release_items(raw, atom_items)
            filtered = _filter_minor_line(merged, reference_semver)
            return _dedupe_and_sort_releases(filtered), err
        return _dedupe_and_sort_releases(matched), err or atom_err

    raw, err = await _fetch_api_releases_raw(max_pages=max_pages, per_page=per_page)
    filtered = _filter_minor_line(raw, reference_semver)
    return _dedupe_and_sort_releases(filtered), err


def clear_github_release_cache() -> None:
    """测试用。"""
    global _cache_body, _cache_expires_monotonic, _cache_etag
    global _atom_cache_data, _atom_cache_expires
    global _atom_failure_until, _atom_failure_error
    global _api_blocked_until, _api_blocked_error
    global _releases_list_cache_key, _releases_list_cache_data
    global _releases_list_cache_expires, _releases_list_etag
    _cache_body = None
    _cache_expires_monotonic = 0.0
    _cache_etag = None
    _atom_cache_data = None
    _atom_cache_expires = 0.0
    _atom_failure_until = 0.0
    _atom_failure_error = None
    _api_blocked_until = 0.0
    _api_blocked_error = None
    _releases_list_cache_key = None
    _releases_list_cache_data = None
    _releases_list_cache_expires = 0.0
    _releases_list_etag = None

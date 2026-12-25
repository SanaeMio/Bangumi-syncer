"""GitHub 自定义镜像解析与候选地址工具。

配置项 ``[dev] github_mirror`` 使用前缀式镜像地址，例如
``https://gh-proxy.com/`` 会拼接为 ``https://gh-proxy.com/https://github.com/...``。
镜像默认直接连接；``[dev] github_mirror_use_proxy`` 开启后才走 ``script_proxy``。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from ..core.config import config_manager

_GITHUB_HOST_SUFFIXES = (
    "github.com",
    "githubusercontent.com",
)


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    return default


def get_github_mirror() -> str | None:
    """读取并规范化 [dev] github_mirror；空值或非法地址返回 None。"""
    raw = config_manager.get("dev", "github_mirror", fallback="")
    mirror = str(raw or "").strip()
    if not mirror:
        return None
    if not mirror.startswith(("http://", "https://")):
        return None
    if not mirror.endswith("/"):
        mirror += "/"
    return mirror


def get_github_mirror_use_proxy() -> bool:
    """镜像请求是否走 script_proxy，默认 False（直连镜像）。"""
    raw = config_manager.get("dev", "github_mirror_use_proxy", fallback=False)
    return _parse_bool(raw, False)


def _is_github_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    return any(
        host == suffix or host.endswith("." + suffix)
        for suffix in _GITHUB_HOST_SUFFIXES
    )


def is_github_mirror_url(url: str) -> bool:
    mirror = get_github_mirror()
    return bool(mirror and url.startswith(mirror))


def github_url_candidates(url: str) -> list[str]:
    """返回 [镜像URL, 官方URL]（配置了镜像且为 GitHub URL），否则 [官方URL]。"""
    if not _is_github_url(url):
        return [url]
    mirror = get_github_mirror()
    if not mirror:
        return [url]
    mirrored = f"{mirror}{url}"
    if mirrored == url:
        return [url]
    return [mirrored, url]


def github_proxy_for_url(url: str, proxy: str | None) -> str | None:
    """镜像请求默认直连（除非显式开启镜像走代理）；其他地址保持原代理。"""
    if is_github_mirror_url(url) and not get_github_mirror_use_proxy():
        return None
    return proxy


def github_http_kwargs_for_url(url: str) -> dict[str, Any]:
    """基于全局 GitHub 请求配置，按候选地址应用镜像走代理策略。"""
    from .github_release import github_http_kwargs

    kwargs = github_http_kwargs()
    if is_github_mirror_url(url) and not get_github_mirror_use_proxy():
        kwargs.pop("proxy", None)
    return kwargs

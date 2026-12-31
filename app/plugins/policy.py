"""插件安全策略：出站 URL、导航 href、图标路径、密钥脱敏与路由前缀。"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.plugins.models import PluginManifest

_ICON_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_ICON_SUFFIXES = {".svg", ".png", ".webp"}
_DOC_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_GH_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_GH_REF = re.compile(r"^[A-Za-z0-9._/#-]+$")

PLUGIN_PAGE_PREFIX = "/plugin-runtime"
PLUGIN_WEBHOOK_PREFIX = "/Webhook"

_BLOCKED_HOSTS = {
    "localhost",
    "metadata.google.internal",
    "metadata.google.com",
}


def community_route_prefix(plugin_id: str, *, webhook: bool) -> str:
    """社区插件路由强制命名空间，禁止挂到 /api 或 /。"""
    if webhook:
        return f"{PLUGIN_WEBHOOK_PREFIX}/{plugin_id}"
    return f"{PLUGIN_PAGE_PREFIX}/{plugin_id}"


def sanitize_nav_href(href: str) -> str:
    text = (href or "").strip()
    if not text.startswith("/") or text.startswith("//"):
        raise ValueError("导航地址必须是站内路径")
    return text


def assert_public_http_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("插件 HTTP 只允许 http/https")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL 缺少主机名")
    if host in _BLOCKED_HOSTS or host.endswith(".localhost"):
        raise ValueError("禁止访问本地或元数据地址")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise ValueError("禁止访问内网或保留地址")


def validate_github_source(owner: str, repo: str, ref: str) -> None:
    if not _GH_NAME.fullmatch(owner or "") or not _GH_NAME.fullmatch(repo or ""):
        raise ValueError("GitHub 仓库名不合法")
    if not _GH_REF.fullmatch(ref or "HEAD"):
        raise ValueError("GitHub 版本引用不合法")


def resolve_plugin_icon(package_dir: Path, manifest: PluginManifest) -> Path | None:
    name = (manifest.icon or "").strip()
    if not name:
        name = "icon.svg"
    if "/" in name or "\\" in name or not _ICON_NAME.fullmatch(name):
        return None
    suffix = Path(name).suffix.lower()
    if suffix not in _ICON_SUFFIXES:
        return None
    root = package_dir.resolve()
    target = (root / name).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return None
    return target


def resolve_plugin_doc(package_dir: Path, names: tuple[str, ...]) -> Path | None:
    """只允许插件包根目录下的 Markdown 文件名，禁止路径穿越。"""
    root = package_dir.resolve()
    for name in names:
        text = (name or "").strip()
        if not text or "/" in text or "\\" in text or not _DOC_NAME.fullmatch(text):
            continue
        target = (root / text).resolve()
        if target.is_relative_to(root) and target.is_file():
            return target
    return None


def mask_plugin_config(config: dict[str, Any]) -> dict[str, Any]:
    from app.plugins.store import _looks_like_secret

    out: dict[str, Any] = {}
    for key, value in (config or {}).items():
        if _looks_like_secret(str(key)):
            out[key] = "***" if value not in (None, "") else ""
        else:
            out[key] = value
    return out


def blank_secret_config(config: dict[str, Any]) -> dict[str, Any]:
    """给配置表单：密钥键留空，保存时由仓储合并旧值。"""
    from app.plugins.store import _looks_like_secret

    out: dict[str, Any] = {}
    for key, value in (config or {}).items():
        if _looks_like_secret(str(key)):
            out[key] = ""
        else:
            out[key] = value
    return out

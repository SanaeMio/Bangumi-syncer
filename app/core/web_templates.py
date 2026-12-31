"""
全局 Jinja2 配置：子路径过滤器 p、公开前缀注入等。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .app_version import get_version
from .public_url import get_public_base_path, join_public

_templates: Jinja2Templates | None = None

# 静态文件 mtime 查询缓存：同一页面会输出十几个 static 链接，逐个 stat 是重复的
# 磁盘读取。按路径缓存 2 秒，开发态改文件后仍能较快换到新的查询版本号。
_STATIC_MTIME_TTL_SECONDS = 2.0
_static_mtime_cache: dict[str, tuple[float, str | None]] = {}


def _static_file_mtime(rel: str) -> str | None:
    """返回 static/xxx 对应文件的 mtime_ns（字符串），不存在/失败返回 None。"""
    now = time.monotonic()
    cached = _static_mtime_cache.get(rel)
    if cached is not None and now - cached[0] < _STATIC_MTIME_TTL_SECONDS:
        return cached[1]
    version: str | None = None
    try:
        file_path = _static_root() / rel[len("static/") :]
        if file_path.is_file():
            version = str(file_path.stat().st_mtime_ns)
    except OSError:
        version = None
    _static_mtime_cache[rel] = (now, version)
    return version


def _templates_dir() -> str:
    return str(Path(__file__).resolve().parent.parent.parent / "templates")


def _static_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "static"


def get_templates() -> Jinja2Templates:
    global _templates
    if _templates is None:
        _templates = Jinja2Templates(directory=_templates_dir())
        env = _templates.env
        env.filters["p"] = join_public
        _ver = get_version()

        def _static_v(path: str) -> str:
            base = join_public(path)
            version = _ver
            # 开发态静态文件改动时刷新查询版本，避免同版本号下命中 immutable 旧缓存
            rel = path.lstrip("/").split("?", 1)[0]
            if rel.startswith("static/"):
                mtime = _static_file_mtime(rel)
                if mtime is not None:
                    version = f"{_ver}.{mtime}"
            sep = "&" if "?" in base else "?"
            return f"{base}{sep}v={version}"

        env.filters["static_v"] = _static_v
        env.globals["get_public_base_path"] = get_public_base_path

        def public_base_path_json() -> Markup:
            return Markup(json.dumps(get_public_base_path()))

        env.globals["public_base_path_json"] = public_base_path_json

        # 注入 archive_enabled 函数供 base.html 侧边栏条件显示（避免在每个页面 context 中显式传递）
        def archive_enabled() -> bool:
            try:
                from app.plugins.builtin.bangumi_archive.archive import bangumi_archive

                return bool(bangumi_archive.enabled)
            except Exception:
                return False

        env.globals["archive_enabled"] = archive_enabled

        # 注入 replay_enabled 函数供 base.html 侧边栏条件显示
        # 规则与 is_replay_enabled 一致：[bangumi-replay] enabled 非 false（与 archive 解耦）
        def replay_enabled() -> bool:
            try:
                from ..utils.bangumi_api.collection import is_replay_enabled

                return bool(is_replay_enabled())
            except Exception:
                return False

        env.globals["replay_enabled"] = replay_enabled

        def nav_groups(current_path: str | None = None):
            from .navigation_registry import nav_groups as _nav_groups

            return _nav_groups(current_path)

        env.globals["nav_groups"] = nav_groups

        def nav_href_is_active(current_path: str, href: str) -> bool:
            from .navigation_registry import nav_href_is_active as _nav_active

            return _nav_active(current_path, href)

        env.globals["nav_href_is_active"] = nav_href_is_active

        def in_app_inbox_enabled() -> bool:
            try:
                from app.plugins.manager import plugin_manager

                if plugin_manager.get_runtime("builtin-notify-in-app") is None:
                    return True
                return plugin_manager.is_enabled("builtin-notify-in-app")
            except Exception:
                return True

        env.globals["in_app_inbox_enabled"] = in_app_inbox_enabled
    return _templates

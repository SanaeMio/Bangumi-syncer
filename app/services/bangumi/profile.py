"""Bangumi 用户公开资料（昵称 / 头像）查询与短期缓存。

配置页账号卡片需要展示 Bangumi 站点真实昵称与头像；OAuth 账号通常已在
账号记录中保存 ``nickname``/``avatar``，手工添加的历史账号可能为空。
本服务按用户名调用公开接口 ``/v0/users/{username}`` 补齐这两项，使用短超时
单次请求 + 进程内 TTL 缓存（成功 24 小时 / 失败 5 分钟），失败时返回空资料
交给前端继续显示用户名与首字母占位，不阻塞配置页也不暴露任何令牌。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from app.core.config import config_manager
from app.core.logging import logger
from app.utils.bangumi_api import BangumiApi
from app.utils.bgm_image_url import rewrite_bgm_image_url

# 成功资料缓存 24 小时；失败短缓存 5 分钟，避免外网异常时每次刷新都重复等待
PROFILE_SUCCESS_TTL_SECONDS = 24 * 60 * 60
PROFILE_FAILURE_TTL_SECONDS = 5 * 60
PROFILE_REQUEST_TIMEOUT_SECONDS = 3.0
PROFILE_CACHE_MAX_ENTRIES = 256


def _clean_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def extract_profile_nickname(raw: dict[str, Any]) -> str:
    """从用户资料响应中提取昵称（优先 nickname，兼容 name）。"""
    for key in ("nickname", "name"):
        value = _clean_text(raw.get(key))
        if value:
            return value
    return ""


def extract_profile_avatar(raw: dict[str, Any]) -> str:
    """从用户资料响应中提取头像 URL（兼容 avatar 字典或字符串）。"""
    avatar = raw.get("avatar")
    if isinstance(avatar, dict):
        for key in ("large", "medium", "small"):
            value = _clean_text(avatar.get(key))
            if value:
                return value
        return ""
    return _clean_text(avatar)


def resolve_profile_avatar_url(raw_url: str) -> str:
    """按现有 ``[dev] bgm_image_proxy`` 约定改写头像地址。"""
    url = _clean_text(raw_url)
    if url.startswith("//"):
        url = "https:" + url
    if not url:
        return ""
    image_proxy = _clean_text(config_manager.get("dev", "bgm_image_proxy", fallback=""))
    return rewrite_bgm_image_url(url, image_proxy)


class BangumiProfileService:
    """公开用户资料查询服务（TTL 缓存 + 同用户名单飞，失败降级为空资料）。"""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[dict[str, str], float]] = {}
        self._load_locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def clear_cache(self) -> None:
        with self._guard:
            self._cache.clear()
            self._load_locks.clear()

    def _get_load_lock(self, key: str) -> threading.Lock:
        with self._guard:
            lock = self._load_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._load_locks[key] = lock
            return lock

    @staticmethod
    def _fetch_remote(username: str) -> dict[str, Any] | None:
        dev = config_manager.get_dev_http_snapshot()
        api = BangumiApi(
            http_proxy=dev["script_proxy"],
            ssl_verify=dev["ssl_verify"],
            bgm_api_proxy=dev["bgm_api_proxy"],
            bgm_next_proxy=dev["bgm_next_proxy"],
            ech_mode=dev["ech_mode"],
        )
        try:
            return api.get_user_public(
                username, timeout=PROFILE_REQUEST_TIMEOUT_SECONDS
            )
        finally:
            api.close()

    def _load_profile(self, username: str) -> dict[str, str] | None:
        try:
            raw = self._fetch_remote(username)
            if not isinstance(raw, dict):
                return None
            nickname = extract_profile_nickname(raw)
            raw_avatar = extract_profile_avatar(raw)
        except Exception as e:
            logger.warning(f"Bangumi 用户资料查询异常（{username}）: {e}")
            return None
        if not nickname and not raw_avatar:
            return None
        return {"username": username, "nickname": nickname, "raw_avatar": raw_avatar}

    def _get_profile_entry(self, username: str) -> dict[str, str]:
        """返回内部缓存条目（头像为原始 URL，响应时再按反代配置改写）。"""
        name = _clean_text(username)
        if not name:
            return {"username": "", "nickname": "", "raw_avatar": ""}
        key = name.casefold()
        now = time.monotonic()
        with self._guard:
            cached = self._cache.get(key)
            if cached and cached[1] > now:
                return dict(cached[0])

        # 同一用户名的并发请求只触发一次远程查询
        with self._get_load_lock(key):
            now = time.monotonic()
            with self._guard:
                cached = self._cache.get(key)
                if cached and cached[1] > now:
                    return dict(cached[0])
            profile = self._load_profile(name)
            ttl = (
                PROFILE_FAILURE_TTL_SECONDS
                if profile is None
                else PROFILE_SUCCESS_TTL_SECONDS
            )
            result = profile or {"username": name, "nickname": "", "raw_avatar": ""}
            with self._guard:
                self._cache[key] = (dict(result), time.monotonic() + ttl)
                while len(self._cache) > PROFILE_CACHE_MAX_ENTRIES:
                    oldest = next(iter(self._cache))
                    self._cache.pop(oldest, None)
            return dict(result)

    def get_profile_with_raw(self, username: str) -> dict[str, str]:
        """返回 ``{username, nickname, avatar, raw_avatar}``。

        ``avatar`` 为按当前反代配置改写后的展示地址，``raw_avatar`` 为原始地址，
        供账号记录持久化缓存使用。
        """
        entry = self._get_profile_entry(username)
        raw_avatar = entry.get("raw_avatar", "")
        return {
            "username": entry["username"],
            "nickname": entry["nickname"],
            "avatar": resolve_profile_avatar_url(raw_avatar),
            "raw_avatar": raw_avatar,
        }

    def get_profile(self, username: str) -> dict[str, str]:
        """返回 ``{username, nickname, avatar}``；任何失败都降级为空字符串。"""
        data = self.get_profile_with_raw(username)
        return {
            "username": data["username"],
            "nickname": data["nickname"],
            "avatar": data["avatar"],
        }


bangumi_profile_service = BangumiProfileService()

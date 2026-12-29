"""Bangumi OAuth 认证服务（委托通用 OAuth 抽象层实现）。

授权 URL 构建、令牌交换/刷新、CSRF state 管理统一由
``app.services.oauth`` 的通用 ``OAuthService`` 处理；本模块仅负责
Bangumi 特有的令牌落地（写入数据库 ``bangumi_accounts`` 表）与连接状态查询。
"""

import os
import threading
import time

from app.core.accounts import (
    get_bangumi_account,
    get_primary_bangumi_account,
    list_bangumi_accounts,
    save_bangumi_account,
    set_primary_bangumi_account,
)
from app.core.config import config_manager
from app.core.public_url import get_public_base_path
from app.services.oauth import get_oauth_service, get_provider

# Bangumi OAuth 应用凭证解析优先级：
#   1) 配置文件 [bangumi-oauth] 段（用户在 UI 手动填写）
#   2) 环境变量 BANGUMI_OAUTH_CLIENT_ID / BANGUMI_OAUTH_CLIENT_SECRET（运行时覆盖）
#   3) 内置占位（仓库默认）。维护者在 GitHub Actions 的 Secrets 中配置真实官方应用凭证，
#      由构建流程注入后随分发产物（Docker 镜像 / Release zip）内置，用户即可开箱即用授权，
#      无需自行前往 bgm.tv/dev/app 注册；公开仓库源码中始终只是占位，不会泄露真实密钥。
# 注意：占位字符串彼此独立，便于构建时用 sed 精确替换。
BUILTIN_OAUTH_CLIENT_ID = "bgm_REPLACE_WITH_GH_CLIENT_ID"
BUILTIN_OAUTH_CLIENT_SECRET = "REPLACE_WITH_GH_CLIENT_SECRET"
DEFAULT_OAUTH_CLIENT_ID = os.environ.get(
    "BANGUMI_OAUTH_CLIENT_ID", BUILTIN_OAUTH_CLIENT_ID
)
DEFAULT_OAUTH_CLIENT_SECRET = os.environ.get(
    "BANGUMI_OAUTH_CLIENT_SECRET", BUILTIN_OAUTH_CLIENT_SECRET
)

# 本地回退地址（当未显式配置 redirect_uri 时使用）
DEFAULT_LOCAL_BASE = "http://localhost:8000"
# 统一的 OAuth 回调路径
OAUTH_CALLBACK_PATH = "/api/oauth/bangumi/callback"


def get_app_credentials() -> tuple[str, str]:
    """返回 (client_id, client_secret)。

    解析优先级：配置文件 ``[bangumi-oauth]`` -> 环境变量注入的内置默认值。
    """
    client_id = (
        config_manager.get("bangumi-oauth", "client_id", fallback="") or ""
    ).strip()
    client_secret = (
        config_manager.get("bangumi-oauth", "client_secret", fallback="") or ""
    ).strip()
    if not client_id:
        client_id = DEFAULT_OAUTH_CLIENT_ID
    if not client_secret:
        client_secret = DEFAULT_OAUTH_CLIENT_SECRET
    return client_id, client_secret


def get_redirect_uri() -> str:
    """返回 OAuth 回调地址。

    优先使用配置 ``[bangumi-oauth] redirect_uri``；未配置时基于公开基址推导。
    """
    configured = (
        config_manager.get("bangumi-oauth", "redirect_uri", fallback="") or ""
    ).strip()
    if configured:
        return configured
    base = (get_public_base_path() or "").strip().rstrip("/")
    if not base:
        base = DEFAULT_LOCAL_BASE
    return f"{base}{OAUTH_CALLBACK_PATH}"


class BangumiAuthService:
    """Bangumi OAuth 服务。"""

    def __init__(self) -> None:
        self.oauth = get_oauth_service()
        # per-section 刷新锁：避免并发请求重复刷新同一账号 token
        self._refresh_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _get_refresh_lock(self, section: str) -> threading.Lock:
        """获取指定账号的刷新锁（per-section，避免不同账号互相阻塞）。"""
        with self._locks_guard:
            lock = self._refresh_locks.get(section)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[section] = lock
            return lock

    @staticmethod
    def _is_expiring_soon(acc: dict) -> bool:
        """判断账号 token 是否临近过期（提前 1 小时阈值）。"""
        expires_at = acc.get("expires_at")
        if not expires_at:
            return False
        try:
            expires_at_ts = int(expires_at)
        except (TypeError, ValueError):
            return False
        return expires_at_ts - int(time.time()) <= 3600

    @classmethod
    def needs_refresh(cls, acc: dict | None) -> bool:
        """判断账号配置是否需要触发 OAuth 自动续期（纯内存判断，不发请求）。"""
        if not acc:
            return False
        if (acc.get("auth_method") or "manual") != "oauth":
            return False
        if not str(acc.get("refresh_token") or "").strip():
            return False
        return cls._is_expiring_soon(acc)

    def _do_refresh(self, section: str, acc: dict) -> bool:
        """实际执行 token 刷新（不含锁，由调用方持锁后调用）。"""
        refresh_token = (acc.get("refresh_token") or "").strip()
        if not refresh_token:
            return False
        try:
            token = self.oauth.refresh_token("bangumi", refresh_token)
        except Exception as e:
            # 刷新失败（如 refresh_token 已失效），交由上层提示重新授权；
            # 记录日志避免异常被静默吞没导致排障困难
            from app.core.logging import logger

            logger.warning(
                f"刷新账号 '{section}' 的 Bangumi token 失败: {e}，可能需要重新授权"
            )
            return False
        self._persist_token(token, section)
        return True

    def get_app_credentials(self) -> tuple[str, str]:
        return get_app_credentials()

    def get_redirect_uri(self) -> str:
        return get_redirect_uri()

    def get_auth_url(self, redirect_uri: str | None = None) -> tuple[str, str]:
        """生成授权 URL 与一次性 state。

        返回 ``(auth_url, state)``；未配置 client_id 时抛出异常。

        ``redirect_uri`` 接受前端动态传入的回调地址（浏览器能访问发起授权的地址，自然也能
        接收 302 重定向回来，无需公网固定回调）。``redirect_uri`` 会绑定到
        state 落库，回调换 token 时还原，保证 authorize 与 token 交换用同一
        redirect_uri（OAuth 2.0 要求）。未传时回退 provider 默认（INI 配置或
        站点公开基址推导）。
        """
        client_id, _ = self.get_app_credentials()
        if not client_id:
            raise ValueError(
                "尚未配置 Bangumi OAuth 应用的 client_id。请在设置中填写，"
                "或通过环境变量 BANGUMI_OAUTH_CLIENT_ID 注入。"
            )
        account_key = self._primary_section_name() or "bangumi"
        # 将动态 redirect_uri 绑定到 state，回调时还原
        effective_redirect = (redirect_uri or "").strip() or self.get_redirect_uri()
        state = self.oauth.create_state(
            "bangumi", account_key, redirect_uri=effective_redirect
        )
        provider = get_provider("bangumi")
        return (
            self.oauth.build_authorize_url(
                provider, state=state, redirect_uri_override=effective_redirect
            ),
            state,
        )

    def verify_state(self, state: str) -> bool:
        """校验 state 是否有效（校验后消费，不可重复使用）。"""
        return self.oauth.consume_state("bangumi", state) is not None

    def exchange_code_for_token(self, code: str, state: str) -> dict:
        """用授权码换取访问令牌并落地。state 无效时抛出异常。"""
        result = self.oauth.consume_state("bangumi", state)
        if result is None:
            raise ValueError("OAuth state 校验失败，请重新发起授权")
        # 从 state 还原发起授权时的 redirect_uri，保证 authorize 与 token
        # 交换用同一 redirect_uri（OAuth 2.0 要求）；为空则用 provider 默认
        redirect_uri = result.get("redirect_uri") or None
        token = self.oauth.exchange_code(
            "bangumi", code, redirect_uri_override=redirect_uri
        )
        self._persist_token(token)
        return token

    def refresh_primary_token(self, section: str | None = None) -> bool:
        """刷新当前首选账号的访问令牌；成功返回 True。

        使用 per-section 锁确保同一账号同一时刻只有一个刷新操作，
        避免并发请求重复调用 OAuth refresh 接口（可能触发限流）或
        后刷新的覆盖先刷新的导致 token 失效。
        """
        section = section or self._primary_section_name()
        if not section:
            return False
        lock = self._get_refresh_lock(section)
        with lock:
            acc = get_bangumi_account(section)
            if not acc:
                return False
            return self._do_refresh(section, acc)

    def refresh_primary_token_if_needed(self, section: str | None = None) -> bool:
        """按需刷新：仅当采用 OAuth 且临近/已经过期时才刷新。

        持锁后 double-check 过期时间，避免并发场景下多个线程同时触发刷新
        重复调用 OAuth 接口（可能触发限流）或后刷新的使先刷新的 token 失效。
        """
        section = section or self._primary_section_name()
        if not section:
            return False
        acc = get_bangumi_account(section)
        if not acc:
            return False
        if (acc.get("auth_method") or "manual") != "oauth":
            return False
        if not self._is_expiring_soon(acc):
            return False
        # 临近过期：加锁后 double-check，避免并发重复刷新
        lock = self._get_refresh_lock(section)
        with lock:
            acc = get_bangumi_account(section)
            if not acc or (acc.get("auth_method") or "manual") != "oauth":
                return False
            if not self._is_expiring_soon(acc):
                # 已被并发线程刷新，无需重复
                return False
            return self._do_refresh(section, acc)

    # ── 令牌落地与状态查询（Bangumi 特有，DB 为唯一真相源）────
    def _persist_token(self, token: dict, section: str | None = None) -> None:
        """将令牌写入数据库（upsert 账号）。

        定位策略（对齐 Trakt 的"授权后添加账号"语义）：

        - ``section`` 显式传入（刷新场景）：更新指定 section 的 token
        - ``section`` 为 None（授权场景）：按 token 中的 ``user_id`` 查找已存在账号，
          找到则更新（保留 media_server_usernames 等用户配置），未找到则新建账号
          到列表，section_name 取 ``bangumi-{user_id}``。

        首选策略：新建账号总是自动首选（用户主动授权说明想用此账号，对齐 Trakt
        行为）；更新已存在账号保留原首选状态。

        注意：Bangumi OAuth 令牌响应仅携带 ``user_id``，不包含
        ``username``/``nickname``/``avatar``。需用 access_token 调用
        ``/v0/me`` 补全用户信息，否则 username 会回退为数字 ID，导致
        ``/v0/users/{username}/collections`` 等接口 404。
        """
        access_token = token.get("access_token")
        refresh_token = token.get("refresh_token")
        expires_in = int(token.get("expires_in", 0) or 0)
        expires_at = int(time.time()) + expires_in if expires_in else 0

        user_id = token.get("user_id")

        # ── 定位目标账号 ──
        existing: dict = {}
        if section:
            # 显式指定 section（刷新场景）
            existing = get_bangumi_account(section) or {}
        elif user_id is not None:
            # 授权场景：按 user_id 查找已存在账号，避免覆盖其他账号
            user_id_str = str(user_id)
            for acc in list_bangumi_accounts():
                if str(acc.get("bangumi_user_id") or "") == user_id_str:
                    existing = acc
                    section = acc["section_name"]
                    break
            if not existing:
                # 新账号：section_name 用 bangumi-{user_id}，避免与系统功能段冲突
                section = f"bangumi-{user_id_str}"
        else:
            # 无 user_id 也无 section：回退到首选账号（兼容边界场景）
            section = self._primary_section_name() or "bangumi"
            existing = get_bangumi_account(section) or {}
        if not section:
            # 既有账号记录缺 section_name 等异常数据时兜底，保证落库键非空
            section = self._primary_section_name() or "bangumi"

        # ── 补全用户信息（username/nickname/avatar）────────────
        # Bangumi OAuth 令牌响应不携带 username/nickname/avatar，
        # 需用 access_token 调用 /v0/me 获取，避免 username 回退为数字 ID。
        # 网络请求在锁外执行，落库前再在共享账号写锁内重读最新记录，
        # 避免并发资料缓存/用户编辑的旧快照覆盖新 token 或绑定字段。
        me_info = self._fetch_me_info(access_token) if access_token else None
        from app.core.accounts import account_write_lock

        with account_write_lock:
            if section:
                latest_existing = get_bangumi_account(section)
                if latest_existing:
                    existing = latest_existing
            if me_info:
                # /v0/me 返回的 username 是字符串昵称，用于 API 路径
                username = me_info.get("username") or existing.get("username", "")
                nickname = me_info.get("nickname") or existing.get("nickname", "")
                avatar_obj = me_info.get("avatar")
                if isinstance(avatar_obj, dict):
                    avatar_url = (
                        avatar_obj.get("large")
                        or avatar_obj.get("medium")
                        or avatar_obj.get("small")
                        or ""
                    ) or existing.get("avatar", "")
                else:
                    avatar_url = existing.get("avatar", "")
                # user_id 也以 /v0/me 为准（令牌响应的 user_id 可能不是字符串）
                if me_info.get("id") is not None:
                    user_id = me_info.get("id")
            else:
                # /v0/me 调用失败时保留已有用户资料，避免把 username 覆盖为数字 ID
                username = (
                    existing.get("username", "")
                    or token.get("username")
                    or (str(user_id) if user_id is not None else "")
                )
                nickname = token.get("nickname") or existing.get("nickname") or ""
                avatar_raw = token.get("avatar")
                if isinstance(avatar_raw, dict):
                    avatar_url = (
                        avatar_raw.get("large")
                        or avatar_raw.get("medium")
                        or avatar_raw.get("small")
                        or ""
                    ) or existing.get("avatar", "")
                elif isinstance(avatar_raw, str):
                    avatar_url = avatar_raw or existing.get("avatar", "")
                else:
                    avatar_url = existing.get("avatar", "")

            # 新建账号自动首选（用户主动授权说明想用此账号，对齐 Trakt 行为）；
            # 更新已存在账号保留原首选状态与原启用状态
            is_new_account = not existing
            was_primary = bool(existing.get("is_primary") or False)
            was_enabled = bool(existing.get("enabled", True))

            account = {
                "section_name": section,
                "username": username,
                "media_server_usernames": existing.get("media_server_usernames") or [],
                "auth_method": "oauth",
                "access_token": access_token or "",
                "refresh_token": refresh_token or "",
                "token_type": token.get("token_type") or "Bearer",
                "expires_at": expires_at or None,
                "bangumi_user_id": (
                    str(user_id)
                    if user_id is not None
                    else existing.get("bangumi_user_id", "")
                ),
                "nickname": nickname,
                "avatar": avatar_url,
                "private": bool(existing.get("private") or False),
                "sync_preferences": existing.get("sync_preferences"),
                "is_primary": is_new_account or was_primary,
                "enabled": was_enabled,
            }
            save_bangumi_account(account)
            if is_new_account:
                set_primary_bangumi_account(section)

    @staticmethod
    def _fetch_me_info(access_token: str) -> dict | None:
        """用 access_token 调用 /v0/me 获取当前用户信息。

        失败时返回 None，不阻断令牌落地（username 会回退为 user_id，
        用户可手动修正或重新授权）。
        """
        try:
            from app.core.config import config_manager
            from app.utils.bangumi_api import BangumiApi

            dev = config_manager.get_dev_http_snapshot()
            api = BangumiApi(
                access_token=access_token,
                private=True,
                http_proxy=dev["script_proxy"],
                ssl_verify=dev["ssl_verify"],
                bgm_api_proxy=dev["bgm_api_proxy"],
                bgm_next_proxy=dev["bgm_next_proxy"],
                ech_mode=dev["ech_mode"],
            )
            try:
                return api.get_me()
            finally:
                api.close()
        except Exception as e:
            from app.core.logging import logger

            logger.warning(
                f"Bangumi OAuth: 调用 /v0/me 获取用户信息失败: {e}，"
                f"username 将回退为 user_id（可能影响 /v0/users/{{username}} 接口）"
            )
            return None

    def _primary_section_name(self) -> str | None:
        """返回当前首选 Bangumi 账号配置段名（DB 为唯一真相源）。"""
        acc = get_primary_bangumi_account()
        return acc.get("section_name") if acc else None

    def disconnect(self, section: str | None = None) -> bool:
        """断开指定账号的 OAuth 关联：回退到手动模式，清除刷新令牌与过期时间。

        保留已存在的访问令牌（``access_token``）以便手动模式继续同步；
        若该账号本就非 OAuth 模式则视为成功但不做改动。

        ``section`` 为空时回退到当前首选账号（兼容旧调用方）。
        """
        section = section or self._primary_section_name()
        if not section:
            return False
        acc = get_bangumi_account(section)
        if not acc:
            return False
        acc["auth_method"] = "manual"
        acc["refresh_token"] = ""
        acc["expires_at"] = None
        save_bangumi_account(acc)
        return True


# 模块级单例（供 API 路由使用）
bangumi_auth_service = BangumiAuthService()

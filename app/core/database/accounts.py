"""
Bangumi 账号仓库（含 OAuth 令牌）。

将原本散落在 INI 各 ``[bangumi-*]`` 段的账号配置统一迁移到 SQLite，
以「账号列表」作为唯一真相源：列表长度=1 即单用户，无需单/多分支判断。

设计要点：
- token（access_token / refresh_token）经 Fernet 对称加密后落库，密钥由
  ``[auth] secret_key`` 经 HKDF 派生（复用 ``config_secret_crypto``）；
  仓储层在写入时加密、读取时解密，上层无感知。
- ``section_name`` 为账号唯一键：旧单用户段为 ``bangumi``，多用户段为 ``bangumi-{username}``。
- ``is_primary`` 取代「首个映射段即首选」的隐式逻辑，前端可切换首选账号。
- ``enabled`` 控制账号是否参与任务同步（与 is_primary 的首选职责分离），
  停用后该账号不被同步枚举命中，用于多账号场景下的临时停用。
- OAuth 授权过程中的 CSRF state 存于独立的 ``oauth_states`` 表（带 TTL）。
"""

import json
import time

from ..config_secret_crypto import decrypt as _decrypt_token, encrypt as _encrypt_token
from .base_repository import BaseRepository

_BANGUMI_ACCOUNT_COLUMNS = [
    "id",
    "section_name",
    "username",
    "media_server_usernames",
    "auth_method",
    "access_token",
    "refresh_token",
    "token_type",
    "expires_at",
    "bangumi_user_id",
    "nickname",
    "avatar",
    "private",
    "is_primary",
    "enabled",
    "sync_preferences",
    "created_at",
    "updated_at",
]


def _now() -> int:
    return int(time.time())


def _to_json_dict(value) -> str:
    """规范化账号 sync_preferences 为 JSON 对象字符串。"""
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return json.dumps(parsed, ensure_ascii=False)
        except (ValueError, TypeError):
            pass
    return "{}"


def _from_json_dict(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _to_json_list(value) -> str:
    """规范化 media_server_usernames 为 JSON 字符串。"""
    if value is None:
        return "[]"
    if isinstance(value, str):
        # 兼容 INI 中可能的逗号分隔写法（含中文逗号，与 parse_media_server_username_value 对齐）
        normalized = value.replace("，", ",")
        if "," in normalized:
            return json.dumps([v.strip() for v in normalized.split(",") if v.strip()])
        return json.dumps([value]) if value.strip() else "[]"
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value))
    if isinstance(value, (int, float)):
        return json.dumps([str(value)])
    return "[]"


def _from_json_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            data = json.loads(value)
            return data if isinstance(data, list) else []
        except (ValueError, TypeError):
            return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


class BangumiAccountRepository(BaseRepository):
    """Bangumi 账号（含 OAuth 令牌）的增删改查。"""

    def save_account(self, account: dict) -> bool:
        """保存或更新一个账号（按 section_name upsert）。

        使用 ``INSERT ... ON CONFLICT DO UPDATE`` 单语句原子 upsert，
        避免 SELECT-then-INSERT 在多 worker 并发下撞 UNIQUE 约束。
        """
        section = account.get("section_name")
        if not section:
            return False

        has_sync_prefs = (
            "sync_preferences" in account and account["sync_preferences"] is not None
        )
        sync_prefs_json = (
            _to_json_dict(account.get("sync_preferences")) if has_sync_prefs else "{}"
        )
        sync_prefs_update_clause = (
            "                    sync_preferences = excluded.sync_preferences,\n"
            if has_sync_prefs
            else ""
        )

        def _write(conn):
            cursor = conn.cursor()
            now = _now()
            cursor.execute(
                f"""
                INSERT INTO bangumi_accounts
                (section_name, username, media_server_usernames, auth_method,
                 access_token, refresh_token, token_type, expires_at,
                 bangumi_user_id, nickname, avatar, private, is_primary, enabled,
                 sync_preferences, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(section_name) DO UPDATE SET
                    username = excluded.username,
                    media_server_usernames = excluded.media_server_usernames,
                    auth_method = excluded.auth_method,
                    access_token = excluded.access_token,
                    refresh_token = excluded.refresh_token,
                    token_type = excluded.token_type,
                    expires_at = excluded.expires_at,
                    bangumi_user_id = excluded.bangumi_user_id,
                    nickname = excluded.nickname,
                    avatar = excluded.avatar,
                    private = excluded.private,
                    is_primary = excluded.is_primary,
                    enabled = excluded.enabled,
{sync_prefs_update_clause}                    updated_at = excluded.updated_at
                """,
                (
                    section,
                    account.get("username", ""),
                    _to_json_list(account.get("media_server_usernames")),
                    account.get("auth_method", "manual"),
                    _encrypt_token(account.get("access_token") or ""),
                    _encrypt_token(account.get("refresh_token") or ""),
                    account.get("token_type", "Bearer"),
                    account.get("expires_at"),
                    account.get("bangumi_user_id", ""),
                    account.get("nickname", ""),
                    account.get("avatar", ""),
                    1 if account.get("private") else 0,
                    1 if account.get("is_primary") else 0,
                    # 缺省为启用：调用方未显式指定时不改变「已配置账号均参与同步」的行为
                    1 if account.get("enabled", True) else 0,
                    sync_prefs_json,
                    now,
                    now,
                ),
            )
            return True

        return self._run_write(_write, error_msg="保存 Bangumi 账号失败", default=False)

    def get_account(self, section_name: str) -> dict | None:
        """按 section_name 获取账号，不存在返回 None。"""

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT {} FROM bangumi_accounts WHERE section_name = ?".format(
                    ", ".join(_BANGUMI_ACCOUNT_COLUMNS)
                ),
                (section_name,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return _row_to_account(row)

        return self._run_read(_read, error_msg="获取 Bangumi 账号失败", default=None)

    def list_accounts(self) -> list[dict]:
        """列出全部账号（按 id 升序）。"""

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT {} FROM bangumi_accounts ORDER BY id ASC".format(
                    ", ".join(_BANGUMI_ACCOUNT_COLUMNS)
                )
            )
            return [_row_to_account(r) for r in cursor.fetchall()]

        return self._run_read(_read, error_msg="列出 Bangumi 账号失败", default=[])

    def get_primary_account(self) -> dict | None:
        """获取当前首选账号（is_primary=1）；无首选时返回首个。"""

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT {} FROM bangumi_accounts WHERE is_primary = 1 "
                "ORDER BY id ASC LIMIT 1".format(", ".join(_BANGUMI_ACCOUNT_COLUMNS))
            )
            row = cursor.fetchone()
            if row:
                return _row_to_account(row)
            cursor.execute(
                "SELECT {} FROM bangumi_accounts ORDER BY id ASC LIMIT 1".format(
                    ", ".join(_BANGUMI_ACCOUNT_COLUMNS)
                )
            )
            row = cursor.fetchone()
            return _row_to_account(row) if row else None

        return self._run_read(
            _read, error_msg="获取首选 Bangumi 账号失败", default=None
        )

    def delete_account(self, section_name: str) -> bool:
        """删除账号，返回是否影响到行。"""

        def _write(conn):
            cursor = conn.execute(
                "DELETE FROM bangumi_accounts WHERE section_name = ?", (section_name,)
            )
            return cursor.rowcount

        affected = self._run_write(_write, error_msg="删除 Bangumi 账号失败", default=0)
        return affected > 0

    def set_primary(self, section_name: str) -> bool:
        """将指定账号设为首选，其余置非首选。"""

        def _write(conn):
            cursor = conn.cursor()
            cursor.execute("UPDATE bangumi_accounts SET is_primary = 0")
            cursor.execute(
                "UPDATE bangumi_accounts SET is_primary = 1 WHERE section_name = ?",
                (section_name,),
            )
            return True

        return self._run_write(_write, error_msg="设置首选账号失败", default=False)

    def set_enabled(self, section_name: str, enabled: bool) -> bool:
        """启用/停用指定账号；停用后该账号不参与任务同步。"""

        def _write(conn):
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE bangumi_accounts SET enabled = ? WHERE section_name = ?",
                (1 if enabled else 0, section_name),
            )
            return cursor.rowcount > 0

        return self._run_write(_write, error_msg="设置账号启用状态失败", default=False)

    def update_token(self, section_name: str, token: dict) -> bool:
        """仅更新令牌相关字段（OAuth 授权/刷新后回写）。"""

        def _write(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM bangumi_accounts WHERE section_name = ?",
                (section_name,),
            )
            if not cursor.fetchone():
                return False
            cursor.execute(
                """
                UPDATE bangumi_accounts SET
                    access_token = ?,
                    refresh_token = ?,
                    token_type = ?,
                    expires_at = ?,
                    auth_method = 'oauth',
                    bangumi_user_id = ?,
                    nickname = ?,
                    avatar = ?,
                    updated_at = ?
                WHERE section_name = ?
                """,
                (
                    _encrypt_token(token.get("access_token") or ""),
                    _encrypt_token(token.get("refresh_token") or ""),
                    token.get("token_type", "Bearer"),
                    token.get("expires_at"),
                    token.get("bangumi_user_id", ""),
                    token.get("nickname", ""),
                    token.get("avatar", ""),
                    _now(),
                    section_name,
                ),
            )
            return True

        return self._run_write(_write, error_msg="更新 Bangumi 令牌失败", default=False)

    def count_accounts(self) -> int:
        """账号数量。"""

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM bangumi_accounts")
            return cursor.fetchone()[0]

        return self._run_read(_read, error_msg="统计账号失败", default=0)

    def list_account_sync_prefs(self) -> list[dict]:
        """免解密轻读全部账号的同步偏好与启用/绑定信息。

        不读取 access_token / refresh_token 列，避免同步热路径上反复触发
        HKDF 密钥派生与 Fernet 解密开销。
        """

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT section_name, username, media_server_usernames, "
                "is_primary, enabled, sync_preferences, "
                "(CASE WHEN access_token IS NOT NULL AND access_token != '' "
                "THEN 1 ELSE 0 END) AS has_token "
                "FROM bangumi_accounts ORDER BY id ASC"
            )
            result: list[dict] = []
            for row in cursor.fetchall():
                result.append(
                    {
                        "section_name": row[0],
                        "username": row[1] or "",
                        "media_server_usernames": _from_json_list(row[2]),
                        "is_primary": bool(row[3]),
                        "enabled": bool(row[4]),
                        "sync_preferences": _from_json_dict(row[5]),
                        "has_token": bool(row[6]),
                    }
                )
            return result

        return self._run_read(_read, error_msg="读取账号同步偏好失败", default=[])


def _row_to_account(row) -> dict:
    account = dict(zip(_BANGUMI_ACCOUNT_COLUMNS, row, strict=True))
    account["media_server_usernames"] = _from_json_list(
        account.get("media_server_usernames")
    )
    # 仓储层透明解密：DB 中存储 BGS1: 前缀密文，读取时还原明文供上层使用；
    # 历史明文数据（无前缀）decrypt 原样返回，平滑兼容
    account["access_token"] = _decrypt_token(account.get("access_token"))
    account["refresh_token"] = _decrypt_token(account.get("refresh_token"))
    account["private"] = bool(account.get("private"))
    account["is_primary"] = bool(account.get("is_primary"))
    account["enabled"] = bool(account.get("enabled", True))
    account["sync_preferences"] = _from_json_dict(account.get("sync_preferences"))
    return account


class OAuthStateRepository(BaseRepository):
    """OAuth 授权过程中的 CSRF state（临时会话，带 TTL）。"""

    def save_state(
        self,
        state: str,
        section_name: str,
        expires_at: int,
        provider: str = "",
        redirect_uri: str = "",
        code_verifier: str = "",
    ) -> bool:
        """保存一个授权 state（provider 用于区分不同 OAuth 来源）。

        ``redirect_uri`` 用于存发起授权时使用的回调地址，回调换 token 时
        还原以保证 authorize 与 token 交换用同一 redirect_uri（OAuth 2.0 要求）。
        ``code_verifier`` 用于 PKCE（RFC 7636）流程在回调换 token 时提交校验。
        """

        def _write(conn):
            conn.execute(
                """
                INSERT OR REPLACE INTO oauth_states
                (state, section_name, provider, created_at, expires_at, redirect_uri, code_verifier)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state,
                    section_name,
                    provider,
                    _now(),
                    expires_at,
                    redirect_uri,
                    code_verifier,
                ),
            )
            return True

        return self._run_write(_write, error_msg="保存 OAuth state 失败", default=False)

    def get_state(self, state: str) -> dict | None:
        """获取并校验 state；过期或不存在返回 None（同时清理过期项）。"""

        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT state, section_name, provider, created_at, expires_at, "
                "redirect_uri, code_verifier "
                "FROM oauth_states WHERE state = ?",
                (state,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            record = {
                "state": row[0],
                "section_name": row[1],
                "provider": row[2],
                "created_at": row[3],
                "expires_at": row[4],
                "redirect_uri": row[5] if len(row) > 5 else "",
                "code_verifier": row[6] if len(row) > 6 else "",
            }
            if record["expires_at"] and _now() >= record["expires_at"]:
                cursor.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
                return None
            return record

        return self._run_read(_read, error_msg="读取 OAuth state 失败", default=None)

    def delete_state(self, state: str) -> bool:
        """删除 state（授权完成后调用）。"""

        def _write(conn):
            cursor = conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
            return cursor.rowcount

        affected = self._run_write(_write, error_msg="删除 OAuth state 失败", default=0)
        return affected > 0

    def cleanup_expired(self) -> int:
        """清理所有过期 state，返回删除行数。"""

        def _write(conn):
            cursor = conn.execute(
                "DELETE FROM oauth_states WHERE expires_at IS NOT NULL "
                "AND expires_at <= ?",
                (_now(),),
            )
            return cursor.rowcount

        return self._run_write(_write, error_msg="清理过期 OAuth state 失败", default=0)

"""插件持久化：启停、版本、加密配置与 KV。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .base_repository import BaseRepository

_SCHEMA_HOOKS: dict[str, Any] = {}


def register_schema_hook(plugin_id: str, ensure_fn: Any) -> None:
    """插件自有表在还原点替换 DB 后仍能建表。"""
    _SCHEMA_HOOKS[plugin_id] = ensure_fn


def unregister_schema_hook(plugin_id: str) -> None:
    _SCHEMA_HOOKS.pop(plugin_id, None)


def run_schema_hooks() -> None:
    for plugin_id, fn in list(_SCHEMA_HOOKS.items()):
        try:
            fn()
        except Exception:
            from ..logging import logger

            logger.warning(f"插件表结构检查失败: {plugin_id}")


class PluginRepository(BaseRepository):
    """plugins / plugin_kv / plugin_migrations。"""

    def __init__(self, conn):
        super().__init__(conn)
        self._ensure_table()

    def _ensure_table(self) -> None:
        def _write(conn):
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS plugins (
                    plugin_id TEXT PRIMARY KEY,
                    origin TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    version TEXT,
                    config_version INTEGER NOT NULL DEFAULT 1,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    source_spec TEXT,
                    installed_ref TEXT,
                    installed_commit TEXT,
                    update_channel TEXT DEFAULT 'stable',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    installed_at TEXT,
                    updated_at TEXT,
                    last_started_at TEXT
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS plugin_kv (
                    plugin_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT,
                    PRIMARY KEY (plugin_id, key)
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS plugin_migrations (
                    name TEXT PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

        self._run_write(_write, error_msg="创建插件表失败")

    def get_row(self, plugin_id: str) -> dict[str, Any] | None:
        def _read(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM plugins WHERE plugin_id = ?", (plugin_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cursor.description]
            return dict(zip(cols, row, strict=False))

        return self._run_read(_read, error_msg=f"读取插件记录失败: {plugin_id}")

    def list_rows(self) -> list[dict[str, Any]]:
        def _read(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM plugins ORDER BY plugin_id")
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]

        return self._run_read(_read, error_msg="列出插件记录失败", default=[]) or []

    def upsert(self, plugin_id: str, **fields: Any) -> None:
        now = datetime.now(timezone.utc).isoformat()
        fields = dict(fields)
        fields.setdefault("updated_at", now)

        def _write(conn):
            existing = None
            cursor = conn.cursor()
            cursor.execute(
                "SELECT plugin_id FROM plugins WHERE plugin_id = ?", (plugin_id,)
            )
            if cursor.fetchone():
                existing = True
            if not existing:
                fields.setdefault("installed_at", now)
                fields.setdefault("origin", "builtin")
                fields.setdefault("enabled", 0)
                fields.setdefault("config_json", "{}")
                fields.setdefault("config_version", 1)
                cols = ["plugin_id", *fields.keys()]
                placeholders = ",".join("?" for _ in cols)
                cursor.execute(
                    f"INSERT INTO plugins ({','.join(cols)}) VALUES ({placeholders})",
                    [plugin_id, *fields.values()],
                )
            else:
                assignments = ", ".join(f"{k} = ?" for k in fields)
                cursor.execute(
                    f"UPDATE plugins SET {assignments} WHERE plugin_id = ?",
                    [*fields.values(), plugin_id],
                )
            conn.commit()

        self._run_write(_write, error_msg=f"保存插件记录失败: {plugin_id}")

    def delete_row(self, plugin_id: str) -> None:
        def _write(conn):
            cursor = conn.cursor()
            cursor.execute("DELETE FROM plugin_kv WHERE plugin_id = ?", (plugin_id,))
            cursor.execute("DELETE FROM plugins WHERE plugin_id = ?", (plugin_id,))
            conn.commit()

        self._run_write(_write, error_msg=f"删除插件记录失败: {plugin_id}")

    def kv_get(self, plugin_id: str, key: str) -> str | None:
        def _read(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT value FROM plugin_kv WHERE plugin_id = ? AND key = ?",
                (plugin_id, key),
            )
            row = cursor.fetchone()
            return None if row is None else row[0]

        return self._run_read(_read, error_msg="读取插件存储失败")

    def kv_set(self, plugin_id: str, key: str, value: str) -> None:
        def _write(conn):
            conn.execute(
                """
                INSERT INTO plugin_kv (plugin_id, key, value)
                VALUES (?, ?, ?)
                ON CONFLICT(plugin_id, key) DO UPDATE SET value = excluded.value
                """,
                (plugin_id, key, value),
            )
            conn.commit()

        self._run_write(_write, error_msg="写入插件存储失败")

    def kv_delete(self, plugin_id: str, key: str | None = None) -> None:
        def _write(conn):
            if key is None:
                conn.execute("DELETE FROM plugin_kv WHERE plugin_id = ?", (plugin_id,))
            else:
                conn.execute(
                    "DELETE FROM plugin_kv WHERE plugin_id = ? AND key = ?",
                    (plugin_id, key),
                )
            conn.commit()

        self._run_write(_write, error_msg="删除插件存储失败")

    def migration_applied(self, name: str) -> bool:
        def _read(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM plugin_migrations WHERE name = ?", (name,))
            return cursor.fetchone() is not None

        return bool(self._run_read(_read, error_msg="查询插件迁移标记失败"))

    def mark_migration(self, name: str) -> None:
        now = datetime.now(timezone.utc).isoformat()

        def _write(conn):
            conn.execute(
                "INSERT OR IGNORE INTO plugin_migrations (name, applied_at) VALUES (?, ?)",
                (name, now),
            )
            conn.commit()

        self._run_write(_write, error_msg="记录插件迁移标记失败")

    def _decode(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not row:
            return None
        decoded = dict(row)
        raw = decoded.get("config_json") or "{}"
        try:
            decoded["config"] = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except json.JSONDecodeError:
            decoded["config"] = {}
        if not isinstance(decoded.get("config"), dict):
            decoded["config"] = {}
        decoded["enabled"] = bool(decoded.get("enabled"))
        decoded["pinned"] = bool(decoded.get("pinned"))
        return decoded

    def get_plugin(self, plugin_id: str) -> dict[str, Any] | None:
        return self._decode(self.get_row(plugin_id))

    def list_plugins(self) -> list[dict[str, Any]]:
        return [row for row in (self._decode(r) for r in self.list_rows()) if row]

    def upsert_plugin(self, payload: dict[str, Any]) -> None:
        data = dict(payload)
        plugin_id = str(data.pop("plugin_id", "") or "").strip()
        if not plugin_id:
            raise ValueError("plugin_id 不能为空")
        config = data.pop("config", None)
        if config is not None:
            data["config_json"] = json.dumps(config, ensure_ascii=False)
        if "enabled" in data:
            data["enabled"] = 1 if data.get("enabled") else 0
        if "pinned" in data:
            data["pinned"] = 1 if data.get("pinned") else 0
        self.upsert(plugin_id, **data)

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        self.upsert(plugin_id, enabled=1 if enabled else 0)

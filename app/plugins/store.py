"""插件配置存储：SQLite 为唯一真相源。"""

from __future__ import annotations

from typing import Any

from app.core.config_secret_crypto import (
    PREFIX as SECRET_PREFIX,
    encrypt as encrypt_secret,
)
from app.plugins.config_schema import PluginConfigSchema, apply_defaults
from app.plugins.models import PluginOrigin, PluginRecord


class PluginConfigStore:
    def __init__(self) -> None:
        self._cache: dict[str, dict[str, Any]] = {}

    @property
    def repo(self):
        from app.core.database import database_manager

        return database_manager.plugins

    def get_record(self, plugin_id: str) -> PluginRecord | None:
        row = self.repo.get_plugin(plugin_id)
        if not row:
            return None
        return PluginRecord(
            plugin_id=row["plugin_id"],
            origin=PluginOrigin(row.get("origin") or "community"),
            enabled=bool(row.get("enabled")),
            version=row.get("version") or "",
            config_version=int(row.get("config_version") or 1),
            config=row.get("config") if isinstance(row.get("config"), dict) else {},
            source_spec=row.get("source_spec") or "",
            installed_ref=row.get("installed_ref") or "",
            installed_commit=row.get("installed_commit") or "",
            update_channel=row.get("update_channel") or "stable",
            pinned=bool(row.get("pinned")),
            error_message=row.get("error_message") or "",
        )

    def save_record(self, record: PluginRecord) -> None:
        payload = record.model_dump()
        payload["config"] = self._encrypt_secrets(payload.get("config") or {})
        self.repo.upsert_plugin(payload)
        self._cache[record.plugin_id] = payload["config"]

    def get_config(
        self, plugin_id: str, schema: PluginConfigSchema | None = None
    ) -> dict[str, Any]:
        if plugin_id in self._cache:
            config = dict(self._cache[plugin_id])
        else:
            record = self.get_record(plugin_id)
            config = dict(record.config) if record else {}
            self._cache[plugin_id] = dict(config)
        if schema is not None:
            return apply_defaults(schema, config)
        return config

    def set_config(
        self,
        plugin_id: str,
        config: dict[str, Any],
        *,
        origin: PluginOrigin = PluginOrigin.community,
        version: str = "",
        config_version: int = 1,
        enabled: bool | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        current = self.get_record(plugin_id)
        merged = dict(current.config) if current else {}
        merged.update(config or {})
        merged = self._merge_secrets(current.config if current else {}, merged)
        record = PluginRecord(
            plugin_id=plugin_id,
            origin=origin if current is None else current.origin,
            enabled=current.enabled if enabled is None and current else bool(enabled),
            version=version or (current.version if current else ""),
            config_version=config_version,
            config=merged,
            source_spec=extra.get(
                "source_spec", current.source_spec if current else ""
            ),
            installed_ref=extra.get(
                "installed_ref", current.installed_ref if current else ""
            ),
            installed_commit=extra.get(
                "installed_commit", current.installed_commit if current else ""
            ),
            update_channel=extra.get(
                "update_channel", current.update_channel if current else "stable"
            ),
            pinned=extra.get("pinned", current.pinned if current else False),
            error_message=extra.get(
                "error_message", current.error_message if current else ""
            ),
        )
        if current is None:
            record.origin = origin
            if enabled is not None:
                record.enabled = bool(enabled)
        elif enabled is not None:
            record.enabled = bool(enabled)
        self.save_record(record)
        return merged

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        self.repo.set_enabled(plugin_id, enabled)

    def list_enabled_ids(self) -> set[str]:
        return {
            row["plugin_id"] for row in self.repo.list_plugins() if row.get("enabled")
        }

    def invalidate(self, plugin_id: str | None = None) -> None:
        if plugin_id:
            self._cache.pop(plugin_id, None)
        else:
            self._cache.clear()

    def kv_get(self, plugin_id: str, key: str, default: Any = None) -> Any:
        import json

        value = self.repo.kv_get(plugin_id, key)
        if value is None:
            return default
        try:
            return json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return value

    def kv_set(self, plugin_id: str, key: str, value: Any) -> None:
        import json

        self.repo.kv_set(plugin_id, key, json.dumps(value, ensure_ascii=False))

    def kv_delete(self, plugin_id: str, key: str) -> None:
        self.repo.kv_delete(plugin_id, key)

    def _merge_secrets(
        self, previous: dict[str, Any], incoming: dict[str, Any]
    ) -> dict[str, Any]:
        result = dict(incoming)
        for key, value in incoming.items():
            if _looks_like_secret(key) and (value is None or str(value).strip() == ""):
                if key in previous:
                    result[key] = previous[key]
        return result

    def _encrypt_secrets(self, config: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in (config or {}).items():
            if _looks_like_secret(key) and isinstance(value, str) and value:
                if value.startswith(SECRET_PREFIX):
                    result[key] = value
                else:
                    result[key] = encrypt_secret(value)
            else:
                result[key] = value
        return result


def _looks_like_secret(key: str) -> bool:
    lowered = (key or "").lower()
    return any(
        token in lowered
        for token in (
            "password",
            "secret",
            "token",
            "api_key",
            "access_token",
            "client_secret",
            "webhook",
        )
    ) or lowered in {"key", "smtp_password"}


plugin_store = PluginConfigStore()

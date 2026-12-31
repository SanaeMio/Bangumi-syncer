"""插件管理器：发现、启停、热重载与资源回收。"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from app.core.logging import logger
from app.plugins.config_schema import PluginConfigSchema, apply_defaults
from app.plugins.health import PluginHealth, plugin_health
from app.plugins.hooks import plugin_hooks
from app.plugins.loader import (
    community_plugins_allowed,
    discover_builtin,
    discover_community,
    instantiate,
    validate_api_version,
)
from app.plugins.models import (
    CATEGORY_LABELS,
    PluginManifest,
    PluginOrigin,
    PluginStatus,
)
from app.plugins.policy import blank_secret_config, resolve_plugin_icon
from app.plugins.router import plugin_router
from app.plugins.sdk import PluginBase, PluginContext, PluginError
from app.plugins.store import plugin_store

_ENABLE_LOCKS: dict[str, asyncio.Lock] = {}
_THREAD_LOCK = threading.Lock()


class PluginRuntime:
    def __init__(
        self,
        manifest: PluginManifest,
        origin: PluginOrigin,
        package_dir: Any,
    ) -> None:
        self.manifest = manifest
        self.origin = origin
        self.package_dir = package_dir
        self.instance: PluginBase | None = None
        self.ctx: PluginContext | None = None
        self.enabled = False
        self.error = ""
        self.loaded = False


class PluginManager:
    def __init__(self) -> None:
        self._runtimes: dict[str, PluginRuntime] = {}
        self._started = False

    def list_manifests(self) -> list[PluginManifest]:
        return [rt.manifest for rt in self._runtimes.values()]

    def get_runtime(self, plugin_id: str) -> PluginRuntime | None:
        return self._runtimes.get(plugin_id)

    def is_enabled(self, plugin_id: str) -> bool:
        rt = self._runtimes.get(plugin_id)
        if rt is not None:
            return bool(rt.enabled)
        record = plugin_store.get_record(plugin_id)
        return bool(record and record.enabled)

    def bootstrap(self) -> None:
        if self._started:
            return
        self.discover()
        try:
            from app.plugins.migration import migrate_ini_plugins_to_db

            migrate_ini_plugins_to_db()
        except Exception as exc:
            logger.error(f"插件 INI 迁移失败: {exc}")
        self._sync_records()
        for plugin_id, rt in list(self._runtimes.items()):
            record = plugin_store.get_record(plugin_id)
            if record and record.enabled:
                try:
                    self.enable(plugin_id, persist=False)
                except Exception as exc:
                    logger.error(f"启用插件失败: {plugin_id} {exc}")
                    rt.error = str(exc)
                    plugin_health.set(
                        PluginHealth(plugin_id=plugin_id, ok=False, message=str(exc))
                    )
        self._started = True

    def _upsert_runtime(
        self, manifest: PluginManifest, origin: PluginOrigin, path: Any
    ) -> None:
        rt = self._runtimes.get(manifest.id)
        if rt is None:
            self._runtimes[manifest.id] = PluginRuntime(manifest, origin, path)
            return
        rt.manifest = manifest
        rt.origin = origin
        rt.package_dir = path

    def discover(self) -> None:
        seen: set[str] = set()
        for manifest, path in discover_builtin():
            seen.add(manifest.id)
            self._upsert_runtime(manifest, PluginOrigin.builtin, path)
        if community_plugins_allowed():
            from app.core.config import config_manager, to_bool

            include_dev = to_bool(
                config_manager.get("plugins", "dev_mode", fallback=False), False
            )
            for manifest, path in discover_community(include_dev=include_dev):
                if manifest.id in seen:
                    logger.error(f"社区插件不得覆盖内置 id: {manifest.id}")
                    continue
                if not validate_api_version(manifest):
                    logger.error(f"社区插件 API 版本不兼容: {manifest.id}")
                    continue
                seen.add(manifest.id)
                self._upsert_runtime(manifest, PluginOrigin.community, path)
        else:
            logger.info("已跳过社区插件（插件系统关闭或安全模式）")
        for plugin_id, rt in list(self._runtimes.items()):
            if plugin_id in seen:
                continue
            if rt.enabled:
                try:
                    self.disable(plugin_id, persist=False)
                except Exception as exc:
                    logger.error(f"回收已消失的插件失败: {plugin_id} {exc}")
            self._runtimes.pop(plugin_id, None)

    def _sync_records(self) -> None:
        for plugin_id, rt in self._runtimes.items():
            record = plugin_store.get_record(plugin_id)
            if record is None:
                plugin_store.set_config(
                    plugin_id,
                    {},
                    origin=rt.origin,
                    version=rt.manifest.version,
                    enabled=rt.manifest.default_enabled
                    if rt.origin == PluginOrigin.builtin
                    else False,
                )

    def _load_instance(self, rt: PluginRuntime) -> PluginBase:
        if rt.instance is not None:
            return rt.instance
        instance = instantiate(rt.manifest, rt.package_dir)
        rt.instance = instance
        record = plugin_store.get_record(rt.manifest.id)
        config = dict(record.config) if record else {}
        if instance.config_schema is not None:
            config = apply_defaults(instance.config_schema, config)
        ctx = PluginContext(
            rt.manifest.id,
            rt.manifest,
            origin=rt.origin,
            config=config,
        )
        rt.ctx = ctx
        instance.on_load(ctx)
        rt.loaded = True
        if rt.origin == PluginOrigin.community:
            logger.warning(
                f"已加载社区插件 {rt.manifest.id}：请只安装信任来源，"
                "同进程插件无法提供沙箱隔离"
            )
        return instance

    def enable(self, plugin_id: str, *, persist: bool = True) -> None:
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            raise PluginError(f"未找到插件 {plugin_id}")
        if rt.enabled:
            return
        missing = self.missing_dependencies(plugin_id)
        if missing:
            raise PluginError("请先启用依赖插件: " + ", ".join(missing))
        instance = None
        ctx = None
        try:
            instance = self._load_instance(rt)
            ctx = rt.ctx
            assert ctx is not None
            instance.on_enable(ctx)
            rt.enabled = True
            rt.error = ""
            if persist:
                plugin_store.set_enabled(plugin_id, True)
            plugin_health.set(PluginHealth(plugin_id=plugin_id, ok=True))
        except Exception:
            self._recycle(plugin_id)
            raise

    def disable(self, plugin_id: str, *, persist: bool = True) -> None:
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            return
        try:
            if rt.instance is not None and rt.ctx is not None:
                rt.instance.on_disable(rt.ctx)
        except Exception as exc:
            logger.error(f"插件停用回调失败: {plugin_id} {exc}")
        finally:
            self._recycle(plugin_id)
            rt.enabled = False
            if persist:
                plugin_store.set_enabled(plugin_id, False)

    def reload(self, plugin_id: str) -> None:
        enabled = self.is_enabled(plugin_id)
        if enabled:
            self.disable(plugin_id, persist=False)
            self.enable(plugin_id, persist=False)

    def reload_all(self) -> None:
        enabled_ids = [pid for pid, rt in self._runtimes.items() if rt.enabled]
        for plugin_id in enabled_ids:
            self.disable(plugin_id, persist=False)
        self._runtimes.clear()
        self._started = False
        self.bootstrap()

    def apply_config(self, plugin_id: str, config: dict[str, Any]) -> dict[str, Any]:
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            raise PluginError(f"未找到插件 {plugin_id}")
        instance = self._load_instance(rt)
        errors = instance.validate_config(config)
        if errors:
            raise PluginError(
                "配置无效: " + "; ".join(f"{k}: {v}" for k, v in errors.items())
            )
        schema = instance.config_schema
        merged = apply_defaults(schema, config) if schema else dict(config)
        plugin_store.set_config(
            plugin_id,
            merged,
            origin=rt.origin,
            version=rt.manifest.version,
            config_version=rt.manifest.config_version,
            enabled=rt.enabled,
        )
        if rt.ctx is not None:
            rt.ctx.config = merged
            instance.on_config_changed(rt.ctx, merged)
        return merged

    def missing_dependencies(self, plugin_id: str) -> list[str]:
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            return []
        missing: list[str] = []
        for dep in rt.manifest.depends_on:
            if not self.is_enabled(dep.plugin_id):
                missing.append(dep.plugin_id)
        return missing

    def dependents(self, plugin_id: str) -> list[str]:
        found: list[str] = []
        for pid, rt in self._runtimes.items():
            if any(dep.plugin_id == plugin_id for dep in rt.manifest.depends_on):
                if rt.enabled:
                    found.append(pid)
        return found

    def enable_with_deps(self, plugin_id: str) -> list[str]:
        enabled: list[str] = []
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            raise PluginError(f"未找到插件 {plugin_id}")
        for dep in rt.manifest.depends_on:
            if not self.is_enabled(dep.plugin_id):
                self.enable(dep.plugin_id)
                enabled.append(dep.plugin_id)
        if not self.is_enabled(plugin_id):
            self.enable(plugin_id)
            enabled.append(plugin_id)
        return enabled

    def snapshot(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for plugin_id, rt in sorted(self._runtimes.items()):
            record = plugin_store.get_record(plugin_id)
            status = PluginStatus.disabled
            if rt.error:
                status = PluginStatus.error
            elif rt.enabled:
                status = PluginStatus.enabled
            elif rt.origin == PluginOrigin.builtin:
                status = PluginStatus.available
            health = plugin_health.get(plugin_id)
            rows.append(
                {
                    "id": plugin_id,
                    "name": rt.manifest.name,
                    "version": rt.manifest.version,
                    "category": rt.manifest.category.value,
                    "description": rt.manifest.description,
                    "origin": rt.origin.value,
                    "enabled": rt.enabled,
                    "status": status.value,
                    "permissions": [p.value for p in rt.manifest.permissions],
                    "depends_on": [d.plugin_id for d in rt.manifest.depends_on],
                    "error": rt.error
                    or (health.message if health and not health.ok else ""),
                    "needs_config": False,
                    "authors": list(rt.manifest.authors),
                    "author_label": rt.manifest.author_label,
                    "homepage": rt.manifest.homepage,
                    "default_enabled": rt.manifest.default_enabled,
                    "icon": rt.manifest.icon,
                    "icon_url": (
                        f"/api/plugins/{plugin_id}/icon"
                        if resolve_plugin_icon(rt.package_dir, rt.manifest)
                        else ""
                    ),
                    "category_label": CATEGORY_LABELS.get(
                        rt.manifest.category, rt.manifest.category.value
                    ),
                    "config": blank_secret_config(record.config if record else {}),
                    "source_spec": record.source_spec if record else "",
                    "pinned": record.pinned if record else False,
                }
            )
        return rows

    def schema_for(self, plugin_id: str) -> PluginConfigSchema | None:
        rt = self._runtimes.get(plugin_id)
        if rt is None:
            return None
        instance = rt.instance
        if instance is None:
            try:
                instance = instantiate(rt.manifest, rt.package_dir)
                rt.instance = instance
            except Exception:
                return None
        return instance.config_schema

    def _recycle(self, plugin_id: str) -> None:
        from app.core.dashboard_registry import unregister_cards_by_plugin
        from app.core.navigation_registry import unregister_nav_by_plugin
        from app.core.notification_registry import unregister_types_by_plugin
        from app.core.scheduler_registry import scheduler_registry
        from app.mcp.plugin_registry import unregister_plugin_tools

        rt = self._runtimes.get(plugin_id)
        try:
            if rt and rt.instance is not None and rt.ctx is not None:
                rt.instance.on_unload(rt.ctx)
        except Exception as exc:
            logger.error(f"插件卸载回调失败: {plugin_id} {exc}")
        if rt and rt.ctx is not None:
            rt.ctx.close()
        unregister_nav_by_plugin(plugin_id)
        unregister_cards_by_plugin(plugin_id)
        unregister_types_by_plugin(plugin_id)
        plugin_hooks.unregister_plugin(plugin_id)
        plugin_router.unregister(plugin_id)
        unregister_plugin_tools(plugin_id)
        prefix = f"plugin:{plugin_id}:"
        legacy = {
            "builtin-feiniu": "feiniu",
            "builtin-fongmi": "fongmi",
            "builtin-trakt": "trakt",
            "builtin-bangumi-archive": "bangumi_archive",
            "builtin-bangumi-replay": "bangumi_replay",
            "builtin-llm-match": "llm_match",
            "builtin-airing-today": "airing_today",
            "builtin-summary": "summary",
        }
        alias = legacy.get(plugin_id)
        for sid in list(scheduler_registry.all_scheduler_ids()):
            if sid.startswith(prefix) or sid == plugin_id or sid == alias:
                try:
                    runner = scheduler_registry.get(sid)
                    stop = getattr(runner, "stop", None)
                    if callable(stop):
                        result = stop()
                        if hasattr(result, "__await__"):
                            pass
                except Exception:
                    pass
                scheduler_registry.unregister(sid)
        if rt:
            rt.instance = None
            rt.ctx = None
            rt.loaded = False
        plugin_store.invalidate(plugin_id)

    def run_job_now(self, plugin_id: str, job: str | None = None) -> Any:
        from app.core.scheduler_registry import scheduler_registry

        sid = f"plugin:{plugin_id}:{job or 'main'}"
        if scheduler_registry.get(sid) is None:
            sid = f"plugin:{plugin_id}:main"
        return scheduler_registry.run_job_now(sid)


plugin_manager = PluginManager()

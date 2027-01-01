"""插件 SDK：社区插件唯一稳定公开面。"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from app.core.logging import logger
from app.plugins.config_schema import PluginConfigSchema, PluginField
from app.plugins.models import (
    CATEGORY_ICONS,
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    HIGH_RISK_PERMISSIONS,
    PERMISSION_LABELS,
    PluginCategory,
    PluginDependency,
    PluginManifest,
    PluginOrigin,
    PluginPermission,
    PluginRecord,
    PluginStatus,
    format_author_label,
)

PLUGIN_API_VERSION = "1.0"

__all__ = [
    "CATEGORY_ICONS",
    "CATEGORY_LABELS",
    "CATEGORY_ORDER",
    "HIGH_RISK_PERMISSIONS",
    "PERMISSION_LABELS",
    "PLUGIN_API_VERSION",
    "format_author_label",
    "PluginBase",
    "PluginCategory",
    "PluginConfigSchema",
    "PluginContext",
    "PluginDependency",
    "PluginField",
    "PluginManifest",
    "PluginOrigin",
    "PluginPermission",
    "PluginRecord",
    "PluginStatus",
]


class PluginError(Exception):
    """插件运行期错误。"""


class PermissionDenied(PluginError):
    def __init__(self, plugin_id: str, permission: str):
        super().__init__(f"插件 {plugin_id} 缺少权限 {permission}")
        self.plugin_id = plugin_id
        self.permission = permission


class PluginContext:
    """插件运行时门面：ui / routes / scheduler / notify / hooks / mcp / storage / http / sync。"""

    def __init__(
        self,
        plugin_id: str,
        manifest: PluginManifest,
        *,
        origin: PluginOrigin,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.plugin_id = plugin_id
        self.manifest = manifest
        self.origin = origin
        self.config = dict(config or {})
        self.ui = _UIFacade(self)
        self.routes = _RoutesFacade(self)
        self.scheduler = _SchedulerFacade(self)
        self.notify = _NotifyFacade(self)
        self.hooks = _HooksFacade(self)
        self.mcp = _McpFacade(self)
        self.storage = _StorageFacade(self)
        self.http = _HttpFacade(self)
        self.sync = _SyncFacade(self)
        self._closed = False

    def require(self, permission: PluginPermission) -> None:
        if self._closed:
            raise PluginError(f"插件 {self.plugin_id} 已停用")
        if permission not in self.manifest.permissions:
            raise PermissionDenied(self.plugin_id, permission.value)

    def close(self) -> None:
        self._closed = True


class PluginBase:
    """插件生命周期：on_load → on_enable → on_config_changed → on_disable → on_unload。"""

    manifest: PluginManifest | None = None
    config_schema: PluginConfigSchema | None = None

    def on_load(self, ctx: PluginContext) -> None:
        return None

    def on_enable(self, ctx: PluginContext) -> None:
        return None

    def on_disable(self, ctx: PluginContext) -> None:
        return None

    def on_unload(self, ctx: PluginContext) -> None:
        return None

    def on_config_changed(self, ctx: PluginContext, config: dict[str, Any]) -> None:
        return None

    def migrate_config(
        self, old_version: int, old_config: dict[str, Any]
    ) -> dict[str, Any]:
        return dict(old_config or {})

    def validate_config(self, config: dict[str, Any]) -> dict[str, str]:
        return {}

    def health(self, ctx: PluginContext) -> dict[str, Any]:
        return {"ok": True}


class _Facade:
    def __init__(self, ctx: PluginContext) -> None:
        self._ctx = ctx

    def _need(self, permission: PluginPermission) -> None:
        self._ctx.require(permission)


class _UIFacade(_Facade):
    def add_nav(self, **kwargs: Any) -> None:
        self._need(PluginPermission.ui_nav)
        from app.core.navigation_registry import NavItem, register_nav

        href = kwargs.get("href")
        if href is not None:
            from app.plugins.policy import sanitize_nav_href

            kwargs["href"] = sanitize_nav_href(str(href))
        register_nav(NavItem(plugin_id=self._ctx.plugin_id, **kwargs))

    def add_card(self, **kwargs: Any) -> None:
        self._need(PluginPermission.ui_card)
        from app.core.dashboard_registry import DashboardCard, register_card

        register_card(DashboardCard(plugin_id=self._ctx.plugin_id, **kwargs))


class _RoutesFacade(_Facade):
    def include(self, router: Any, *, prefix: str = "", webhook: bool = False) -> None:
        permission = (
            PluginPermission.webhook_register
            if webhook
            else PluginPermission.routes_register
        )
        self._need(permission)
        from app.plugins.policy import community_route_prefix
        from app.plugins.router import plugin_router

        # 忽略调用方 prefix，强制挂到 /plugin-runtime/<id> 或 /Webhook/<id>
        del prefix
        mount_prefix = community_route_prefix(self._ctx.plugin_id, webhook=webhook)
        plugin_router.include(
            self._ctx.plugin_id,
            router,
            prefix=mount_prefix,
            webhook=webhook,
        )


class _SchedulerFacade(_Facade):
    def register(
        self,
        scheduler_id: str,
        runner: Any,
        *,
        display_name: str = "",
        instance: bool = False,
        pre_reload_hook: Callable[[], None] | None = None,
    ) -> None:
        self._need(PluginPermission.scheduler_register)
        from app.core.scheduler_registry import JobSpec, scheduler_registry

        raw = scheduler_id or "main"
        if raw.startswith("plugin:"):
            raw = raw.rsplit(":", 1)[-1] or "main"
        job_id = f"plugin:{self._ctx.plugin_id}:{raw}"
        if instance:
            scheduler_registry.register_instance(job_id, runner)
        else:
            scheduler_registry.register_spec(
                JobSpec(
                    scheduler_id=job_id, runner=runner, pre_reload_hook=pre_reload_hook
                )
            )
        if display_name:
            scheduler_registry.set_display_name(job_id, display_name)
        self._job_id = job_id

    def reschedule(self, scheduler_id: str | None = None) -> None:
        self._need(PluginPermission.scheduler_register)
        from app.core.scheduler_registry import scheduler_registry

        raw = scheduler_id or getattr(self, "_job_id", "") or "main"
        if raw.startswith(f"plugin:{self._ctx.plugin_id}:"):
            job_id = raw
        else:
            if raw.startswith("plugin:"):
                raw = raw.rsplit(":", 1)[-1] or "main"
            job_id = f"plugin:{self._ctx.plugin_id}:{raw}"
        runner = scheduler_registry.get(job_id)
        hook = getattr(runner, "apply_config_after_save", None)
        if callable(hook):
            result = hook()
            if inspect.isawaitable(result):
                from app.core.background_tasks import register_background_task

                register_background_task(result)


class _NotifyFacade(_Facade):
    def register_type(self, **kwargs: Any) -> None:
        self._need(PluginPermission.notify_type)
        from app.core.notification_registry import NotificationTypeMeta, register_type

        register_type(NotificationTypeMeta(**kwargs), plugin_id=self._ctx.plugin_id)

    def register_channel(self, channel: Any) -> None:
        self._need(PluginPermission.notify_channel)
        from app.services.notification_service import notification_service

        notification_service.channel_registry.register(channel)


class _HooksFacade(_Facade):
    def on(self, event: str, fn: Callable[..., Any]) -> None:
        permission = (
            PluginPermission.hook_match
            if event.startswith("match")
            else PluginPermission.hook_sync
        )
        self._need(permission)
        from app.plugins.hooks import plugin_hooks

        plugin_hooks.register(event, self._ctx.plugin_id, fn)

    def register_match_step(self, step: Any, *, priority: int = 150) -> None:
        self._need(PluginPermission.hook_match)
        from app.plugins.hooks import plugin_hooks

        plugin_hooks.register_match_step(self._ctx.plugin_id, step, priority=priority)


class _McpFacade(_Facade):
    def add_tool(
        self, name: str, fn: Callable[..., Any], description: str = ""
    ) -> None:
        self._need(PluginPermission.mcp_tool)
        from app.mcp.plugin_registry import register_plugin_tool

        full_name = name
        prefix = f"plugin_{self._ctx.plugin_id.replace('-', '_')}_"
        if not full_name.startswith(prefix):
            full_name = prefix + name
        register_plugin_tool(self._ctx.plugin_id, full_name, fn, description)


class _StorageFacade(_Facade):
    def get(self, key: str, default: Any = None) -> Any:
        self._need(PluginPermission.storage_kv)
        from app.plugins.store import plugin_store

        return plugin_store.kv_get(self._ctx.plugin_id, key, default)

    def set(self, key: str, value: Any) -> None:
        self._need(PluginPermission.storage_kv)
        from app.plugins.store import plugin_store

        plugin_store.kv_set(self._ctx.plugin_id, key, value)

    def delete(self, key: str) -> None:
        self._need(PluginPermission.storage_kv)
        from app.plugins.store import plugin_store

        plugin_store.kv_delete(self._ctx.plugin_id, key)


class _HttpFacade(_Facade):
    def get(self, url: str, **kwargs: Any) -> Any:
        self._need(PluginPermission.network_http)
        from app.plugins.policy import assert_public_http_url

        try:
            assert_public_http_url(url)
        except ValueError as exc:
            raise PluginError(str(exc)) from exc
        import httpx

        return httpx.get(url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        self._need(PluginPermission.network_http)
        from app.plugins.policy import assert_public_http_url

        try:
            assert_public_http_url(url)
        except ValueError as exc:
            raise PluginError(str(exc)) from exc
        import httpx

        return httpx.post(url, **kwargs)


class _SyncFacade(_Facade):
    def submit_item(self, item: Any, source: str | None = None) -> Any:
        self._need(PluginPermission.sync_submit)
        from app.services.sync_service import sync_service

        logger.info(f"插件提交同步: {self._ctx.plugin_id}")
        return sync_service.sync_custom_item(item, source=source or "custom")

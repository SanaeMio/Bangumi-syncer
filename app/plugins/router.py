"""插件动态路由与 Webhook 分发。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.logging import logger
from app.plugins.policy import PLUGIN_PAGE_PREFIX, PLUGIN_WEBHOOK_PREFIX

_WEBHOOK_DISABLED = {
    "status": "error",
    "message": "该数据源插件未启用",
}


def _plugin_enabled_dep(plugin_id: str):
    def _check() -> None:
        from app.plugins.manager import plugin_manager

        if not plugin_manager.is_enabled(plugin_id):
            raise HTTPException(status_code=403, detail="该插件未启用")

    return _check


class PluginRouter:
    def __init__(self) -> None:
        self._app: FastAPI | None = None
        self._routers: dict[str, list[tuple[APIRouter, str, bool]]] = {}
        self._static_roots: dict[str, Any] = {}
        self._webhook_ids: set[str] = set()

    def attach(self, app: FastAPI) -> None:
        if self._app is app:
            return
        self._app = app
        app.include_router(self._dispatcher())

    def include(
        self,
        plugin_id: str,
        router: APIRouter,
        *,
        prefix: str = "",
        webhook: bool = False,
    ) -> None:
        from app.plugins.policy import community_route_prefix

        mount_prefix = prefix or community_route_prefix(plugin_id, webhook=webhook)
        allowed = community_route_prefix(plugin_id, webhook=webhook)
        if mount_prefix != allowed:
            mount_prefix = allowed
        self._routers.setdefault(plugin_id, []).append((router, mount_prefix, webhook))
        if webhook:
            self._webhook_ids.add(plugin_id)
        if self._app is None:
            return
        deps = [Depends(_plugin_enabled_dep(plugin_id))]
        if not webhook:
            from app.api.deps import get_current_user_flexible

            deps.append(Depends(get_current_user_flexible))
        self._app.include_router(router, prefix=mount_prefix, dependencies=deps)

    def mount_static(self, plugin_id: str, directory: str) -> None:
        self._static_roots[plugin_id] = directory
        if self._app is None:
            return
        try:
            self._app.mount(
                f"{PLUGIN_PAGE_PREFIX}/{plugin_id}/static",
                StaticFiles(directory=directory),
                name=f"plugin-static-{plugin_id}",
            )
        except Exception as exc:
            logger.warning(f"挂载插件静态资源失败: {plugin_id} {exc}")

    def unregister(self, plugin_id: str) -> None:
        self._routers.pop(plugin_id, None)
        self._webhook_ids.discard(plugin_id)
        self._static_roots.pop(plugin_id, None)
        if self._app is None:
            return
        prefixes = (
            f"{PLUGIN_PAGE_PREFIX}/{plugin_id}",
            f"{PLUGIN_WEBHOOK_PREFIX}/{plugin_id}",
        )
        kept = []
        for route in self._app.router.routes:
            path = getattr(route, "path", "") or ""
            name = str(getattr(route, "name", "") or "")
            if name == f"plugin-static-{plugin_id}":
                continue
            if any(
                path == prefix or path.startswith(prefix + "/") for prefix in prefixes
            ):
                continue
            kept.append(route)
        self._app.router.routes[:] = kept

    def webhook_enabled(self, plugin_id: str) -> bool:
        from app.plugins.manager import plugin_manager

        return plugin_manager.is_enabled(plugin_id)

    def _dispatcher(self) -> APIRouter:
        router = APIRouter(tags=["plugins"])

        async def webhook_alias(plugin_id: str, request: Request, path: str = ""):
            if not self.webhook_enabled(plugin_id):
                return JSONResponse(_WEBHOOK_DISABLED, status_code=403)
            raise HTTPException(status_code=404, detail="未找到插件 Webhook")

        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            lower = method.lower()
            router.add_api_route(
                "/Webhook/{plugin_id}",
                webhook_alias,
                methods=[method],
                name=f"plugin_webhook_root_{lower}",
                operation_id=f"plugin_webhook_root_{lower}",
            )
            router.add_api_route(
                "/Webhook/{plugin_id}/{path:path}",
                webhook_alias,
                methods=[method],
                name=f"plugin_webhook_path_{lower}",
                operation_id=f"plugin_webhook_path_{lower}",
            )

        return router


plugin_router = PluginRouter()


def webhook_disabled_response() -> JSONResponse:
    return JSONResponse(_WEBHOOK_DISABLED, status_code=403)

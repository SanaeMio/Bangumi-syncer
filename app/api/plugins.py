"""插件中心 REST API。"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from ..core.navigation_registry import nav_summary
from ..plugins.installer import (
    PluginInstallError,
    install_from_zip,
    rollback,
    uninstall,
)
from ..plugins.manager import plugin_manager
from ..plugins.marketplace import (
    download_github_zip,
    list_marketplace,
    parse_source_spec,
)
from ..plugins.models import CATEGORY_LABELS, PERMISSION_LABELS, PluginOrigin
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


class EnableBody(BaseModel):
    enabled: bool
    with_deps: bool = False


class ConfigBody(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)


class InstallBody(BaseModel):
    source: str = ""
    confirm_permissions: bool = False


class HostSettingsBody(BaseModel):
    enabled: bool | None = None
    github_topic: str | None = None
    registry_urls: str | None = None
    github_token: str | None = None
    marketplace_cache_ttl: int | None = None
    allow_pip_install: bool | None = None
    dev_mode: bool | None = None


def _nav() -> list[dict[str, object]]:
    return nav_summary()


@router.get("")
async def list_plugins(_user=Depends(get_current_user_flexible)) -> dict[str, Any]:
    plugin_manager.discover()
    return {
        "items": plugin_manager.snapshot(),
        "categories": {k.value: v for k, v in CATEGORY_LABELS.items()},
        "permission_labels": {k.value: v for k, v in PERMISSION_LABELS.items()},
        "nav": _nav(),
    }


@router.get("/marketplace")
async def marketplace(
    _user=Depends(get_current_user_flexible), force: bool = False
) -> dict[str, Any]:
    return list_marketplace(force=force)


@router.get("/settings")
async def host_settings(_user=Depends(get_current_user_flexible)) -> dict[str, Any]:
    from ..core.config import config_manager

    return {
        "enabled": config_manager.get("plugins", "enabled", fallback=True),
        "github_topic": config_manager.get(
            "plugins", "github_topic", fallback="bangumi-syncer-plugin"
        ),
        "registry_urls": config_manager.get("plugins", "registry_urls", fallback=""),
        "github_token": "***"
        if config_manager.get("plugins", "github_token", fallback="")
        else "",
        "marketplace_cache_ttl": config_manager.get(
            "plugins", "marketplace_cache_ttl", fallback=3600
        ),
        "allow_pip_install": config_manager.get(
            "plugins", "allow_pip_install", fallback=False
        ),
        "dev_mode": config_manager.get("plugins", "dev_mode", fallback=False),
    }


@router.put("/settings")
async def update_host_settings(
    body: HostSettingsBody, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    from ..core.config import config_manager

    mapping = body.model_dump(exclude_none=True)
    for key, value in mapping.items():
        config_manager.set("plugins", key, value)
    return await host_settings(_user)


@router.get("/{plugin_id}")
async def get_plugin(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None:
        raise HTTPException(404, "未找到插件")
    schema = plugin_manager.schema_for(plugin_id)
    row = next(
        (item for item in plugin_manager.snapshot() if item["id"] == plugin_id), None
    )
    return {
        "plugin": row,
        "schema": schema.model_dump() if schema else {"version": 1, "fields": []},
        "missing_dependencies": plugin_manager.missing_dependencies(plugin_id),
        "dependents": plugin_manager.dependents(plugin_id),
        "nav": _nav(),
    }


@router.post("/{plugin_id}/enable")
async def set_enabled(
    plugin_id: str, body: EnableBody, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    try:
        enabled: list[str] = []
        if body.enabled:
            if body.with_deps:
                enabled = plugin_manager.enable_with_deps(plugin_id)
            elif not plugin_manager.is_enabled(plugin_id):
                plugin_manager.enable(plugin_id)
                enabled = [plugin_id]
        else:
            for dep in plugin_manager.dependents(plugin_id):
                plugin_manager.disable(dep)
            plugin_manager.disable(plugin_id)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "ok": True,
        "enabled": plugin_manager.is_enabled(plugin_id),
        "changed": enabled,
        "nav": _nav(),
    }


@router.put("/{plugin_id}/config")
async def update_plugin_config(
    plugin_id: str, body: ConfigBody, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    try:
        config = plugin_manager.apply_config(plugin_id, body.config)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "config": config}


@router.post("/{plugin_id}/run")
async def run_now(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    import asyncio

    from ..core.scheduler_registry import scheduler_registry

    ok = await scheduler_registry.run_job_now(
        {
            "builtin-feiniu": "feiniu",
            "builtin-fongmi": "fongmi",
            "builtin-trakt": "trakt",
            "builtin-bangumi-archive": "bangumi_archive",
            "builtin-bangumi-replay": "bangumi_replay",
            "builtin-llm-match": "llm_match",
            "builtin-airing-today": "airing_today",
            "builtin-summary": "summary",
        }.get(plugin_id, f"plugin:{plugin_id}:main")
    )
    if not ok:
        result = plugin_manager.run_job_now(plugin_id)
        if asyncio.iscoroutine(result):
            ok = bool(await result)
        else:
            ok = bool(result)
    return {"ok": bool(ok)}


@router.post("/install")
async def install_plugin(
    body: InstallBody, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    spec = parse_source_spec(body.source)
    if spec.get("kind") != "github":
        raise HTTPException(400, "目前支持 github:所有者/仓库#版本")
    try:
        blob = download_github_zip(
            spec["owner"], spec["repo"], spec.get("ref") or "HEAD"
        )
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(blob)
            tmp_path = Path(tmp.name)
        manifest = install_from_zip(tmp_path, replace=False)
        tmp_path.unlink(missing_ok=True)
        plugin_manager.discover()
        return {"ok": True, "id": manifest.id, "name": manifest.name, "nav": _nav()}
    except PluginInstallError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/install-zip")
async def install_zip(
    file: UploadFile = File(...), _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    try:
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(await file.read())
            tmp_path = Path(tmp.name)
        manifest = install_from_zip(Path(tmp_path), replace=False)
        tmp_path.unlink(missing_ok=True)
        plugin_manager.discover()
        return {"ok": True, "id": manifest.id, "name": manifest.name, "nav": _nav()}
    except PluginInstallError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/{plugin_id}/rollback")
async def rollback_plugin(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None or rt.origin != PluginOrigin.community:
        raise HTTPException(400, "内置插件不能回滚")
    try:
        rollback(plugin_id)
        plugin_manager.reload(plugin_id)
    except PluginInstallError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "nav": _nav()}


@router.delete("/{plugin_id}")
async def uninstall_plugin(
    plugin_id: str, keep_data: bool = True, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None:
        raise HTTPException(404, "未找到插件")
    if rt.origin != PluginOrigin.community:
        raise HTTPException(400, "内置插件只能停用，不能卸载")
    if rt.enabled:
        plugin_manager.disable(plugin_id)
    uninstall(plugin_id, keep_data=keep_data)
    plugin_manager.discover()
    return {"ok": True, "nav": _nav()}

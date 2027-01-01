"""插件中心 REST API。"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..core.navigation_registry import nav_summary
from ..plugins.docs import docs_from_package, docs_from_source_spec
from ..plugins.installer import (
    PluginInstallError,
    extra_high_risk,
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
from ..plugins.models import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    PERMISSION_LABELS,
    PluginOrigin,
)
from ..plugins.policy import resolve_plugin_icon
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
    accepted_permissions: list[str] = Field(default_factory=list)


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


def _permission_challenge(manifest) -> dict[str, Any]:
    return {
        "need_confirm": True,
        "id": manifest.id,
        "name": manifest.name,
        "permissions": [item.value for item in manifest.permissions],
        "high_risk": [item.value for item in extra_high_risk([], manifest.permissions)],
        "permission_labels": {k.value: v for k, v in PERMISSION_LABELS.items()},
        "message": "安装前请确认该插件申请的权限",
    }


def _permissions_acked(manifest, confirmed: bool, accepted: list[str]) -> bool:
    expected = {item.value for item in manifest.permissions}
    if not confirmed:
        return False
    if set(accepted or []) != expected:
        raise HTTPException(400, "权限确认与清单不一致")
    return True


def _preview_zip_manifest(zip_path: Path):
    import tempfile as _tf

    from ..plugins.installer import extract_zip

    with _tf.TemporaryDirectory(prefix="bgs-plugin-preview-") as tmp:
        return extract_zip(zip_path, Path(tmp) / "pkg")


def _feature_pages() -> dict[str, dict[str, str]]:
    from ..core.navigation_registry import registered_nav_items

    pages: dict[str, dict[str, str]] = {}
    for item in registered_nav_items():
        if item.plugin_id:
            pages[item.plugin_id] = {"url": item.href, "title": item.title}
    return pages


def _config_url_for(plugin_id: str, page_url: str) -> str:
    """独立工作台优先；否则有可编辑/只读配置项时走通用配置页。"""
    page_url = (page_url or "").strip()
    if page_url:
        return page_url
    schema = plugin_manager.schema_for(plugin_id)
    if schema is None:
        return ""
    for field in schema.fields:
        if field.type not in {"divider", "callout"}:
            return f"/plugins/{plugin_id}/config"
    return ""


def _decorate_item(
    item: dict[str, Any], pages: dict[str, dict[str, str]] | None = None
) -> dict[str, Any]:
    pages = pages if pages is not None else _feature_pages()
    page = pages.get(str(item.get("id") or ""), {})
    item["page_url"] = page.get("url", "")
    item["page_title"] = page.get("title", "")
    item["origin_label"] = "内置" if item.get("origin") == "builtin" else "社区"
    item["config_url"] = _config_url_for(str(item.get("id") or ""), item["page_url"])
    item["has_config"] = bool(item["config_url"])
    return item


@router.get("")
async def list_plugins(_user=Depends(get_current_user_flexible)) -> dict[str, Any]:
    await plugin_manager.discover()
    pages = _feature_pages()
    items = [_decorate_item(item, pages) for item in plugin_manager.snapshot()]
    return {
        "items": items,
        "categories": {k.value: v for k, v in CATEGORY_LABELS.items()},
        "category_order": [item.value for item in CATEGORY_ORDER],
        "permission_labels": {k.value: v for k, v in PERMISSION_LABELS.items()},
        "nav": _nav(),
    }


@router.get("/marketplace")
async def marketplace(
    _user=Depends(get_current_user_flexible), force: bool = False
) -> dict[str, Any]:
    return list_marketplace(force=force)


@router.get("/marketplace/docs")
async def marketplace_docs(
    source: str = "", _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    try:
        return docs_from_source_spec(source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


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
    from ..core.config_secret_crypto import is_sensitive_ini_field

    mapping = body.model_dump(exclude_none=True)
    for key, value in mapping.items():
        if is_sensitive_ini_field("plugins", key) and (
            value is None or str(value).strip() == "" or str(value).startswith("***")
        ):
            continue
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
    if row:
        _decorate_item(row)
    return {
        "plugin": row,
        "schema": schema.model_dump() if schema else {"version": 1, "fields": []},
        "missing_dependencies": plugin_manager.missing_dependencies(plugin_id),
        "dependents": plugin_manager.dependents(plugin_id),
        "nav": _nav(),
    }


@router.get("/{plugin_id}/docs")
async def plugin_docs(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None:
        raise HTTPException(404, "未找到插件")
    return docs_from_package(Path(rt.package_dir), origin=rt.origin)


@router.get("/{plugin_id}/icon")
async def plugin_icon(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> FileResponse:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None:
        raise HTTPException(404, "未找到插件")
    path = resolve_plugin_icon(rt.package_dir, rt.manifest)
    if path is None:
        raise HTTPException(404, "未找到插件图标")
    media = {
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        path,
        media_type=media,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.post("/{plugin_id}/enable")
async def set_enabled(
    plugin_id: str, body: EnableBody, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    try:
        enabled: list[str] = []
        if body.enabled:
            if body.with_deps:
                enabled = await plugin_manager.enable_with_deps(plugin_id)
            elif not plugin_manager.is_enabled(plugin_id):
                await plugin_manager.enable(plugin_id)
                enabled = [plugin_id]
        else:
            for dep in plugin_manager.dependents(plugin_id):
                await plugin_manager.disable(dep)
            await plugin_manager.disable(plugin_id)
    except Exception as exc:
        raise HTTPException(400, str(exc) or type(exc).__name__) from exc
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
        raise HTTPException(
            400, "请填写 GitHub 仓库地址，例如 https://github.com/所有者/仓库"
        )
    tmp_path: Path | None = None
    try:
        blob = download_github_zip(
            spec["owner"], spec["repo"], spec.get("ref") or "HEAD"
        )
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(blob)
            tmp_path = Path(tmp.name)
        manifest = _preview_zip_manifest(tmp_path)
        if not _permissions_acked(
            manifest, body.confirm_permissions, body.accepted_permissions
        ):
            return JSONResponse(_permission_challenge(manifest), status_code=409)
        manifest = install_from_zip(tmp_path, replace=False)
        await plugin_manager.discover()
        return {"ok": True, "id": manifest.id, "name": manifest.name, "nav": _nav()}
    except PluginInstallError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@router.post("/install-zip")
async def install_zip(
    file: UploadFile = File(...),
    confirm_permissions: bool = Form(False),
    accepted_permissions: str = Form(""),
    _user=Depends(get_current_user_flexible),
) -> dict[str, Any]:
    accepted = [
        item.strip() for item in accepted_permissions.split(",") if item.strip()
    ]
    tmp_path: Path | None = None
    try:
        from ..plugins.installer import MAX_ZIP_COMPRESSED, read_bounded_upload

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(await read_bounded_upload(file, MAX_ZIP_COMPRESSED))
            tmp_path = Path(tmp.name)
        manifest = _preview_zip_manifest(tmp_path)
        if not _permissions_acked(manifest, confirm_permissions, accepted):
            return JSONResponse(_permission_challenge(manifest), status_code=409)
        manifest = install_from_zip(Path(tmp_path), replace=False)
        await plugin_manager.discover()
        return {"ok": True, "id": manifest.id, "name": manifest.name, "nav": _nav()}
    except PluginInstallError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@router.post("/{plugin_id}/rollback")
async def rollback_plugin(
    plugin_id: str, _user=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    rt = plugin_manager.get_runtime(plugin_id)
    if rt is None or rt.origin != PluginOrigin.community:
        raise HTTPException(400, "内置插件不能回滚")
    try:
        rollback(plugin_id)
        await plugin_manager.reload(plugin_id)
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
        await plugin_manager.disable(plugin_id)
    uninstall(plugin_id, keep_data=keep_data)
    await plugin_manager.discover()
    return {"ok": True, "nav": _nav()}

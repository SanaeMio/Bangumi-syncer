"""社区插件安装、升级、回滚与卸载。"""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from app.core.logging import logger
from app.plugins.loader import COMMUNITY_ROOT, parse_manifest
from app.plugins.models import HIGH_RISK_PERMISSIONS, PluginManifest, PluginPermission
from app.plugins.sdk import PLUGIN_API_VERSION
from app.plugins.versioning import satisfies_range

MAX_ZIP_COMPRESSED = 20 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED = 60 * 1024 * 1024
MAX_ZIP_FILES = 1000
BACKUP_KEEP = 2
_READ_CHUNK = 1024 * 1024


class PluginInstallError(ValueError):
    pass


async def read_bounded_upload(upload, max_bytes: int = MAX_ZIP_COMPRESSED) -> bytes:
    """分块读取上传体，超过上限即中断，避免先读入超大文件。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise PluginInstallError("压缩包超过 20MiB 上限")
        chunks.append(chunk)
    return b"".join(chunks)


def backup_dir(plugin_id: str) -> Path:
    return Path("data/plugins/.backups") / plugin_id


def installed_dir(plugin_id: str) -> Path:
    return COMMUNITY_ROOT / plugin_id


def extra_high_risk(
    old: list[PluginPermission], new: list[PluginPermission]
) -> list[PluginPermission]:
    added = set(new) - set(old)
    return sorted(
        (p for p in added if p in HIGH_RISK_PERMISSIONS),
        key=lambda item: item.value,
    )


def extract_zip(zip_path: Path, dest: Path) -> PluginManifest:
    _validate_zip(zip_path)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        _safe_extract(zf, dest)
    manifest_path = dest / "plugin.json"
    if not manifest_path.is_file():
        nested = list(dest.glob("*/plugin.json"))
        if len(nested) == 1:
            nested_root = nested[0].parent
            for child in nested_root.iterdir():
                shutil.move(str(child), dest / child.name)
            shutil.rmtree(nested_root, ignore_errors=True)
            manifest_path = dest / "plugin.json"
    if not manifest_path.is_file():
        raise PluginInstallError("压缩包缺少 plugin.json")
    manifest = parse_manifest(manifest_path)
    if not satisfies_range(PLUGIN_API_VERSION, manifest.api_version):
        raise PluginInstallError(
            f"插件 API 版本不兼容：需要 {manifest.api_version}，当前 {PLUGIN_API_VERSION}"
        )
    if manifest.id.startswith("builtin-"):
        raise PluginInstallError("社区插件不得占用内置 id")
    return manifest


def install_from_zip(zip_path: Path, *, replace: bool = False) -> PluginManifest:
    COMMUNITY_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bgs-plugin-") as tmp:
        tmp_dir = Path(tmp) / "pkg"
        manifest = extract_zip(zip_path, tmp_dir)
        target = installed_dir(manifest.id)
        if target.exists() and not replace:
            raise PluginInstallError(f"插件已安装: {manifest.id}")
        if target.exists():
            _backup_current(manifest.id)
            shutil.rmtree(target)
        shutil.copytree(tmp_dir, target)
        return manifest


def rollback(plugin_id: str) -> Path:
    backups = sorted(
        backup_dir(plugin_id).glob("*.zip"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not backups:
        raise PluginInstallError("没有可回滚的备份")
    latest = backups[0]
    target = installed_dir(plugin_id)
    if target.exists():
        shutil.rmtree(target)
    extract_zip(latest, target)
    logger.info(f"已回滚社区插件: {plugin_id} ← {latest.name}")
    return latest


def uninstall(plugin_id: str, *, keep_data: bool = True) -> None:
    target = installed_dir(plugin_id)
    if target.exists():
        shutil.rmtree(target)
    if not keep_data:
        from app.core.database import database_manager

        database_manager.plugins.delete_row(plugin_id)
        database_manager.plugins.kv_delete(plugin_id)


def _backup_current(plugin_id: str) -> None:
    src = installed_dir(plugin_id)
    if not src.exists():
        return
    dest_root = backup_dir(plugin_id)
    dest_root.mkdir(parents=True, exist_ok=True)
    zip_path = dest_root / f"{plugin_id}-{_now_stamp()}.zip"
    _zip_dir(src, zip_path)
    backups = sorted(
        dest_root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    for stale in backups[BACKUP_KEEP:]:
        stale.unlink(missing_ok=True)


def _now_stamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _zip_dir(src: Path, dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in src.rglob("*"):
            if path.is_dir():
                continue
            rel = path.relative_to(src).as_posix()
            if rel.startswith(".deps/") or "__pycache__" in rel.split("/"):
                continue
            zf.write(path, rel)


def _validate_zip(zip_path: Path) -> None:
    size = zip_path.stat().st_size
    if size > MAX_ZIP_COMPRESSED:
        raise PluginInstallError("压缩包超过 20MiB 上限")
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise PluginInstallError("压缩包文件数超过上限")
        total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts:
                raise PluginInstallError("压缩包路径不合法")
            if info.external_attr >> 16 & 0o170000 == 0o120000:
                raise PluginInstallError("压缩包含有符号链接")
            total += max(info.file_size, 0)
            if total > MAX_ZIP_UNCOMPRESSED:
                raise PluginInstallError("解压后体积超过 60MiB 上限")


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    dest = dest.resolve()
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        target = (dest / name).resolve()
        if not target.is_relative_to(dest):
            raise PluginInstallError("压缩包路径不合法")
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)


def package_community_zip(plugin_id: str, dest: Path) -> Path | None:
    src = installed_dir(plugin_id)
    if not src.is_dir():
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    _zip_dir(src, dest)
    return dest


def write_packages_manifest(items: list[dict[str, Any]], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

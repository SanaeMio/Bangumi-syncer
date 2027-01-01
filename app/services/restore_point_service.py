"""还原点导出、校验、导入与回滚服务。

还原点是一个完整整包（zip），包含：
- ``config/config.ini``（含敏感字段密文与 secret_key）
- ``config/bangumi_mapping.json``
- ``data/sync_records.db``（SQLite 在线一致性快照，包含全部业务数据）
- MCP RSA 密钥（存在时）
- ``browser/preferences.json``（白名单 localStorage 偏好）

导入前会校验包结构、checksum、INI 可解析与 SQLite 完整性，并在失败时
自动回滚到导入前的当前状态。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import zipfile
from configparser import ConfigParser
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..core.app_version import get_version
from ..core.config import config_manager
from ..core.config_schema import all_env_overrides, restart_required_fields
from ..core.database import database_manager
from ..core.logging import logger

PRODUCT = "bangumi-syncer"
PACKAGE_TYPE = f"{PRODUCT}-restore-point"
RESTORE_POINT_FORMAT_VERSION = 2

MANIFEST_NAME = "manifest.json"
CONFIG_MEMBER = "config/config.ini"
MAPPING_MEMBER = "config/bangumi_mapping.json"
DB_MEMBER = "data/sync_records.db"
MCP_PRIVATE_MEMBER = "mcp/private.pem"
MCP_PUBLIC_MEMBER = "mcp/public.pem"
BROWSER_PREFS_MEMBER = "browser/preferences.json"

ALLOWED_MEMBERS = frozenset(
    {
        CONFIG_MEMBER,
        MAPPING_MEMBER,
        DB_MEMBER,
        MCP_PRIVATE_MEMBER,
        MCP_PUBLIC_MEMBER,
        BROWSER_PREFS_MEMBER,
        "plugins/manifest.json",
    }
)
PLUGIN_MEMBER_PREFIX = "plugins/"
EXPORTABLE_MEMBERS = ALLOWED_MEMBERS
MAX_PLUGIN_PACKAGE_BYTES = 80 * 1024 * 1024


def _member_allowed(name: str) -> bool:
    return name in ALLOWED_MEMBERS or name.startswith(PLUGIN_MEMBER_PREFIX)


REQUIRED_MEMBERS = frozenset({CONFIG_MEMBER, DB_MEMBER})

MAX_RESTORE_POINT_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MAX_UNCOMPRESSED_BYTES = 8 * 1024 * 1024 * 1024  # 8 GiB
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_BROWSER_PREF_BYTES = 256 * 1024
MAX_SMALL_MEMBER_BYTES = 64 * 1024 * 1024
IMPORT_TTL_SECONDS = 30 * 60

DEFAULT_RESTORE_POINT_TIMEZONE = "Asia/Shanghai"
BROWSER_PREFERENCE_KEYS = (
    "app-theme",
    "app-color",
    "app-sidebar",
    "app-config-show-advanced",
    "app-dashboard-cards",
)
_BROWSER_PREF_KEY_SET = frozenset(BROWSER_PREFERENCE_KEYS)
_COLOR_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_MCP_FILE_MAX_BYTES = 1024 * 1024


class RestorePointError(ValueError):
    """还原点校验/操作错误。"""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class RestorePointBuildResult:
    zip_path: Path
    work_dir: Path
    filename: str
    size: int
    summary: dict[str, Any]


@dataclass
class PendingImport:
    import_id: str
    work_dir: Path
    zip_path: Path
    extracted_dir: Path
    manifest: dict[str, Any]
    preview: dict[str, Any] = field(default_factory=dict)
    browser_preferences: dict[str, str] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


_pending_lock = threading.Lock()
_pending_imports: dict[str, PendingImport] = {}
_import_lock: asyncio.Lock | None = None
_import_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_import_lock() -> asyncio.Lock:
    global _import_lock, _import_lock_loop
    loop = asyncio.get_running_loop()
    if _import_lock is None or _import_lock_loop is not loop:
        _import_lock = asyncio.Lock()
        _import_lock_loop = loop
    return _import_lock


def _tmp_root() -> Path:
    root = Path("data/.restore_point_tmp")
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_upload_temp_path() -> Path:
    """为上传的还原点 zip 创建临时文件路径（调用方负责失败时清理）。"""
    return _tmp_root() / f"upload_{uuid.uuid4().hex}.zip"


def discard_upload_temp(path: Path) -> None:
    """删除上传临时文件（inspect 失败/取消时调用）。"""
    _safe_unlink(Path(path))


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _rmtree(path: Path) -> None:
    try:
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_sqlite(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src), timeout=10)
    dst_conn = sqlite3.connect(str(dst))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.tmp")
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp_path), str(target))
    except OSError:
        _safe_unlink(tmp_path)
        raise


def _atomic_write_text(target: Path, text: str) -> None:
    _atomic_write_bytes(target, text.encode("utf-8"))


def _resolve_mcp_paths() -> tuple[Path, Path]:
    try:
        from ..mcp.server import _resolve_key_paths

        private_path, public_path = _resolve_key_paths()
        return Path(private_path), Path(public_path)
    except Exception:
        return (
            Path("data/mcp_private.pem"),
            Path("data/mcp_public.pem"),
        )


def _resolve_mapping_target_path() -> Path:
    """返回导入/回滚时应写入的映射文件路径。"""
    try:
        finder = getattr(mapping_service, "_find_existing_path", None)
        existing = finder() if callable(finder) else None
        if existing:
            return Path(existing)
        status = mapping_service.get_mappings_status()
        file_path = status.get("file_path") if isinstance(status, dict) else None
        if file_path:
            return Path(file_path)
    except Exception:
        pass
    return Path("./bangumi_mapping.json")


def _current_mapping_file() -> Path | None:
    try:
        status = mapping_service.get_mappings_status()
        file_path = status.get("file_path") if isinstance(status, dict) else None
        if file_path and Path(file_path).is_file():
            return Path(file_path)
    except Exception:
        pass
    return None


def _db_scalar(sql: str, default: int = 0) -> int:
    try:

        def _read(conn):
            row = conn.execute(sql).fetchone()
            return int(row[0]) if row and row[0] is not None else 0

        return int(database_manager._execute_with_lock(_read) or 0)
    except Exception:
        return default


def _active_env_override_names() -> list[str]:
    names: list[str] = []
    for (_section, _option), env_var in all_env_overrides().items():
        if os.environ.get(env_var) and env_var not in names:
            names.append(env_var)
    return sorted(names)


def _restore_point_timezone() -> ZoneInfo:
    """还原点时间默认按中国时区；环境变量 TZ 显式指定时优先使用 TZ。"""
    tz_name = (os.environ.get("TZ") or "").strip().lstrip(":") or (
        DEFAULT_RESTORE_POINT_TIMEZONE
    )
    try:
        return ZoneInfo(tz_name)
    except Exception:
        logger.warning(
            "环境变量 TZ=%r 无法识别，还原点时间回退默认时区 %s",
            tz_name,
            DEFAULT_RESTORE_POINT_TIMEZONE,
        )
        return ZoneInfo(DEFAULT_RESTORE_POINT_TIMEZONE)


def validate_browser_preferences(raw: Any) -> dict[str, str]:
    """校验并过滤浏览器偏好（仅保留白名单键）。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RestorePointError("浏览器偏好格式无效：应为对象")
    clean: dict[str, str] = {}
    total_bytes = 0
    for key, value in raw.items():
        if not isinstance(key, str):
            raise RestorePointError("浏览器偏好键名无效")
        if value is None:
            continue
        if not isinstance(value, str):
            raise RestorePointError(f"浏览器偏好 {key} 的值应为字符串")
        total_bytes += len(key.encode("utf-8")) + len(value.encode("utf-8"))
        if total_bytes > MAX_BROWSER_PREF_BYTES:
            raise RestorePointError("浏览器偏好内容过大")
        if key not in _BROWSER_PREF_KEY_SET:
            # 白名单过滤：忽略未知键，保持向后/向前兼容
            continue
        if key == "app-theme" and value and value not in ("light", "dark"):
            raise RestorePointError("浏览器偏好 app-theme 值无效")
        if key == "app-color" and value and not _COLOR_RE.fullmatch(value):
            raise RestorePointError("浏览器偏好 app-color 值无效")
        if key == "app-sidebar" and value not in ("", "collapsed", "expanded"):
            raise RestorePointError("浏览器偏好 app-sidebar 值无效")
        if key == "app-config-show-advanced" and value not in ("", "0", "1"):
            raise RestorePointError("浏览器偏好 app-config-show-advanced 值无效")
        if key == "app-dashboard-cards" and value.strip():
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as e:
                raise RestorePointError(
                    "浏览器偏好 app-dashboard-cards 不是合法 JSON"
                ) from e
            if not isinstance(parsed, (dict, list)):
                raise RestorePointError("浏览器偏好 app-dashboard-cards 结构无效")
        clean[key] = value
    return clean


def _parse_browser_preferences_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise RestorePointError(f"浏览器偏好文件无法解析: {e}") from e
    if not isinstance(raw, dict):
        raise RestorePointError("浏览器偏好文件格式无效")
    prefs = raw.get("preferences")
    if prefs is None:
        prefs = {}
    if not isinstance(prefs, dict):
        raise RestorePointError("浏览器偏好文件格式无效：preferences 应为对象")
    return validate_browser_preferences(prefs)


def collect_export_summary() -> dict[str, Any]:
    """收集导出前概览（只含摘要，不含密钥）。"""
    try:
        sections = len(config_manager.get_config_parser().sections())
    except Exception:
        sections = 0
    try:
        accounts = int(database_manager.count_bangumi_accounts())
    except Exception:
        accounts = 0
    try:
        blocked = int(database_manager.blocked_keyword_count())
    except Exception:
        blocked = 0
    try:
        mappings = len(mapping_service.get_all_mappings())
        rules = len(mapping_service.get_all_rules())
    except Exception:
        mappings = 0
        rules = 0
    db_path = Path(database_manager.db_path)
    db_size = db_path.stat().st_size if db_path.is_file() else 0
    try:
        if Path(str(db_path) + "-wal").is_file():
            db_size += Path(str(db_path) + "-wal").stat().st_size
    except OSError:
        pass
    plugins_summary: list[dict[str, Any]] = []
    try:
        from app.plugins.manager import plugin_manager

        for row in plugin_manager.snapshot():
            plugins_summary.append(
                {
                    "id": row["id"],
                    "origin": row["origin"],
                    "enabled": row["enabled"],
                    "version": row["version"],
                }
            )
    except Exception:
        pass
    return {
        "app_version": get_version(),
        "config_sections": sections,
        "accounts": accounts,
        "blocked_keywords": blocked,
        "mappings": mappings,
        "mapping_rules": rules,
        "sync_records": _db_scalar("SELECT COUNT(*) FROM sync_records"),
        "db_size_bytes": db_size,
        "env_override_names": _active_env_override_names(),
        "plugins": plugins_summary,
    }


def _restore_plugin_packages(extracted: Path) -> None:
    packages = extracted / "plugins" / "packages"
    if not packages.is_dir():
        return
    dest_root = Path("data/plugins")
    dest_root.mkdir(parents=True, exist_ok=True)
    from app.plugins.installer import extract_zip

    for zip_path in packages.glob("*.zip"):
        plugin_id = zip_path.stem
        target = dest_root / plugin_id
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        try:
            extract_zip(zip_path, target)
        except Exception as exc:
            logger.warning(f"导入社区插件包失败: {plugin_id} {exc}")


def _stage_plugin_packages(stage_dir: Path) -> set[str]:
    members: set[str] = set()
    try:
        from app.plugins.installer import package_community_zip
        from app.plugins.manager import plugin_manager

        items = []
        for row in plugin_manager.snapshot():
            if row.get("origin") != "community":
                continue
            dest = stage_dir / "plugins" / "packages" / f"{row['id']}.zip"
            packed = package_community_zip(row["id"], dest)
            if packed and packed.is_file():
                if packed.stat().st_size > MAX_PLUGIN_PACKAGE_BYTES:
                    packed.unlink(missing_ok=True)
                    continue
                members.add(f"plugins/packages/{row['id']}.zip")
                items.append({"id": row["id"], "version": row.get("version")})
        if items:
            manifest_path = stage_dir / "plugins" / "manifest.json"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(
                json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            members.add("plugins/manifest.json")
    except Exception as exc:
        logger.warning(f"导出社区插件包失败: {exc}")
    return members


def build_export(browser_preferences: Any = None) -> RestorePointBuildResult:
    """构建完整还原点 zip 到临时目录；调用方下载后需调用 cleanup_export。"""
    prefs = validate_browser_preferences(browser_preferences)
    tmp_root = _tmp_root()
    work_dir = Path(tempfile.mkdtemp(prefix="export_", dir=str(tmp_root)))
    stage_dir = work_dir / "stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    try:
        config_src = Path(config_manager.active_config_path)
        if not config_src.is_file():
            raise RestorePointError("当前配置文件不存在，无法导出还原点")
        config_dst = stage_dir / CONFIG_MEMBER
        config_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(config_src, config_dst)

        mapping_src = _current_mapping_file()
        mapping_dst = stage_dir / MAPPING_MEMBER
        mapping_dst.parent.mkdir(parents=True, exist_ok=True)
        if mapping_src is not None:
            shutil.copy2(mapping_src, mapping_dst)
        else:
            _atomic_write_text(
                mapping_dst,
                json.dumps({"mappings": {}, "rules": []}, ensure_ascii=False),
            )

        db_src = Path(database_manager.db_path)
        if not db_src.is_file():
            raise RestorePointError("数据库文件不存在，无法导出还原点")
        db_dst = stage_dir / DB_MEMBER
        _backup_sqlite(db_src, db_dst)

        mcp_private, mcp_public = _resolve_mcp_paths()
        if mcp_private.is_file():
            dst = stage_dir / MCP_PRIVATE_MEMBER
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(mcp_private, dst)
        if mcp_public.is_file():
            dst = stage_dir / MCP_PUBLIC_MEMBER
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(mcp_public, dst)

        prefs_dst = stage_dir / BROWSER_PREFS_MEMBER
        prefs_dst.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            prefs_dst,
            json.dumps(
                {
                    "schema_version": 1,
                    "preferences": prefs,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )

        extra_plugin_members = _stage_plugin_packages(stage_dir)

        files_meta: dict[str, str] = {}
        for member in sorted(set(EXPORTABLE_MEMBERS) | extra_plugin_members):
            file_path = stage_dir / member
            if file_path.is_file():
                files_meta[member] = _sha256_file(file_path)

        summary = collect_export_summary()
        export_time = datetime.now(_restore_point_timezone())
        manifest = {
            "product": PRODUCT,
            "package_type": PACKAGE_TYPE,
            "schema_version": RESTORE_POINT_FORMAT_VERSION,
            "app_version": get_version(),
            "created_at": export_time.isoformat(),
            "files": files_meta,
            "summary": summary,
            "browser_preferences_keys": sorted(prefs.keys()),
        }
        _atomic_write_text(
            stage_dir / MANIFEST_NAME,
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )

        timestamp = export_time.strftime("%Y%m%d_%H%M%S")
        filename = f"{PRODUCT}-restore-point-{timestamp}.zip"
        zip_path = work_dir / filename
        with zipfile.ZipFile(
            zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zf:
            zf.write(stage_dir / MANIFEST_NAME, MANIFEST_NAME)
            for member in sorted(files_meta):
                zf.write(stage_dir / member, member)
        size = zip_path.stat().st_size
        return RestorePointBuildResult(
            zip_path=zip_path,
            work_dir=work_dir,
            filename=filename,
            size=size,
            summary=summary,
        )
    except Exception:
        _rmtree(work_dir)
        raise


def cleanup_export(result: RestorePointBuildResult) -> None:
    _rmtree(result.work_dir)


def _prune_expired_pending() -> None:
    now = time.time()
    expired: list[PendingImport] = []
    with _pending_lock:
        for import_id, item in list(_pending_imports.items()):
            if now - float(item.created_at or 0) > IMPORT_TTL_SECONDS:
                expired.append(_pending_imports.pop(import_id))
    for item in expired:
        _rmtree(item.work_dir)
        _safe_unlink(item.zip_path)


def discard_pending_import(import_id: str) -> bool:
    with _pending_lock:
        item = _pending_imports.pop(import_id, None)
    if item is None:
        return False
    _rmtree(item.work_dir)
    _safe_unlink(item.zip_path)
    return True


def _safe_extract_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target: Path,
    *,
    max_bytes: int,
) -> tuple[str, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = 0
    with zf.open(info, "r") as src, open(target, "wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise RestorePointError("还原点解压内容超出限制")
            digest.update(chunk)
            dst.write(chunk)
    return digest.hexdigest(), total


def _validate_config_file(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as e:
        raise RestorePointError(f"配置文件无法读取: {e}") from e
    parser = ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except Exception as e:  # ConfigParserError 等
        raise RestorePointError(f"配置文件格式无效: {e}") from e
    sections = len(parser.sections())
    if sections <= 0:
        raise RestorePointError("配置文件格式无效：配置为空或缺少任何配置段")
    return sections


def _validate_sqlite_file(path: Path) -> dict[str, int]:
    if not path.is_file() or path.stat().st_size <= 0:
        raise RestorePointError("还原点中的数据库文件为空")
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.DatabaseError as e:
        raise RestorePointError(f"数据库文件无法打开: {e}") from e
    try:
        try:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.DatabaseError as e:
            raise RestorePointError(f"数据库完整性检查失败: {e}") from e
        if not rows or str(rows[0][0]).lower() != "ok":
            raise RestorePointError("数据库完整性检查失败")
        tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for required in ("sync_records", "bangumi_accounts"):
            if required not in tables:
                raise RestorePointError(f"还原点数据库缺少核心表: {required}")

        def _count(table: str) -> int:
            if table not in tables:
                return 0
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            return int(row[0]) if row else 0

        return {
            "sync_records": _count("sync_records"),
            "accounts": _count("bangumi_accounts"),
            "blocked_keywords": _count("blocked_rules"),
        }
    finally:
        conn.close()


def _validate_mapping_file(path: Path) -> tuple[int, int]:
    if not path.is_file():
        return 0, 0
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise RestorePointError(f"映射文件无法解析: {e}") from e
    if not isinstance(data, dict):
        raise RestorePointError("映射文件格式无效：顶层应为对象")
    mappings = data.get("mappings", {})
    rules = data.get("rules", [])
    if not isinstance(mappings, dict):
        raise RestorePointError("映射文件格式无效：mappings 应为对象")
    if not isinstance(rules, list):
        raise RestorePointError("映射文件格式无效：rules 应为数组")
    return len(mappings), len(rules)


def inspect_upload(zip_path: Path) -> dict[str, Any]:
    """校验上传的还原点 zip 并返回预览摘要（需登录后调用）。"""
    _prune_expired_pending()
    zip_path = Path(zip_path)
    try:
        size = zip_path.stat().st_size
    except OSError as e:
        raise RestorePointError(f"上传文件无法读取: {e}") from e
    if size <= 0:
        raise RestorePointError("上传文件为空")
    if size > MAX_RESTORE_POINT_UPLOAD_BYTES:
        raise RestorePointError("还原点文件过大", status_code=413)

    import_id = uuid.uuid4().hex
    work_dir = _tmp_root() / f"import_{import_id}"
    extracted_dir = work_dir / "extracted"
    extracted_dir.mkdir(parents=True, exist_ok=True)
    try:
        try:
            zf = zipfile.ZipFile(zip_path, "r")
        except zipfile.BadZipFile as e:
            raise RestorePointError("还原点文件不是合法的 zip 压缩包") from e

        with zf:
            infos = zf.infolist()
            file_infos: dict[str, zipfile.ZipInfo] = {}
            total_uncompressed = 0
            for info in infos:
                name = info.filename
                if info.is_dir():
                    raise RestorePointError("还原点压缩包不允许包含目录条目")
                if name != MANIFEST_NAME and not _member_allowed(name):
                    raise RestorePointError(f"还原点包含不允许的文件: {name}")
                if name in file_infos:
                    raise RestorePointError(f"还原点包含重复条目: {name}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise RestorePointError("还原点不允许包含符号链接")
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                    raise RestorePointError("还原点解压后体积超出限制")
                file_infos[name] = info

            if MANIFEST_NAME not in file_infos:
                raise RestorePointError("还原点缺少 manifest.json")
            manifest_info = file_infos[MANIFEST_NAME]
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise RestorePointError("manifest.json 过大")
            with zf.open(manifest_info, "r") as f:
                raw_manifest = f.read(MAX_MANIFEST_BYTES + 1)
            if len(raw_manifest) > MAX_MANIFEST_BYTES:
                raise RestorePointError("manifest.json 过大")
            try:
                manifest = json.loads(raw_manifest.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise RestorePointError(f"manifest.json 无法解析: {e}") from e
            if not isinstance(manifest, dict):
                raise RestorePointError("manifest.json 格式无效")
            if manifest.get("package_type") != PACKAGE_TYPE:
                raise RestorePointError("不是 Bangumi-Syncer 还原点文件")
            try:
                schema_version = int(manifest.get("schema_version", 0))
            except (TypeError, ValueError) as e:
                raise RestorePointError("还原点版本号无效") from e
            if schema_version < 1:
                raise RestorePointError("还原点版本号无效")
            if schema_version > RESTORE_POINT_FORMAT_VERSION:
                raise RestorePointError(
                    "还原点版本高于当前程序支持的版本，请先升级程序"
                )
            files_meta = manifest.get("files")
            if not isinstance(files_meta, dict) or not files_meta:
                raise RestorePointError("还原点 manifest 缺少文件清单")

            actual_members = set(file_infos) - {MANIFEST_NAME}
            listed_members = set(files_meta)
            if actual_members != listed_members:
                raise RestorePointError("还原点文件清单与实际内容不一致")
            if any(not _member_allowed(m) for m in listed_members):
                raise RestorePointError("还原点文件清单包含非法文件")
            for required in REQUIRED_MEMBERS:
                if required not in listed_members:
                    raise RestorePointError(f"还原点缺少必要文件: {required}")

            extracted_paths: dict[str, Path] = {}
            extracted_total = 0
            for member in sorted(listed_members):
                info = file_infos[member]
                expected_sha = files_meta.get(member)
                if not isinstance(expected_sha, str) or len(expected_sha) != 64:
                    raise RestorePointError(f"manifest 中 {member} 的校验值无效")
                if member == DB_MEMBER:
                    max_bytes = MAX_UNCOMPRESSED_BYTES
                elif member == BROWSER_PREFS_MEMBER:
                    max_bytes = MAX_BROWSER_PREF_BYTES
                elif member in (MCP_PRIVATE_MEMBER, MCP_PUBLIC_MEMBER):
                    max_bytes = _MCP_FILE_MAX_BYTES
                else:
                    max_bytes = MAX_SMALL_MEMBER_BYTES
                target = extracted_dir / member
                try:
                    digest, actual_size = _safe_extract_member(
                        zf, info, target, max_bytes=max_bytes
                    )
                except RestorePointError:
                    raise
                except Exception as e:  # noqa: BLE001 - zip CRC/压缩流损坏等
                    raise RestorePointError(
                        f"还原点文件损坏或解压失败（{member}）"
                    ) from e
                extracted_total += actual_size
                if extracted_total > MAX_UNCOMPRESSED_BYTES:
                    raise RestorePointError("还原点解压后体积超出限制")
                if digest.lower() != expected_sha.lower():
                    raise RestorePointError(f"{member} 校验失败（文件可能已损坏）")
                extracted_paths[member] = target

        config_sections = _validate_config_file(extracted_paths[CONFIG_MEMBER])
        db_stats = _validate_sqlite_file(extracted_paths[DB_MEMBER])
        mapping_path = extracted_paths.get(MAPPING_MEMBER)
        mappings_count = 0
        rules_count = 0
        if mapping_path is not None:
            mappings_count, rules_count = _validate_mapping_file(mapping_path)
        browser_prefs = _parse_browser_preferences_file(
            extracted_paths.get(
                BROWSER_PREFS_MEMBER, extracted_dir / BROWSER_PREFS_MEMBER
            )
        )
        mcp_keys = [
            m for m in (MCP_PRIVATE_MEMBER, MCP_PUBLIC_MEMBER) if m in extracted_paths
        ]
        source_version = str(manifest.get("app_version") or "")
        warnings: list[str] = []
        if source_version and source_version != get_version():
            warnings.append(
                f"还原点来自版本 {source_version}，当前版本为 {get_version()}，导入后将按当前版本迁移数据结构。"
            )
        if _active_env_override_names():
            warnings.append("当前实例存在环境变量覆盖项，导入后环境变量仍会优先生效。")

        preview = {
            "import_id": import_id,
            "source": {
                "app_version": source_version,
                "created_at": str(manifest.get("created_at") or ""),
                "schema_version": schema_version,
            },
            "summary": {
                "config_sections": config_sections,
                "accounts": db_stats["accounts"],
                "blocked_keywords": db_stats["blocked_keywords"],
                "mappings": mappings_count,
                "mapping_rules": rules_count,
                "sync_records": db_stats["sync_records"],
                "db_size_bytes": extracted_paths[DB_MEMBER].stat().st_size,
                "mcp_keys": mcp_keys,
                "browser_preference_keys": sorted(browser_prefs.keys()),
            },
            "browser_preferences": browser_prefs,
            "warnings": warnings,
        }
        pending = PendingImport(
            import_id=import_id,
            work_dir=work_dir,
            zip_path=Path(zip_path),
            extracted_dir=extracted_dir,
            manifest=manifest,
            preview=preview,
            browser_preferences=browser_prefs,
        )
        with _pending_lock:
            _pending_imports[import_id] = pending
        return preview
    except Exception:
        _rmtree(work_dir)
        raise


def _capture_rollback_state(rollback_dir: Path) -> dict[str, Any]:
    """保存导入前当前实例的配置/映射/MCP 密钥/数据库，用于失败回滚。"""
    rollback_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {}

    config_path = Path(config_manager.active_config_path)
    meta["config_path"] = str(config_path)
    meta["config_existed"] = config_path.is_file()
    if config_path.is_file():
        shutil.copy2(config_path, rollback_dir / "config.ini")

    mapping_path = _resolve_mapping_target_path()
    meta["mapping_path"] = str(mapping_path)
    meta["mapping_existed"] = mapping_path.is_file()
    if mapping_path.is_file():
        shutil.copy2(mapping_path, rollback_dir / "bangumi_mapping.json")

    db_path = Path(database_manager.db_path)
    meta["db_path"] = str(db_path)
    if db_path.is_file():
        _backup_sqlite(db_path, rollback_dir / "sync_records.db")
    meta["db_existed"] = (rollback_dir / "sync_records.db").is_file()

    private_path, public_path = _resolve_mcp_paths()
    meta["mcp_private_path"] = str(private_path)
    meta["mcp_public_path"] = str(public_path)
    meta["mcp_private_existed"] = private_path.is_file()
    meta["mcp_public_existed"] = public_path.is_file()
    if private_path.is_file():
        shutil.copy2(private_path, rollback_dir / "mcp_private.pem")
    if public_path.is_file():
        shutil.copy2(public_path, rollback_dir / "mcp_public.pem")

    _atomic_write_text(
        rollback_dir / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2)
    )
    return meta


async def _restore_rollback_state(rollback_dir: Path) -> None:
    meta_path = rollback_dir / "meta.json"
    if not meta_path.is_file():
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    config_restore = rollback_dir / "config.ini"
    if meta.get("config_existed") and config_restore.is_file():
        await asyncio.to_thread(config_manager.restore_config_from_file, config_restore)
    mapping_restore = rollback_dir / "bangumi_mapping.json"
    mapping_path = Path(meta.get("mapping_path") or "./bangumi_mapping.json")
    if meta.get("mapping_existed") and mapping_restore.is_file():
        _atomic_write_bytes(mapping_path, mapping_restore.read_bytes())
    elif not meta.get("mapping_existed"):
        _safe_unlink(mapping_path)
    for key, member in (
        ("mcp_private", "mcp_private.pem"),
        ("mcp_public", "mcp_public.pem"),
    ):
        target = Path(meta.get(f"{key}_path") or "")
        src = rollback_dir / member
        if meta.get(f"{key}_existed") and src.is_file():
            _atomic_write_bytes(target, src.read_bytes())
        elif not meta.get(f"{key}_existed") and str(target):
            _safe_unlink(target)
    db_restore = rollback_dir / "sync_records.db"
    if meta.get("db_existed") and db_restore.is_file():
        await asyncio.to_thread(database_manager.replace_database_file, db_restore)
    try:
        from .mapping_service import mapping_service

        await asyncio.to_thread(mapping_service.reload_custom_mappings)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"回滚后重新加载映射失败: {e}")
    try:
        from .config_runtime import config_runtime

        await config_runtime.apply_full_reload(clear_sessions=False)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"回滚后配置热重载失败: {e}")
    try:
        from ..core.scheduler_registry import scheduler_registry

        await scheduler_registry.start_all()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"回滚后重启调度器失败: {e}")


def _changed_restart_required_fields(
    old_snapshot: dict[str, dict[str, str]], new_snapshot: dict[str, dict[str, str]]
) -> list[str]:
    changed: list[str] = []
    for path in restart_required_fields():
        section_key, _, option = path.partition(".")
        section = section_key.replace("_", "-")
        old_val = (old_snapshot.get(section) or {}).get(option)
        new_val = (new_snapshot.get(section) or {}).get(option)
        if old_val != new_val:
            changed.append(path)
    return changed


async def apply_import(import_id: str) -> dict[str, Any]:
    """整体应用一个已校验的还原点。失败时自动回滚。"""
    _prune_expired_pending()
    with _pending_lock:
        pending = _pending_imports.pop(import_id, None)
    if pending is None:
        raise RestorePointError("还原点不存在或已过期，请重新上传", status_code=404)

    lock = _get_import_lock()
    async with lock:
        from ..core.scheduler_registry import scheduler_registry
        from .config_runtime import config_runtime

        rollback_dir = _tmp_root() / f"rollback_{uuid.uuid4().hex}"
        old_snapshot = config_manager.get_raw_snapshot(fire_changes=False)
        preview = dict(pending.preview)
        applied = False
        try:
            await asyncio.to_thread(_capture_rollback_state, rollback_dir)
            with config_runtime.suspend_external_reload():
                try:
                    await scheduler_registry.stop_all()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"导入还原点前停止调度器失败: {e}")

                extracted = pending.extracted_dir
                config_src = extracted / CONFIG_MEMBER
                await asyncio.to_thread(
                    config_manager.restore_config_from_file, config_src
                )

                mapping_src = extracted / MAPPING_MEMBER
                if mapping_src.is_file():
                    _atomic_write_bytes(
                        _resolve_mapping_target_path(), mapping_src.read_bytes()
                    )

                private_path, public_path = _resolve_mcp_paths()
                for src_member, target in (
                    (MCP_PRIVATE_MEMBER, private_path),
                    (MCP_PUBLIC_MEMBER, public_path),
                ):
                    src = extracted / src_member
                    if src.is_file():
                        _atomic_write_bytes(target, src.read_bytes())
                    else:
                        # 完整复刻：还原点未包含该密钥时清除目标机已有密钥
                        _safe_unlink(target)

                await asyncio.to_thread(
                    database_manager.replace_database_file, extracted / DB_MEMBER
                )
                await asyncio.to_thread(_restore_plugin_packages, extracted)
                try:
                    from app.plugins.manager import plugin_manager
                    from app.plugins.migration import migrate_ini_plugins_to_db

                    migrate_ini_plugins_to_db()
                    await plugin_manager.reload_all()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"导入后重载插件失败: {e}")

                report = await config_runtime.apply_full_reload(clear_sessions=True)
                try:
                    await scheduler_registry.start_all()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"导入后启动调度器失败: {e}")
                    report.errors.append(f"启动调度器失败: {e}")

                applied = True
                new_snapshot = config_manager.get_raw_snapshot()
                try:
                    from ..core.security import security_manager

                    security_manager.active_sessions.clear()
                    need_relogin = bool(
                        security_manager.get_auth_config().get("enabled", False)
                    )
                except Exception:
                    need_relogin = True
                result = {
                    "summary": preview.get("summary", {}),
                    "source": preview.get("source", {}),
                    "browser_preferences": pending.browser_preferences,
                    "need_relogin": need_relogin,
                    "restart_required_fields": _changed_restart_required_fields(
                        old_snapshot, new_snapshot
                    ),
                    "warnings": list(preview.get("warnings", [])) + list(report.errors),
                }
        except Exception as e:
            logger.error(f"导入还原点失败，准备回滚: {e}")
            try:
                with config_runtime.suspend_external_reload():
                    await _restore_rollback_state(rollback_dir)
            except Exception as rollback_err:  # noqa: BLE001
                logger.error(f"还原点失败回滚异常: {rollback_err}")
                raise RestorePointError(
                    f"导入还原点失败，且回滚异常: {e}; {rollback_err}",
                    status_code=500,
                ) from e
            raise RestorePointError(
                f"导入还原点失败，已回滚到导入前状态: {e}", status_code=500
            ) from e
        finally:
            _rmtree(pending.work_dir)
            _rmtree(rollback_dir)
            if pending.zip_path.exists():
                _safe_unlink(pending.zip_path)

        return result if applied else {"summary": preview.get("summary", {})}


# 延迟导入避免模块循环（mapping_service 依赖较多）
from .mapping_service import mapping_service  # noqa: E402

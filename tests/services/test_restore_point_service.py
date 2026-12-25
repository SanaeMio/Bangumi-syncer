"""还原点导出/导出校验/导入回滚服务测试。"""

from __future__ import annotations

import contextlib
import hashlib
import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.config import ConfigManager
from app.core.database import DatabaseManager
from app.services import restore_point_service as rp
from app.services.config_runtime import ConfigReloadReport
from app.services.restore_point_service import RestorePointError


def _make_config_manager(tmp_path: Path, ini_text: str) -> ConfigManager:
    path = tmp_path / "config.ini"
    path.write_text(ini_text, encoding="utf-8")
    cm = ConfigManager.__new__(ConfigManager)
    cm.platform = "Test"
    cm.cwd = tmp_path
    cm.config_paths = {
        "env": None,
        "mounted": tmp_path / "__no_mounted__.ini",
        "dev": tmp_path / "__no_dev__.ini",
        "default": path,
    }
    cm.active_config_path = path
    cm._config_cache = None
    cm._last_modified = 0
    cm._config_version = 0
    cm._change_listeners = []
    cm._change_dirty = False
    cm._batch_depth = 0
    cm._batch_dirty = False
    cm._batch_snapshot = None
    cm._config_load_degraded = False
    cm._load_config()
    return cm


class FakeMappingService:
    def __init__(self, path: Path):
        self.path = path
        self.reloads = 0

    def _find_existing_path(self):
        return str(self.path) if self.path.is_file() else None

    def get_mappings_status(self):
        return {"file_path": str(self.path) if self.path.is_file() else None}

    def get_all_mappings(self):
        if self.path.is_file():
            try:
                return json.loads(self.path.read_text(encoding="utf-8")).get(
                    "mappings", {}
                )
            except Exception:
                return {}
        return {}

    def get_all_rules(self):
        if self.path.is_file():
            try:
                return json.loads(self.path.read_text(encoding="utf-8")).get(
                    "rules", []
                )
            except Exception:
                return []
        return []

    def reload_custom_mappings(self):
        self.reloads += 1
        return {}


@pytest.fixture
def rp_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cm = _make_config_manager(
        tmp_path,
        """[auth]
username = admin
password = old-password-hash
secret_key = unit-test-secret-key
[llm]
api_key = old-key
[web]
base_path = /old
""",
    )
    db_path = tmp_path / "data" / "sync_records.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = DatabaseManager(str(db_path))
    db.log_sync_record(
        user_name="u1",
        title="Old Anime",
        ori_title="",
        season=1,
        episode=1,
        status="success",
        source="test",
    )
    mapping_path = tmp_path / "bangumi_mapping.json"
    mapping_path.write_text(
        json.dumps({"mappings": {"Old Anime": "123"}, "rules": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    fake_mapping = FakeMappingService(mapping_path)
    mcp_private = tmp_path / "data" / "mcp_private.pem"
    mcp_public = tmp_path / "data" / "mcp_public.pem"
    mcp_private.write_text("PRIVATE-KEY", encoding="utf-8")
    mcp_public.write_text("PUBLIC-KEY", encoding="utf-8")

    monkeypatch.setattr(rp, "config_manager", cm)
    monkeypatch.setattr(rp, "database_manager", db)
    monkeypatch.setattr(rp, "mapping_service", fake_mapping)
    monkeypatch.setattr(rp, "_resolve_mcp_paths", lambda: (mcp_private, mcp_public))
    rp._pending_imports.clear()
    try:
        yield {
            "cm": cm,
            "db": db,
            "mapping": fake_mapping,
            "mapping_path": mapping_path,
            "mcp_private": mcp_private,
            "mcp_public": mcp_public,
            "tmp": tmp_path,
        }
    finally:
        db.close()
        rp._pending_imports.clear()


def _make_export(tmp_path: Path) -> tuple[rp.RestorePointBuildResult, dict[str, str]]:
    result = rp.build_export(
        {"app-theme": "dark", "app-color": "sakura", "unknown-key": "ignored"}
    )
    upload = tmp_path / "upload.zip"
    upload.write_bytes(result.zip_path.read_bytes())
    return result, {"upload": str(upload)}


def test_export_and_inspect_roundtrip(rp_env):
    tmp = rp_env["tmp"]
    result, paths = _make_export(tmp)
    try:
        assert result.zip_path.is_file()
        assert result.filename.startswith("bangumi-syncer-restore-point-")
        with zipfile.ZipFile(result.zip_path) as zf:
            names = set(zf.namelist())
            assert rp.MANIFEST_NAME in names
            assert rp.CONFIG_MEMBER in names
            assert rp.MAPPING_MEMBER in names
            assert rp.DB_MEMBER in names
            assert rp.MCP_PRIVATE_MEMBER in names
            assert rp.MCP_PUBLIC_MEMBER in names
            assert rp.BROWSER_PREFS_MEMBER in names
            manifest = json.loads(zf.read(rp.MANIFEST_NAME))
            assert manifest["package_type"] == rp.PACKAGE_TYPE
            assert manifest["schema_version"] == rp.RESTORE_POINT_FORMAT_VERSION
            assert "unknown-key" not in manifest["browser_preferences_keys"]
            for member, sha in manifest["files"].items():
                digest = hashlib.sha256(zf.read(member)).hexdigest()
                assert digest == sha

        preview = rp.inspect_upload(Path(paths["upload"]))
        assert preview["import_id"]
        assert preview["browser_preferences"] == {
            "app-theme": "dark",
            "app-color": "sakura",
        }
        assert preview["summary"]["accounts"] == 0
        assert preview["summary"]["mappings"] == 1
        assert preview["summary"]["sync_records"] == 1
        assert rp.MCP_PRIVATE_MEMBER in preview["summary"]["mcp_keys"]

        assert rp.discard_pending_import(preview["import_id"]) is True
        assert preview["import_id"] not in rp._pending_imports
    finally:
        rp.cleanup_export(result)


def _rewrite_zip(src: Path, dst: Path, mutate) -> None:
    with zipfile.ZipFile(src) as zin:
        entries = {info.filename: zin.read(info.filename) for info in zin.infolist()}
    mutate(entries)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)


def _update_manifest_hash(entries: dict[str, bytes], member: str) -> None:
    manifest = json.loads(entries[rp.MANIFEST_NAME])
    manifest["files"][member] = hashlib.sha256(entries[member]).hexdigest()
    entries[rp.MANIFEST_NAME] = json.dumps(manifest).encode("utf-8")


def test_inspect_rejects_extra_member_and_bad_checksum(rp_env):
    tmp = rp_env["tmp"]
    result, _ = _make_export(tmp)
    try:
        bad_extra = tmp / "extra.zip"
        _rewrite_zip(
            result.zip_path,
            bad_extra,
            lambda e: e.__setitem__("evil.txt", b"boom"),
        )
        with pytest.raises(RestorePointError, match="不允许的文件"):
            rp.inspect_upload(bad_extra)

        bad_hash = tmp / "badhash.zip"
        _rewrite_zip(
            result.zip_path,
            bad_hash,
            lambda e: e.__setitem__(rp.CONFIG_MEMBER, e[rp.CONFIG_MEMBER] + b"\n#x"),
        )
        with pytest.raises(RestorePointError, match="校验失败"):
            rp.inspect_upload(bad_hash)
    finally:
        rp.cleanup_export(result)


def test_inspect_rejects_invalid_config_db_and_future_schema(rp_env):
    tmp = rp_env["tmp"]
    result, _ = _make_export(tmp)
    try:
        bad_cfg = tmp / "bad_cfg.zip"

        def _mut_cfg(e):
            e[rp.CONFIG_MEMBER] = b"not a valid ini"
            _update_manifest_hash(e, rp.CONFIG_MEMBER)

        _rewrite_zip(result.zip_path, bad_cfg, _mut_cfg)
        with pytest.raises(RestorePointError, match="配置文件格式无效"):
            rp.inspect_upload(bad_cfg)

        bad_db = tmp / "bad_db.zip"

        def _mut_db(e):
            e[rp.DB_MEMBER] = b"not a sqlite database"
            _update_manifest_hash(e, rp.DB_MEMBER)

        _rewrite_zip(result.zip_path, bad_db, _mut_db)
        with pytest.raises(RestorePointError):
            rp.inspect_upload(bad_db)

        bad_prefs = tmp / "bad_prefs.zip"

        def _mut_prefs(e):
            e[rp.BROWSER_PREFS_MEMBER] = json.dumps(
                {"preferences": {"app-theme": "neon"}}
            ).encode("utf-8")
            _update_manifest_hash(e, rp.BROWSER_PREFS_MEMBER)

        _rewrite_zip(result.zip_path, bad_prefs, _mut_prefs)
        with pytest.raises(RestorePointError, match="app-theme"):
            rp.inspect_upload(bad_prefs)

        future = tmp / "future.zip"

        def _mut_schema(e):
            manifest = json.loads(e[rp.MANIFEST_NAME])
            manifest["schema_version"] = rp.RESTORE_POINT_FORMAT_VERSION + 1
            e[rp.MANIFEST_NAME] = json.dumps(manifest).encode("utf-8")

        _rewrite_zip(result.zip_path, future, _mut_schema)
        with pytest.raises(RestorePointError, match="高于当前程序支持的版本"):
            rp.inspect_upload(future)
    finally:
        rp.cleanup_export(result)


@pytest.mark.asyncio
async def test_apply_import_full_clone_and_restore(rp_env, monkeypatch):
    env = rp_env
    tmp = env["tmp"]
    cm: ConfigManager = env["cm"]
    db: DatabaseManager = env["db"]
    mapping: FakeMappingService = env["mapping"]
    result, paths = _make_export(tmp)

    # 修改当前实例状态，模拟导入覆盖前的旧状态
    cm.set_config("llm", "api_key", "current-key")
    cm.save_config()
    db.log_sync_record(
        user_name="u2",
        title="Current Anime",
        ori_title="",
        season=1,
        episode=1,
        status="success",
        source="test",
    )
    env["mapping_path"].write_text(
        json.dumps({"mappings": {"Current Anime": "999"}, "rules": []}),
        encoding="utf-8",
    )
    env["mcp_private"].write_text("CURRENT-PRIVATE", encoding="utf-8")

    preview = rp.inspect_upload(Path(paths["upload"]))
    fake_runtime = MagicMock()
    fake_runtime.suspend_external_reload.return_value = contextlib.nullcontext()
    fake_runtime.apply_full_reload = AsyncMock(return_value=ConfigReloadReport())
    fake_registry = MagicMock()
    fake_registry.stop_all = AsyncMock()
    fake_registry.start_all = AsyncMock()
    fake_security = MagicMock()
    fake_security.get_auth_config.return_value = {"enabled": True}
    import app.core.scheduler_registry as sr_module
    import app.core.security as sec_module
    import app.services.config_runtime as cr_module

    monkeypatch.setattr(cr_module, "config_runtime", fake_runtime)
    monkeypatch.setattr(sr_module, "scheduler_registry", fake_registry)
    monkeypatch.setattr(sec_module, "security_manager", fake_security)
    with patch("app.services.mapping_service.mapping_service", mapping):
        out = await rp.apply_import(preview["import_id"])

    assert out["need_relogin"] is True
    assert out["browser_preferences"]["app-theme"] == "dark"
    assert out["summary"]["sync_records"] == 1
    assert fake_registry.stop_all.await_count == 1
    assert fake_registry.start_all.await_count == 1
    fake_runtime.apply_full_reload.assert_awaited_once_with(clear_sessions=True)

    # 配置与映射恢复到导出时内容
    assert cm.get("llm", "api_key") == "old-key"
    assert cm.get("auth", "secret_key") == "unit-test-secret-key"
    assert json.loads(env["mapping_path"].read_text(encoding="utf-8")) == {
        "mappings": {"Old Anime": "123"},
        "rules": [],
    }
    assert env["mcp_private"].read_text(encoding="utf-8") == "PRIVATE-KEY"

    # 数据库恢复到导出时内容
    records = db.get_sync_records(limit=20)
    titles = [item["title"] for item in records.get("records", records)]
    assert "Old Anime" in titles
    assert "Current Anime" not in titles
    # 导入后待处理文件已清理
    assert preview["import_id"] not in rp._pending_imports
    assert not Path(paths["upload"]).exists()
    rp.cleanup_export(result)


@pytest.mark.asyncio
async def test_apply_import_removes_mcp_keys_absent_in_package(rp_env, monkeypatch):
    env = rp_env
    tmp = env["tmp"]
    # 导出时没有 MCP 密钥
    env["mcp_private"].unlink()
    env["mcp_public"].unlink()
    result, paths = _make_export(tmp)
    # 目标机当前存在旧密钥
    env["mcp_private"].write_text("OLD-PRIVATE", encoding="utf-8")
    env["mcp_public"].write_text("OLD-PUBLIC", encoding="utf-8")

    preview = rp.inspect_upload(Path(paths["upload"]))
    assert preview["summary"]["mcp_keys"] == []

    fake_runtime = MagicMock()
    fake_runtime.suspend_external_reload.return_value = contextlib.nullcontext()
    fake_runtime.apply_full_reload = AsyncMock(return_value=ConfigReloadReport())
    fake_registry = MagicMock()
    fake_registry.stop_all = AsyncMock()
    fake_registry.start_all = AsyncMock()
    fake_security = MagicMock()
    fake_security.get_auth_config.return_value = {"enabled": False}
    import app.core.scheduler_registry as sr_module
    import app.core.security as sec_module
    import app.services.config_runtime as cr_module

    monkeypatch.setattr(cr_module, "config_runtime", fake_runtime)
    monkeypatch.setattr(sr_module, "scheduler_registry", fake_registry)
    monkeypatch.setattr(sec_module, "security_manager", fake_security)
    with patch("app.services.mapping_service.mapping_service", env["mapping"]):
        out = await rp.apply_import(preview["import_id"])

    assert out["need_relogin"] is False
    assert not env["mcp_private"].exists()
    assert not env["mcp_public"].exists()
    rp.cleanup_export(result)


@pytest.mark.asyncio
async def test_apply_import_rolls_back_on_failure(rp_env, monkeypatch):
    env = rp_env
    tmp = env["tmp"]
    cm: ConfigManager = env["cm"]
    db: DatabaseManager = env["db"]
    result, paths = _make_export(tmp)

    # 当前状态（导入前）
    cm.set_config("llm", "api_key", "before-key")
    cm.save_config()
    db.log_sync_record(
        user_name="u2",
        title="Before Anime",
        ori_title="",
        season=1,
        episode=1,
        status="success",
        source="test",
    )
    env["mcp_private"].write_text("BEFORE-PRIVATE", encoding="utf-8")
    before_config = Path(cm.active_config_path).read_text(encoding="utf-8")

    preview = rp.inspect_upload(Path(paths["upload"]))
    fake_runtime = MagicMock()
    fake_runtime.suspend_external_reload.return_value = contextlib.nullcontext()
    fake_runtime.apply_full_reload = AsyncMock(
        side_effect=[RuntimeError("boom"), ConfigReloadReport()]
    )
    fake_registry = MagicMock()
    fake_registry.stop_all = AsyncMock()
    fake_registry.start_all = AsyncMock()
    fake_security = MagicMock()
    fake_security.get_auth_config.return_value = {"enabled": True}
    import app.core.scheduler_registry as sr_module
    import app.core.security as sec_module
    import app.services.config_runtime as cr_module

    monkeypatch.setattr(cr_module, "config_runtime", fake_runtime)
    monkeypatch.setattr(sr_module, "scheduler_registry", fake_registry)
    monkeypatch.setattr(sec_module, "security_manager", fake_security)
    with patch("app.services.mapping_service.mapping_service", env["mapping"]):
        with pytest.raises(RestorePointError, match="已回滚"):
            await rp.apply_import(preview["import_id"])

    assert Path(cm.active_config_path).read_text(encoding="utf-8") == before_config
    assert cm.get("llm", "api_key") == "before-key"
    titles = [
        item["title"] for item in db.get_sync_records(limit=20).get("records", [])
    ]
    assert "Before Anime" in titles
    assert env["mcp_private"].read_text(encoding="utf-8") == "BEFORE-PRIVATE"
    rp.cleanup_export(result)


def test_export_time_defaults_to_china_and_respects_tz_env(rp_env, monkeypatch):
    tmp = rp_env["tmp"]
    monkeypatch.delenv("TZ", raising=False)
    result, _ = _make_export(tmp)
    try:
        with zipfile.ZipFile(result.zip_path) as zf:
            manifest = json.loads(zf.read(rp.MANIFEST_NAME))
        created = datetime.fromisoformat(manifest["created_at"])
        assert created.utcoffset() == timedelta(hours=8)
    finally:
        rp.cleanup_export(result)

    monkeypatch.setenv("TZ", "UTC")
    result2, _ = _make_export(tmp)
    try:
        with zipfile.ZipFile(result2.zip_path) as zf:
            manifest2 = json.loads(zf.read(rp.MANIFEST_NAME))
        created2 = datetime.fromisoformat(manifest2["created_at"])
        assert created2.utcoffset() == timedelta(0)
    finally:
        rp.cleanup_export(result2)


def test_browser_preference_validation_limits():
    assert rp.validate_browser_preferences(None) == {}
    assert rp.validate_browser_preferences({"unknown": "x"}) == {}
    with pytest.raises(RestorePointError):
        rp.validate_browser_preferences({"app-theme": "rainbow"})
    with pytest.raises(RestorePointError):
        rp.validate_browser_preferences({"app-dashboard-cards": "{bad json"})
    with pytest.raises(RestorePointError):
        rp.validate_browser_preferences({"app-theme": 123})

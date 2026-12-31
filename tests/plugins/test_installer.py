"""ZIP 安装：Zip Slip、符号链接与体积上限。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from app.plugins.installer import (
    MAX_ZIP_COMPRESSED,
    PluginInstallError,
    extract_zip,
    read_bounded_upload,
)


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_read_bounded_upload_rejects_oversized():
    class _Upload:
        def __init__(self) -> None:
            self._sent = False

        async def read(self, size: int = -1) -> bytes:
            if self._sent:
                return b""
            self._sent = True
            return b"x" * (MAX_ZIP_COMPRESSED + 1)

    with pytest.raises(PluginInstallError, match="20MiB"):
        await read_bounded_upload(_Upload())


def test_rejects_zip_slip(tmp_path: Path):
    zip_path = tmp_path / "evil.zip"
    zip_path.write_bytes(_zip_bytes({"../../outside.txt": b"nope"}))
    with pytest.raises(PluginInstallError, match="路径不合法"):
        extract_zip(zip_path, tmp_path / "out")


def test_extracts_valid_plugin(tmp_path: Path):
    manifest = b"""{
  "id": "demo-plugin",
  "name": "Demo",
  "version": "1.0.0",
  "category": "utility",
  "api_version": ">=1.0,<2.0",
  "permissions": [],
  "config_version": 1
}"""
    zip_path = tmp_path / "ok.zip"
    zip_path.write_bytes(_zip_bytes({"plugin.json": manifest, "plugin.py": b"x = 1\n"}))
    dest = tmp_path / "out"
    parsed = extract_zip(zip_path, dest)
    assert parsed.id == "demo-plugin"
    assert (dest / "plugin.json").is_file()


def test_rejects_symlink(tmp_path: Path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        zf.writestr(info, b"target")
    zip_path = tmp_path / "link.zip"
    zip_path.write_bytes(buf.getvalue())
    with pytest.raises(PluginInstallError, match="符号链接"):
        extract_zip(zip_path, tmp_path / "out")


def test_rejects_builtin_id(tmp_path: Path):
    manifest = b"""{
  "id": "builtin-plex",
  "name": "Nope",
  "version": "1.0.0",
  "category": "utility",
  "api_version": ">=1.0,<2.0",
  "permissions": [],
  "config_version": 1
}"""
    zip_path = tmp_path / "bad.zip"
    zip_path.write_bytes(_zip_bytes({"plugin.json": manifest}))
    with pytest.raises(PluginInstallError, match="内置"):
        extract_zip(zip_path, tmp_path / "out")

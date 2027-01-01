"""加载内置与社区插件（未启用只解析 plugin.json）。"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path

from app.core.logging import logger
from app.plugins.models import PluginManifest
from app.plugins.sdk import PLUGIN_API_VERSION, PluginBase
from app.plugins.versioning import satisfies_range

BUILTIN_ROOT = Path(__file__).resolve().parent / "builtin"
COMMUNITY_ROOT = Path("data/plugins")
DEV_ROOT = Path("data/plugins/dev")


def community_root() -> Path:
    return COMMUNITY_ROOT


def parse_manifest(path: Path) -> PluginManifest:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("plugin.json 必须是对象")
    return PluginManifest.model_validate(data)


def discover_builtin() -> list[tuple[PluginManifest, Path]]:
    items: list[tuple[PluginManifest, Path]] = []
    if not BUILTIN_ROOT.is_dir():
        return items
    for child in sorted(BUILTIN_ROOT.iterdir()):
        manifest_path = child / "plugin.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = parse_manifest(manifest_path)
        except Exception as exc:
            logger.error(f"内置插件清单无效: {child.name} {exc}")
            continue
        if not manifest.id.startswith("builtin-"):
            logger.error(f"内置插件 id 必须以 builtin- 开头: {manifest.id}")
            continue
        items.append((manifest, child))
    return items


def discover_community(
    *, include_dev: bool = False
) -> list[tuple[PluginManifest, Path]]:
    items: list[tuple[PluginManifest, Path]] = []
    roots = [COMMUNITY_ROOT]
    if include_dev:
        roots.append(DEV_ROOT)
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if child.name.startswith(".") or child.name == "dev":
                continue
            manifest_path = child / "plugin.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = parse_manifest(manifest_path)
            except Exception as exc:
                logger.error(f"社区插件清单无效: {child.name} {exc}")
                continue
            if manifest.id.startswith("builtin-"):
                logger.error(f"社区插件不得占用 builtin- 前缀: {manifest.id}")
                continue
            items.append((manifest, child))
    return items


def validate_api_version(manifest: PluginManifest) -> bool:
    return satisfies_range(PLUGIN_API_VERSION, manifest.api_version)


def load_plugin_class(package_dir: Path, manifest: PluginManifest) -> type[PluginBase]:
    entry = (manifest.entry or "plugin:Plugin").strip()
    if ":" in entry:
        module_name, class_name = entry.split(":", 1)
    else:
        module_name, class_name = entry, "Plugin"
    module_name = module_name.strip() or "plugin"
    class_name = class_name.strip() or "Plugin"

    if (package_dir / "plugin.py").is_file() and module_name in {"plugin", "."}:
        return _load_from_path(package_dir / "plugin.py", class_name, manifest.id)

    pkg_name = f"_bgs_plugin_{manifest.id.replace('-', '_')}"
    if pkg_name in sys.modules:
        module = sys.modules[pkg_name]
    else:
        init_file = package_dir / "__init__.py"
        if init_file.is_file():
            spec = importlib.util.spec_from_file_location(
                pkg_name, init_file, submodule_search_locations=[str(package_dir)]
            )
        else:
            spec = importlib.util.spec_from_file_location(
                f"{pkg_name}.{module_name}",
                package_dir / f"{module_name.replace('.', '/')}.py",
            )
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载插件 {manifest.id}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        if module_name not in {"plugin", "."} and not hasattr(module, class_name):
            module = importlib.import_module(f"{pkg_name}.{module_name}")
    cls = getattr(module, class_name)
    if not isinstance(cls, type) or not issubclass(cls, PluginBase):
        raise TypeError(f"{manifest.id} 入口不是 PluginBase")
    return cls


def _load_from_path(path: Path, class_name: str, plugin_id: str) -> type[PluginBase]:
    mod_name = f"_bgs_plugin_{plugin_id.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载插件 {plugin_id}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    cls = getattr(module, class_name)
    if not isinstance(cls, type) or not issubclass(cls, PluginBase):
        raise TypeError(f"{plugin_id} 入口不是 PluginBase")
    return cls


def community_plugins_allowed() -> bool:
    if os.environ.get("PLUGINS_SAFE_MODE", "").strip() in {"1", "true", "TRUE", "yes"}:
        return False
    try:
        from app.core.config import config_manager, to_bool

        return to_bool(config_manager.get("plugins", "enabled", fallback=True), True)
    except Exception:
        return True


def instantiate(manifest: PluginManifest, package_dir: Path) -> PluginBase:
    cls = load_plugin_class(package_dir, manifest)
    instance = cls()
    instance.manifest = manifest
    return instance

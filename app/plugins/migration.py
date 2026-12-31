"""一次性把旧 INI 插件段迁入插件 DB（幂等）。"""

from __future__ import annotations

from configparser import ConfigParser
from typing import Any

from app.core.config import to_bool
from app.core.logging import logger
from app.plugins.models import PluginOrigin
from app.plugins.store import plugin_store

MIGRATION_NAME = "ini_plugin_sections_v1"

_WEBHOOK_IDS = (
    "builtin-plex",
    "builtin-emby",
    "builtin-jellyfin",
    "builtin-custom",
)

_SECTION_PLUGIN = {
    "feiniu": "builtin-feiniu",
    "fongmi": "builtin-fongmi",
    "trakt": "builtin-trakt",
    "bangumi-data": "builtin-bangumi-data",
    "bangumi-archive": "builtin-bangumi-archive",
    "bangumi-replay": "builtin-bangumi-replay",
    "notify-airing-today": "builtin-airing-today",
    "notify-in-app": "builtin-notify-in-app",
}

_CLEAR_SECTIONS = (
    "feiniu",
    "fongmi",
    "trakt",
    "bangumi-data",
    "bangumi-archive",
    "bangumi-replay",
    "notify-airing-today",
    "notify-in-app",
)


def migrate_ini_plugins_to_db() -> int:
    """把旧 INI 段迁入 plugins 表，成功后再清 INI（两阶段锁）。"""
    from app.core.config import config_manager
    from app.core.database import database_manager

    if database_manager.plugins.migration_applied(MIGRATION_NAME):
        _ensure_webhook_defaults()
        return 0

    parser = config_manager.get_config_parser()
    snapshots = _read_ini_snapshots(parser)
    migrated = _write_db(snapshots, parser)
    _cleanup_ini(snapshots)
    database_manager.plugins.mark_migration(MIGRATION_NAME)
    logger.info(f"插件配置已从 INI 迁入数据库: {migrated} 项")
    return migrated


def _read_ini_snapshots(parser: ConfigParser) -> dict[str, dict[str, Any]]:
    snapshots: dict[str, dict[str, Any]] = {}
    for section, plugin_id in _SECTION_PLUGIN.items():
        if not parser.has_section(section):
            continue
        snapshots[plugin_id] = {
            key: parser.get(section, key, fallback="")
            for key in parser.options(section)
        }
    notify_channels: dict[str, list[dict[str, Any]]] = {
        "builtin-notify-webhook": [],
        "builtin-notify-email": [],
        "builtin-notify-wecom": [],
        "builtin-notify-dingtalk": [],
    }
    prefix_map = {
        "notify-webhook-": "builtin-notify-webhook",
        "notify-email-": "builtin-notify-email",
        "notify-wecom-": "builtin-notify-wecom",
        "notify-dingtalk-": "builtin-notify-dingtalk",
    }
    for section in parser.sections():
        for prefix, plugin_id in prefix_map.items():
            if section.startswith(prefix):
                cfg = {
                    key: parser.get(section, key, fallback="")
                    for key in parser.options(section)
                }
                cfg["_channel_id"] = section
                notify_channels[plugin_id].append(cfg)
    for plugin_id, channels in notify_channels.items():
        if channels:
            snapshots[plugin_id] = {"channels": channels}
    summary_jobs: list[dict[str, Any]] = []
    for section in parser.sections():
        if section.startswith("summary-") and section != "summary":
            cfg = {
                key: parser.get(section, key, fallback="")
                for key in parser.options(section)
            }
            cfg["_job_id"] = section
            summary_jobs.append(cfg)
    if parser.has_section("summary"):
        snapshots.setdefault("builtin-summary", {})
        snapshots["builtin-summary"].update(
            {
                key: parser.get("summary", key, fallback="")
                for key in parser.options("summary")
            }
        )
    if summary_jobs:
        snapshots.setdefault("builtin-summary", {})
        snapshots["builtin-summary"]["jobs"] = summary_jobs
    if parser.has_section("sync"):
        llm_keys = [
            "llm_match_assist",
            "llm_match_cron",
            "llm_match_retention_days",
            "llm_match_max_iterations",
            "llm_match_recovery_timeout_s",
            "llm_match_concurrency",
            "llm_match_thinking_level",
        ]
        llm_cfg = {}
        for key in llm_keys:
            if parser.has_option("sync", key):
                llm_cfg[key] = parser.get("sync", key, fallback="")
        if llm_cfg:
            snapshots["builtin-llm-match"] = llm_cfg
    return snapshots


def _write_db(snapshots: dict[str, dict[str, Any]], parser: ConfigParser) -> int:
    from app.plugins.manager import plugin_manager

    count = 0
    defaults = {
        "builtin-plex": True,
        "builtin-emby": True,
        "builtin-jellyfin": True,
        "builtin-custom": True,
        "builtin-bangumi-data": True,
        "builtin-notify-in-app": True,
        "builtin-bangumi-replay": True,
        "builtin-feiniu": False,
        "builtin-fongmi": False,
        "builtin-trakt": False,
        "builtin-bangumi-archive": False,
        "builtin-llm-match": False,
        "builtin-notify-webhook": False,
        "builtin-notify-email": False,
        "builtin-notify-wecom": False,
        "builtin-notify-dingtalk": False,
        "builtin-summary": False,
        "builtin-airing-today": False,
    }
    enabled_map: dict[str, bool] = dict(defaults)

    feiniu = snapshots.get("builtin-feiniu") or {}
    if feiniu:
        enabled_map["builtin-feiniu"] = to_bool(feiniu.get("enabled"), False)
    fongmi = snapshots.get("builtin-fongmi") or {}
    if fongmi:
        enabled_map["builtin-fongmi"] = to_bool(fongmi.get("enabled"), False)
    data_cfg = snapshots.get("builtin-bangumi-data") or {}
    if data_cfg:
        enabled_map["builtin-bangumi-data"] = to_bool(data_cfg.get("enabled"), True)
    archive = snapshots.get("builtin-bangumi-archive") or {}
    archive_on = to_bool(archive.get("enabled"), False) if archive else False
    enabled_map["builtin-bangumi-archive"] = archive_on
    replay = snapshots.get("builtin-bangumi-replay") or {}
    if replay:
        enabled_map["builtin-bangumi-replay"] = to_bool(replay.get("enabled"), True)
    in_app = snapshots.get("builtin-notify-in-app") or {}
    if in_app:
        enabled_map["builtin-notify-in-app"] = to_bool(
            in_app.get("in_app_notification"), True
        )
    airing = snapshots.get("builtin-airing-today") or {}
    if airing and archive_on and to_bool(airing.get("enabled"), True):
        enabled_map["builtin-airing-today"] = True
    else:
        enabled_map["builtin-airing-today"] = False

    trakt_cfg = snapshots.get("builtin-trakt") or {}
    trakt_on = False
    if trakt_cfg and str(trakt_cfg.get("client_id") or "").strip():
        trakt_on = True
    else:
        try:
            from app.core.database import database_manager

            rows = (
                database_manager.list_trakt_configs()
                if hasattr(database_manager, "list_trakt_configs")
                else []
            )
            trakt_on = bool(rows)
        except Exception:
            trakt_on = False
    enabled_map["builtin-trakt"] = trakt_on

    llm_cfg = snapshots.get("builtin-llm-match") or {}
    enabled_map["builtin-llm-match"] = to_bool(llm_cfg.get("llm_match_assist"), False)

    for plugin_id, channels_key in (
        ("builtin-notify-webhook", "channels"),
        ("builtin-notify-email", "channels"),
        ("builtin-notify-wecom", "channels"),
        ("builtin-notify-dingtalk", "channels"),
    ):
        enabled_map[plugin_id] = bool(
            (snapshots.get(plugin_id) or {}).get(channels_key)
        )
    enabled_map["builtin-summary"] = bool(
        (snapshots.get("builtin-summary") or {}).get("jobs")
    )

    for plugin_id in _WEBHOOK_IDS:
        enabled_map[plugin_id] = True

    manifests = {item.id: item for item in plugin_manager.list_manifests()}
    for plugin_id, enabled in enabled_map.items():
        config = dict(snapshots.get(plugin_id) or {})
        version = ""
        manifest = manifests.get(plugin_id)
        if manifest:
            version = manifest.version
        plugin_store.set_config(
            plugin_id,
            config,
            origin=PluginOrigin.builtin,
            version=version,
            enabled=enabled,
        )
        count += 1
    return count


def _ensure_webhook_defaults() -> None:
    for plugin_id in _WEBHOOK_IDS:
        if plugin_store.get_record(plugin_id) is None:
            plugin_store.set_config(
                plugin_id,
                {},
                origin=PluginOrigin.builtin,
                enabled=True,
            )


def _cleanup_ini(snapshots: dict[str, dict[str, Any]]) -> None:
    from app.core.config import config_manager

    sections_to_remove: list[str] = []
    try:
        parser = config_manager.get_config_parser()
        for section in _CLEAR_SECTIONS:
            if parser.has_section(section):
                sections_to_remove.append(section)
        for section in list(parser.sections()):
            if section.startswith(
                (
                    "notify-webhook-",
                    "notify-email-",
                    "notify-wecom-",
                    "notify-dingtalk-",
                )
            ):
                sections_to_remove.append(section)
            if section.startswith("summary-") or section == "summary":
                sections_to_remove.append(section)
    except Exception as exc:
        logger.warning(f"读取待清理插件 INI 段失败: {exc}")
        return

    confirmed: list[str] = []
    for plugin_id in snapshots:
        if plugin_store.get_record(plugin_id) is not None:
            confirmed.append(plugin_id)
    if not confirmed and not sections_to_remove:
        return
    try:
        with config_manager._lock:
            config = config_manager._get_config_parser_nolock()
            removed: list[str] = []
            for section in sections_to_remove:
                if config.has_section(section):
                    config.remove_section(section)
                    removed.append(section)
            if config.has_section("sync"):
                for key in (
                    "llm_match_assist",
                    "llm_match_cron",
                    "llm_match_retention_days",
                    "llm_match_max_iterations",
                    "llm_match_recovery_timeout_s",
                    "llm_match_concurrency",
                    "llm_match_thinking_level",
                ):
                    if config.has_option("sync", key):
                        config.remove_option("sync", key)
            if removed:
                config_manager._save_config(config)
                logger.info("已清理 INI 中迁移完成的插件段: " + str(removed))
    except Exception as exc:
        logger.warning(f"清理 INI 插件段失败（不影响 DB 迁移）: {exc}")

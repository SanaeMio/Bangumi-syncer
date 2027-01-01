"""旧 INI 段名到插件存储的兼容门面。"""

from __future__ import annotations

import os
from typing import Any

PLUGIN_SECTIONS: dict[str, str] = {
    "feiniu": "builtin-feiniu",
    "fongmi": "builtin-fongmi",
    "trakt": "builtin-trakt",
    "bangumi-data": "builtin-bangumi-data",
    "bangumi_data": "builtin-bangumi-data",
    "bangumi-archive": "builtin-bangumi-archive",
    "bangumi_archive": "builtin-bangumi-archive",
    "bangumi-replay": "builtin-bangumi-replay",
    "bangumi_replay": "builtin-bangumi-replay",
    "notify-airing-today": "builtin-airing-today",
    "notify-in-app": "builtin-notify-in-app",
}

PLUGIN_ENV_OVERRIDES: dict[tuple[str, str], str] = {
    ("feiniu", "db_path"): "FEINIU_DB_PATH",
    ("fongmi", "enabled"): "FONGMI_ENABLED",
    ("fongmi", "devices"): "FONGMI_DEVICES",
    ("fongmi", "subnet"): "FONGMI_SUBNET",
    ("fongmi", "auto_scan"): "FONGMI_AUTO_SCAN",
    ("fongmi", "sync_interval"): "FONGMI_SYNC_INTERVAL",
    ("fongmi", "min_percent"): "FONGMI_MIN_PERCENT",
    ("sync", "llm_match_cron"): "LLM_MATCH_CRON",
}

_CHANNEL_PREFIXES = {
    "notify-webhook-": "builtin-notify-webhook",
    "notify-email-": "builtin-notify-email",
    "notify-wecom-": "builtin-notify-wecom",
    "notify-dingtalk-": "builtin-notify-dingtalk",
}

MISSING = object()

_LLM_KEYS = frozenset(
    {
        "llm_match_assist",
        "llm_match_cron",
        "llm_match_retention_days",
        "llm_match_max_iterations",
        "llm_match_recovery_timeout_s",
        "llm_match_concurrency",
        "llm_match_thinking_level",
    }
)


def resolve_plugin_id(section: str) -> str | None:
    if section in PLUGIN_SECTIONS:
        return PLUGIN_SECTIONS[section]
    for prefix, plugin_id in _CHANNEL_PREFIXES.items():
        if section.startswith(prefix):
            return plugin_id
    if section == "summary" or section.startswith("summary-"):
        return "builtin-summary"
    return None


def _plugin_config(plugin_id: str) -> dict[str, Any]:
    from app.plugins.store import plugin_store

    return dict(plugin_store.get_config(plugin_id) or {})


def _apply_env(section: str, key: str, value: Any) -> Any:
    env_name = PLUGIN_ENV_OVERRIDES.get((section, key)) or PLUGIN_ENV_OVERRIDES.get(
        (section.replace("_", "-"), key)
    )
    if not env_name:
        return value
    env_value = os.environ.get(env_name)
    return env_value if env_value else value


def read_plugin_value(section: str, key: str, fallback: Any = None) -> Any:
    from app.plugins.store import plugin_store

    if section == "sync" and key in _LLM_KEYS:
        if plugin_store.get_record("builtin-llm-match") is None:
            return MISSING
        cfg = _plugin_config("builtin-llm-match")
        if key == "llm_match_assist":
            from app.plugins.manager import plugin_manager

            return plugin_manager.is_enabled("builtin-llm-match")
        if key in cfg and cfg[key] not in (None, ""):
            return _apply_env(section, key, cfg[key])
        return _apply_env(section, key, fallback)
    plugin_id = resolve_plugin_id(section)
    if plugin_id is None:
        return MISSING
    if plugin_store.get_record(plugin_id) is None:
        return MISSING
    from app.plugins.manager import plugin_manager

    if key == "enabled" or (
        plugin_id == "builtin-notify-in-app" and key == "in_app_notification"
    ):
        return plugin_manager.is_enabled(plugin_id)
    cfg = _plugin_config(plugin_id)
    if plugin_id.startswith("builtin-notify-") and plugin_id != "builtin-notify-in-app":
        for channel in cfg.get("channels") or []:
            if channel.get("_channel_id") == section:
                return _apply_env(section, key, channel.get(key, fallback))
        return fallback
    if plugin_id == "builtin-summary" and section.startswith("summary-"):
        for job in cfg.get("jobs") or []:
            if job.get("_job_id") == section:
                return job.get(key, fallback)
        return fallback
    if key in cfg and cfg[key] not in (None, ""):
        return _apply_env(section, key, cfg[key])
    return _apply_env(section, key, fallback)


def read_plugin_section(section: str) -> dict[str, Any] | None:
    from app.plugins.store import plugin_store

    if section == "sync":
        return None
    plugin_id = resolve_plugin_id(section)
    if plugin_id is None:
        return None
    if plugin_store.get_record(plugin_id) is None:
        return None
    from app.plugins.manager import plugin_manager

    cfg = _plugin_config(plugin_id)
    if plugin_id.startswith("builtin-notify-") and plugin_id != "builtin-notify-in-app":
        for channel in cfg.get("channels") or []:
            if channel.get("_channel_id") == section:
                result = dict(channel)
                result.pop("_channel_id", None)
                return result
        return {}
    if plugin_id == "builtin-summary" and section.startswith("summary-"):
        for job in cfg.get("jobs") or []:
            if job.get("_job_id") == section:
                result = dict(job)
                result.pop("_job_id", None)
                return result
        return {}
    result = dict(cfg)
    result["enabled"] = plugin_manager.is_enabled(plugin_id)
    if plugin_id == "builtin-notify-in-app":
        result["in_app_notification"] = result["enabled"]
    for key in list(result):
        result[key] = _apply_env(section, key, result[key])
    return result


def write_plugin_value(section: str, key: str, value: Any) -> bool:
    if section == "sync" and key in _LLM_KEYS:
        from app.plugins.store import plugin_store

        current = _plugin_config("builtin-llm-match")
        current[key] = value
        plugin_store.set_config("builtin-llm-match", current, enabled=None)
        if key == "llm_match_assist":
            from app.core.config import to_bool
            from app.plugins.manager import plugin_manager
            from app.plugins.runtime_sync import run_plugin_coro

            if to_bool(value, False):
                run_plugin_coro(plugin_manager.enable("builtin-llm-match"))
            else:
                run_plugin_coro(plugin_manager.disable("builtin-llm-match"))
        return True
    plugin_id = resolve_plugin_id(section)
    if plugin_id is None:
        return False
    from app.core.logging import logger
    from app.plugins.store import plugin_store

    logger.warning(f"配置段 {section} 已迁至插件中心，请改用插件配置")
    current = _plugin_config(plugin_id)
    if plugin_id.startswith("builtin-notify-") and plugin_id != "builtin-notify-in-app":
        channels = list(current.get("channels") or [])
        found = False
        for channel in channels:
            if channel.get("_channel_id") == section:
                channel[key] = value
                found = True
                break
        if not found:
            channels.append({"_channel_id": section, key: value})
        current["channels"] = channels
        plugin_store.set_config(plugin_id, current, enabled=None)
        return True
    if key == "enabled":
        from app.core.config import to_bool
        from app.plugins.manager import plugin_manager
        from app.plugins.runtime_sync import run_plugin_coro

        if to_bool(value, False):
            run_plugin_coro(plugin_manager.enable(plugin_id))
        else:
            run_plugin_coro(plugin_manager.disable(plugin_id))
        return True
    current[key] = value
    plugin_store.set_config(plugin_id, current, enabled=None)
    return True


def migrated_section_names() -> set[str]:
    names = set(PLUGIN_SECTIONS)
    names.update(_LLM_KEYS)
    return names

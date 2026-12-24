"""ConfigManager.get_fongmi_config 测试。"""

from __future__ import annotations

from app.core.config import ConfigManager


def _config_manager_from_ini(tmp_path, ini_text: str) -> ConfigManager:
    p = tmp_path / "config.ini"
    p.write_text(ini_text, encoding="utf-8")
    cm = ConfigManager.__new__(ConfigManager)
    cm.platform = "Test"
    cm.cwd = tmp_path
    cm.config_paths = {
        "env": None,
        "mounted": tmp_path / "__no_mounted__.ini",
        "dev": tmp_path / "__no_dev__.ini",
        "default": p,
    }
    cm.active_config_path = p
    cm._config_cache = None
    cm._last_modified = 0
    cm._load_config()
    return cm


def test_get_fongmi_config_defaults_when_missing(tmp_path):
    cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
    cfg = cm.get_fongmi_config()
    assert cfg == {
        "enabled": False,
        "devices": "",
        "subnet": "",
        "auto_scan": True,
        "sync_interval": "*/3 * * * *",
        "min_percent": 80,
    }


def test_get_fongmi_config_coerces_strings_and_invalid_values(tmp_path):
    cm = _config_manager_from_ini(
        tmp_path,
        (
            "[fongmi]\n"
            "enabled = YES\n"
            "auto_scan = off\n"
            "min_percent = not-a-number\n"
            "devices =  dev-a,dev-b  \n"
            "subnet =  192.168.1.0/24  \n"
            "sync_interval =   */5 * * * *  \n"
        ),
    )
    cfg = cm.get_fongmi_config()
    assert cfg["enabled"] is True
    assert cfg["auto_scan"] is False
    assert cfg["min_percent"] == 80
    assert cfg["devices"] == "dev-a,dev-b"
    assert cfg["subnet"] == "192.168.1.0/24"
    assert cfg["sync_interval"] == "*/5 * * * *"


def test_get_fongmi_config_handles_non_string_values(monkeypatch, tmp_path):
    cm = _config_manager_from_ini(tmp_path, "[fongmi]\n")
    monkeypatch.setattr(
        cm,
        "get_section",
        lambda section, default=None: {
            "enabled": 1,
            "auto_scan": None,
            "min_percent": 95,
            "devices": None,
            "subnet": None,
            "sync_interval": "   ",
        },
    )
    cfg = cm.get_fongmi_config()
    assert cfg["enabled"] is True
    assert cfg["auto_scan"] is False
    assert cfg["min_percent"] == 95
    assert cfg["devices"] == ""
    assert cfg["subnet"] == ""
    assert cfg["sync_interval"] == ""

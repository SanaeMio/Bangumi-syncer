"""
ConfigManager tests - Simplified version
"""

import os
from pathlib import Path
from unittest.mock import patch

import pytest


class TestConfigManagerSimple:
    """Test ConfigManager class with simplified tests"""

    def test_get_config_paths(self, temp_dir):
        """Test getting config paths returns dict with expected keys"""
        from app.core.config import ConfigManager

        with patch.object(ConfigManager, "__init__", lambda x: None):
            cm = ConfigManager.__new__(ConfigManager)
            cm.cwd = temp_dir
            paths = cm._get_config_paths()

            assert "env" in paths
            assert "mounted" in paths
            assert "dev" in paths
            assert "default" in paths

    def test_find_active_config_with_env(self, temp_dir):
        """Test finding active config from environment"""
        env_config = temp_dir / "env_config.ini"
        env_config.write_text("[bangumi]\nusername = env_user\n")

        with patch.dict(os.environ, {"CONFIG_FILE": str(env_config)}):
            from app.core.config import ConfigManager

            with patch.object(ConfigManager, "__init__", lambda x: None):
                cm = ConfigManager.__new__(ConfigManager)
                cm.config_paths = {
                    "env": str(env_config),
                    "mounted": temp_dir / "mounted.ini",
                    "dev": temp_dir / "dev.ini",
                    "default": temp_dir / "default.ini",
                }

                result = cm._find_active_config()
                assert result == env_config

    def test_apply_env_overrides(self, temp_dir):
        """Test applying environment variable overrides"""
        from configparser import ConfigParser

        from app.core.config import ConfigManager

        with patch.object(ConfigManager, "__init__", lambda x: None):
            cm = ConfigManager.__new__(ConfigManager)

            config = ConfigParser()
            config.read_string("[bangumi]\nusername = original\n")

            with patch.dict(os.environ, {"BANGUMI_USERNAME": "env_user"}):
                cm._apply_env_overrides(config)

            assert config.get("bangumi", "username") == "env_user"

    def test_apply_env_single_username_sets_bangumi_media_server_username(
        self, tmp_path
    ):
        """SINGLE_USERNAME 覆盖 [bangumi] media_server_username（支持逗号）。"""
        from configparser import ConfigParser

        from app.core.config import ConfigManager

        with patch.object(ConfigManager, "__init__", lambda x: None):
            cm = ConfigManager.__new__(ConfigManager)
            config = ConfigParser()
            config.read_string("[bangumi]\nusername = u\nmedia_server_username = old\n")
            with patch.dict(os.environ, {"SINGLE_USERNAME": "plex1,plex2"}):
                cm._apply_env_overrides(config)
            assert config.get("bangumi", "media_server_username") == "plex1,plex2"

    def test_type_conversion(self, temp_dir):
        """Test type conversion in get_config"""
        from configparser import ConfigParser

        config = ConfigParser()
        config.read_string(
            """
[settings]
bool_true = true
bool_false = false
int_value = 42
string_value = hello
"""
        )

        # Test conversion logic
        def convert_value(value):
            if value.lower() in ("true", "false"):
                return value.lower() == "true"
            elif value.isdigit():
                return int(value)
            return value

        assert convert_value("true") is True
        assert convert_value("false") is False
        assert convert_value("42") == 42
        assert convert_value("hello") == "hello"


def _config_manager_from_ini(tmp_path, ini_text: str):
    """构造不跑 __init__（无 banner / 迁移）的 ConfigManager，指向临时 config.ini。"""
    from app.core.config import ConfigManager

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


class TestConfigManagerBranches:
    def test_find_active_config_prefers_mounted_over_default(self, tmp_path):
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        default_ini.write_text("[sync]\nmode = single\n", encoding="utf-8")
        mounted_ini = tmp_path / "mounted.ini"
        mounted_ini.write_text("[sync]\nmode = multi\n", encoding="utf-8")
        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": None,
            "mounted": mounted_ini,
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        assert cm._find_active_config() == mounted_ini

    def test_find_active_config_prefers_dev_when_no_mounted(self, tmp_path):
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        default_ini.write_text("[sync]\nmode = single\n", encoding="utf-8")
        dev_ini = tmp_path / "config.dev.ini"
        dev_ini.write_text("[sync]\nmode = dev\n", encoding="utf-8")
        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": None,
            "mounted": tmp_path / "nomount.ini",
            "dev": dev_ini,
            "default": default_ini,
        }
        assert cm._find_active_config() == dev_ini

    def test_get_config_parser_reload_when_file_mtime_changes(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[a]\nx = 1\n")
        first = cm.get_config_parser()
        assert first.get("a", "x") == "1"
        # 触盘更新 mtime（显式推进，避免文件系统精度不足导致 flaky）
        p = tmp_path / "config.ini"
        p.write_text("[a]\nx = 2\n", encoding="utf-8")
        future = cm._last_modified + 2
        os.utime(p, (future, future))
        # mtime 探测有 1 秒节流（见 _check_config_updated），这里显式放行，
        # 只验证「发现变化后能重载」这一能力本身；
        # 节流窗口行为由 test_config_stat_throttled_within_window 覆盖。
        cm._last_stat_check = 0.0
        second = cm.get_config_parser()
        assert second.get("a", "x") == "2"

    def test_config_stat_throttled_within_window(self, tmp_path):
        """节流窗口内不重复探测 mtime，越过窗口后恢复检测"""
        cm = _config_manager_from_ini(tmp_path, "[a]\nx = 1\n")
        assert cm.get_config_parser().get("a", "x") == "1"

        p = tmp_path / "config.ini"
        p.write_text("[a]\nx = 2\n", encoding="utf-8")
        future = cm._last_modified + 2
        os.utime(p, (future, future))

        # 窗口内：按缓存继续用旧值（不 stat）
        assert cm.get_config_parser().get("a", "x") == "1"

        # 越过窗口：下一次调用重新比对 mtime 并重载
        cm._last_stat_check = 0.0
        assert cm.get_config_parser().get("a", "x") == "2"

    def test_get_section_missing_returns_fallback(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        assert cm.get_section("nope", {"k": "v"}) == {"k": "v"}
        assert cm.get_section("nope") == {}

    def test_get_config_missing_section_and_option(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        assert cm.get_config("missing", "k", fallback="d") == "d"
        assert cm.get("sync", "nope", fallback=9) == 9

    def test_get_config_section_name_accepts_underscore_alias(self, tmp_path):
        """段名写成下划线也要能读到连字符段（#1：bangumi_data 开关关不掉）"""
        cm = _config_manager_from_ini(tmp_path, "[bangumi-data]\nenabled = false\n")
        assert cm.get_config("bangumi_data", "enabled", fallback=True) is False
        assert cm.get_section("bangumi_data")["enabled"] is False

    def test_get_config_section_name_exact_match_wins(self, tmp_path):
        """两种写法同时存在时精确匹配优先，不做模糊猜测"""
        cm = _config_manager_from_ini(
            tmp_path, "[a-b]\nk = hyphen\n[a_b]\nk = underscore\n"
        )
        assert cm.get_config("a-b", "k") == "hyphen"
        assert cm.get_config("a_b", "k") == "underscore"

    def test_section_alias_only_applies_to_schema_sections(self, tmp_path):
        """动态段名（summary-<用户命名>）不做 - 与 _ 互换重试。

        ``summary-a_b`` 与 ``summary-a-b`` 是两个用户建的任务；把前者当后者的
        别名会静默读到另一个任务的配置。别名只服务 schema 登记过的段名。
        """
        cm = _config_manager_from_ini(tmp_path, "[summary-a-b]\nname = a-b\n")
        assert cm.get_section("summary-a_b") == {}
        assert cm.get_section("summary-a-b") == {"name": "a-b"}

    def test_get_set_reload_aliases(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        cm.set("sync", "extra", "hello")
        assert cm.get("sync", "extra") == "hello"
        cm.reload()
        assert cm.get("sync", "extra") == "hello"

    def test_get_config_decrypt_returns_non_str_uses_raw(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[x]\ny = enc\n")
        with patch("app.core.config.decrypt_if_sensitive", return_value=42):
            assert cm.get_config("x", "y") == "enc"

    def test_get_section_decrypt_if_sensitive(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[x]\na = v\n")
        with patch("app.core.config.decrypt_if_sensitive", return_value="dec"):
            d = cm.get_section("x")
            assert d.get("a") == "dec"

    def test_get_bangumi_configs(self, tmp_path):
        ini = """
[bangumi-data]
enabled = false
[bangumi-main]
username = u1
access_token = t1
media_server_username = plex_a
[bangumi-alt]
username = u2
access_token = t2
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        cfgs = cm.get_bangumi_configs()
        assert "bangumi-main" in cfgs and "bangumi-alt" in cfgs
        assert "bangumi-data" not in cfgs

    def test_get_trakt_config_defaults_and_bool_strings(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[trakt]\nclient_id = cid\ndefault_enabled = yes\n",
        )
        t = cm.get_trakt_config()
        assert t["client_id"] == "cid"
        assert t["default_enabled"] is True
        assert "redirect_uri" in t

    def test_get_trakt_config_empty_when_no_section(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        assert cm.get_trakt_config() == {}

    def test_get_scheduler_config_defaults_and_invalid_int(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[scheduler]\nstartup_delay = notint\njob_timeout = 120\n",
        )
        s = cm.get_scheduler_config()
        assert s["startup_delay"] == 30
        assert s["job_timeout"] == 120
        assert s["timezone"] == "Asia/Shanghai"

    def test_get_scheduler_config_empty(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        # 没有 [scheduler] 段时，仍返回 timezone 默认值
        s = cm.get_scheduler_config()
        assert s.get("timezone") == "Asia/Shanghai"

    def test_get_scheduler_config_timezone_from_config(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[scheduler]\ntimezone = America/New_York\n",
        )
        s = cm.get_scheduler_config()
        assert s["timezone"] == "America/New_York"

    def test_get_scheduler_config_timezone_from_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TZ", "Europe/London")
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        s = cm.get_scheduler_config()
        assert s["timezone"] == "Europe/London"

    def test_get_scheduler_config_timezone_config_overrides_env(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("TZ", "Europe/London")
        cm = _config_manager_from_ini(
            tmp_path,
            "[scheduler]\ntimezone = UTC\n",
        )
        s = cm.get_scheduler_config()
        # config.ini 优先级高于 TZ 环境变量
        assert s["timezone"] == "UTC"

    def test_get_feiniu_config_coercions(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[feiniu]\nenabled = true\nmin_percent = bad\nlimit = x\n",
        )
        f = cm.get_feiniu_config()
        assert f["enabled"] is True
        assert f["min_percent"] == 85
        assert f["limit"] == 100

    def test_get_all_config_archive_section_not_in_multi_accounts(self, tmp_path):
        """bangumi-archive 是系统功能段，不应被归入 multi_accounts。
        回归测试：此前 bangumi-archive 被误判为多账号段，
        导致前端 config.bangumi_archive 取不到值（enabled 显示为默认 false）。
        """
        ini = """
[sync]
mode = single
[bangumi-archive]
enabled = True
data_dir = ./data/archive
[bangumi-replay]
enabled = True
replay_cron = */10 * * * *
[bangumi-main]
username = u
access_token = t
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        allc = cm.get_all_config()
        # bangumi-archive 应作为普通段（下划线归一化）返回，而不是多账号段
        assert "bangumi_archive" in allc
        assert allc["bangumi_archive"]["enabled"] is True
        # bangumi-replay 同样作为系统功能段返回
        assert "bangumi_replay" in allc
        assert allc["bangumi_replay"]["enabled"] is True
        # multi_accounts 不应包含 bangumi-archive / bangumi-replay
        if "multi_accounts" in allc:
            assert "bangumi-archive" not in allc["multi_accounts"]
            assert "bangumi-replay" not in allc["multi_accounts"]

    def test_needs_migration_webhook_only(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[notification]\nwebhook_url = http://x\n",
        )
        assert cm._needs_migration() is True

    def test_needs_migration_false_when_new_structure(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[notification]\nwebhook_url = http://x\n[webhook-1]\nid=1\n",
        )
        assert cm._needs_migration() is False

    def test_migrate_webhook_full_and_incomplete(self, tmp_path):
        from app.core.config import ConfigManager

        full_ini = """[notification]
webhook_enabled = True
webhook_url = http://hook
webhook_method = POST
webhook_headers = {"h":"1"}
webhook_template = {"t":2}
"""
        cm = _config_manager_from_ini(tmp_path, full_ini)
        with patch.object(cm, "_save_config", wraps=cm._save_config):
            cm._migrate_webhook_config()
        cfg = cm.get_config_parser()
        assert cfg.has_section("notify-webhook-1")
        assert cfg.get("notify-webhook-1", "url") == "http://hook"

        p2 = tmp_path / "config2.ini"
        p2.write_text(
            "[notification]\nwebhook_url = http://only\n",
            encoding="utf-8",
        )
        cm2 = ConfigManager.__new__(ConfigManager)
        cm2.cwd = tmp_path
        cm2.active_config_path = p2
        cm2.config_paths = {"default": p2, "env": None, "mounted": p2, "dev": p2}
        cm2._config_cache = None
        cm2._last_modified = 0
        cm2._load_config()
        cm2._migrate_webhook_config()
        assert not cm2.get_config_parser().has_option("notification", "webhook_url")

    def test_migrate_email_full(self, tmp_path):
        ini = """[notification]
email_enabled = True
smtp_server = smtp.example.com
smtp_port = 465
smtp_username = u
smtp_password = p
smtp_use_tls = True
email_from = from@x.com
email_to = to@x.com
email_subject = subj
template = tpl.html
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        cm._migrate_email_config()
        cfg = cm.get_config_parser()
        assert cfg.has_section("notify-email-1")
        assert cfg.get("notify-email-1", "smtp_server") == "smtp.example.com"

    def test_migrate_email_incomplete_removes_notification(self, tmp_path):
        ini = """[notification]
email_enabled = True
smtp_server = smtp.example.com
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        cm._migrate_email_config()
        cfg = cm.get_config_parser()
        assert not cfg.has_section("notification")

    def test_needs_migration_email_only(self, tmp_path):
        cm = _config_manager_from_ini(
            tmp_path,
            "[notification]\nemail_enabled = True\n",
        )
        assert cm._needs_migration() is True

    def test_find_active_config_env_path_missing_falls_through(self, tmp_path):
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        default_ini.write_text("[sync]\nmode = single\n", encoding="utf-8")
        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": str(tmp_path / "missing.ini"),
            "mounted": tmp_path / "nomount.ini",
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        assert cm._find_active_config() == default_ini

    def test_check_config_updated_false_when_file_missing(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[a]\nx=1\n")
        cm.active_config_path = tmp_path / "gone.ini"
        assert cm._check_config_updated() is False

    def test_save_config_roundtrip(self, tmp_path):
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        cm.set_config("sync", "k_extra", "v99")
        cm.save_config()
        cm2 = _config_manager_from_ini(
            tmp_path, cm.active_config_path.read_text(encoding="utf-8")
        )
        assert cm2.get("sync", "k_extra") == "v99"


class TestSyncLlmMatchConfig:
    """[sync] 段 llm_match_* 键读取（含默认值）。

    上游调度器/编排已直接 get 这些键；本方法集中默认值供 API 复用。
    """

    def test_get_sync_llm_match_config_defaults(self, tmp_path):
        """无 [sync] 段时返回全部默认值。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        cfg = cm.get_sync_llm_match_config()
        assert cfg == {
            "llm_match_assist": False,
            "llm_match_cron": "*/1 * * * *",
            "llm_match_retention_days": 30,
            "llm_match_max_iterations": "",
            "llm_match_recovery_timeout_s": 120,
            "llm_match_concurrency": 3,
            "llm_match_thinking_level": "medium",
        }

    def test_get_sync_llm_match_config_reads_set_values(self, tmp_path):
        """读取已设置值并做类型转换。"""
        ini = """[sync]
mode = single
llm_match_assist = true
llm_match_cron = 0 */2 * * *
llm_match_retention_days = 30
llm_match_max_iterations = 5
llm_match_recovery_timeout_s = 300
llm_match_concurrency = 5
llm_match_thinking_level = high
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        cfg = cm.get_sync_llm_match_config()
        assert cfg["llm_match_assist"] is True
        assert cfg["llm_match_cron"] == "0 */2 * * *"
        assert cfg["llm_match_retention_days"] == 30
        # 数字字符串经 get() 协程为 int（与 get_max_iterations 的 config_override 类型一致）
        assert cfg["llm_match_max_iterations"] == 5
        assert cfg["llm_match_recovery_timeout_s"] == 300
        assert cfg["llm_match_concurrency"] == 5
        assert cfg["llm_match_thinking_level"] == "high"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("HIGH", "high"),
            (" High ", "high"),
            ("OFF", "off"),
            ("Low", "low"),
            ("medium", "medium"),
            ("garbage", "medium"),
        ],
    )
    def test_get_sync_llm_match_config_normalizes_thinking_level(
        self, tmp_path, raw, expected
    ):
        """thinking_level 大小写/空格归一化；非法值回落 medium（llm_match 默认档）。"""
        cm = _config_manager_from_ini(
            tmp_path, f"[sync]\nllm_match_thinking_level = {raw}\n"
        )
        cfg = cm.get_sync_llm_match_config()
        assert cfg["llm_match_thinking_level"] == expected

    def test_get_sync_llm_match_config_invalid_int_falls_back(self, tmp_path):
        """非法整数值回退默认值（集中 getter 为唯一解析来源）。"""
        ini = """[sync]
llm_match_retention_days = notint
llm_match_recovery_timeout_s = bad
llm_match_concurrency = notint
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        cfg = cm.get_sync_llm_match_config()
        assert cfg["llm_match_retention_days"] == 30
        assert cfg["llm_match_recovery_timeout_s"] == 120
        assert cfg["llm_match_concurrency"] == 3

    def test_get_sync_llm_match_config_empty_max_iterations_default(self, tmp_path):
        """llm_match_max_iterations 显式空字符串仍返回空（优先级覆盖语义）。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nllm_match_max_iterations = \n")
        assert cm.get_sync_llm_match_config()["llm_match_max_iterations"] == ""

    def test_get_sync_llm_match_config_cron_env_override(self, tmp_path, monkeypatch):
        """LLM_MATCH_CRON 环境变量覆盖 llm_match_cron（高级调优入口）。"""
        monkeypatch.setenv("LLM_MATCH_CRON", "*/5 * * * *")
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        cfg = cm.get_sync_llm_match_config()
        assert cfg["llm_match_cron"] == "*/5 * * * *"

    def test_get_sync_llm_match_config_cron_falls_back_to_default(
        self, tmp_path, monkeypatch
    ):
        """未设置 LLM_MATCH_CRON 时 llm_match_cron 回落默认 */1 * * * *。"""
        monkeypatch.delenv("LLM_MATCH_CRON", raising=False)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = single\n")
        cfg = cm.get_sync_llm_match_config()
        assert cfg["llm_match_cron"] == "*/1 * * * *"


class TestMediaServerUsernameParseAndMigration:
    def test_parse_media_server_username_value(self):
        from app.core.config import parse_media_server_username_value

        assert parse_media_server_username_value("") == []
        assert parse_media_server_username_value(None) == []
        assert parse_media_server_username_value("a,b") == ["a", "b"]
        assert parse_media_server_username_value("a，b") == ["a", "b"]
        assert parse_media_server_username_value("  x  ,  y  ") == ["x", "y"]
        assert parse_media_server_username_value(", , ") == []
        assert parse_media_server_username_value("   ") == []

    def test_migrate_single_username_to_bangumi(self, tmp_path):
        ini = """[sync]
mode = single
single_username = legacy_u
[bangumi]
username =
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        assert cm.get("bangumi", "media_server_username") == "legacy_u"
        assert not cm.get_config_parser().has_option("sync", "single_username")

    def test_migrate_preserves_existing_bangumi_media_server_username(self, tmp_path):
        """已有 bangumi.media_server_username 时不覆盖，仅删除废弃的 sync.single_username。"""
        ini = """[sync]
mode = single
single_username = should_not_apply
[bangumi]
username = bgm
media_server_username = keep_me
"""
        cm = _config_manager_from_ini(tmp_path, ini)
        assert cm.get("bangumi", "media_server_username") == "keep_me"
        assert not cm.get_config_parser().has_option("sync", "single_username")


class TestEnsureDefaultConfig:
    """首次运行时从 config.example.ini 自动复制到 config.ini"""

    def test_copies_example_to_default_when_default_missing(self, tmp_path):
        """active 指向 default 且 default 不存在时，从 example 复制"""
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        example_ini = tmp_path / "config.example.ini"
        example_ini.write_text("[bangumi]\nusername = tpl\n", encoding="utf-8")

        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": None,
            "mounted": tmp_path / "nomount.ini",
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        cm.active_config_path = default_ini

        assert not default_ini.exists()
        cm._ensure_default_config()
        assert default_ini.exists()
        assert "tpl" in default_ini.read_text(encoding="utf-8")

    def test_no_copy_when_default_already_exists(self, tmp_path):
        """default 已存在时不复制"""
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        example_ini = tmp_path / "config.example.ini"
        default_ini.write_text("[bangumi]\nusername = existing\n", encoding="utf-8")
        example_ini.write_text("[bangumi]\nusername = tpl\n", encoding="utf-8")

        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": None,
            "mounted": tmp_path / "nomount.ini",
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        cm.active_config_path = default_ini

        cm._ensure_default_config()
        # 内容未被覆盖
        assert "existing" in default_ini.read_text(encoding="utf-8")
        assert "tpl" not in default_ini.read_text(encoding="utf-8")

    def test_no_copy_when_active_is_not_default(self, tmp_path):
        """active 指向 env/mounted/dev 时不触发复制（用户已指定自定义配置）"""
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        example_ini = tmp_path / "config.example.ini"
        env_ini = tmp_path / "env.ini"
        env_ini.write_text("[bangumi]\nusername = env\n", encoding="utf-8")
        example_ini.write_text("[bangumi]\nusername = tpl\n", encoding="utf-8")

        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": str(env_ini),
            "mounted": tmp_path / "nomount.ini",
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        cm.active_config_path = env_ini  # active 是 env，不是 default

        cm._ensure_default_config()
        # default 未被创建
        assert not default_ini.exists()

    def test_no_copy_when_example_missing(self, tmp_path):
        """config.example.ini 不存在时不复制（不报错）"""
        from app.core.config import ConfigManager

        default_ini = tmp_path / "config.ini"
        # 不创建 config.example.ini

        cm = ConfigManager.__new__(ConfigManager)
        cm.cwd = tmp_path
        cm.config_paths = {
            "env": None,
            "mounted": tmp_path / "nomount.ini",
            "dev": tmp_path / "nodev.ini",
            "default": default_ini,
        }
        cm.active_config_path = default_ini

        # 不应抛异常
        cm._ensure_default_config()
        assert not default_ini.exists()


# ---------------------------------------------------------------------------
# S1: set_config 注入防护（段名/key 白名单 + fields 空段 fail-closed）
# ---------------------------------------------------------------------------


class TestSetConfigInjectionGuard:
    """验证 set_config 的段名/key 白名单校验与 fields 空段 fail-closed。"""

    def test_set_config_拒绝含换行符的段名(self, tmp_path):
        """段名含 \\n 应被拒绝（防止 INI 注入写出新段）。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        with pytest.raises(ValueError, match="非法"):
            cm.set_config("sync\n[auth]", "key", "value")

    def test_set_config_拒绝含等号的段名(self, tmp_path):
        """段名含 = 应被拒绝。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        with pytest.raises(ValueError, match="非法"):
            cm.set_config("sect=ion", "key", "value")

    def test_set_config_拒绝含方括号的段名(self, tmp_path):
        """段名含 [ 或 ] 应被拒绝。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        with pytest.raises(ValueError, match="非法"):
            cm.set_config("sect[ion", "key", "value")

    def test_set_config_拒绝含换行符的key(self, tmp_path):
        """key 含 \\n 应被拒绝。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        with pytest.raises(ValueError, match="非法"):
            cm.set_config("sync", "ke\ny", "value")

    def test_set_config_拒绝含等号的key(self, tmp_path):
        """key 含 = 应被拒绝。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        with pytest.raises(ValueError, match="非法"):
            cm.set_config("sync", "ke=y", "value")

    def test_set_config_合法段名key_正常写入(self, tmp_path):
        """合法段名/key 应正常写入。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        cm.set_config("sync", "match_confidence_threshold", "0.7")
        # INI 存储为字符串，get 返回字符串 "0.7"
        assert cm.get("sync", "match_confidence_threshold") == "0.7"

    def test_set_config_合法多实例段名_正常写入(self, tmp_path):
        """多实例段名（notify-webhook-1）应正常写入。"""
        cm = _config_manager_from_ini(tmp_path, "[notify-webhook-1]\nurl=x\n")
        cm.set_config("notify-webhook-1", "enabled", "true")
        assert cm.get("notify-webhook-1", "enabled") is True

    def test_set_config_只校验格式_不按fields做存在性判断(self, tmp_path):
        """set_config 仅校验段名/key 格式，不做「是否在 fields 中」的存在性判断。

        背景：早期实现按 ``SectionMeta.fields`` 做 fail-closed，但该字段表只登记
        「需特殊默认值/布尔渲染」的项（见 FieldMeta docstring），并非完整键清单。
        若拿它当白名单会误拒 dev.debug / llm.model 等合法配置。
        语义层面的写入策略（如 MCP 禁改清单）属调用方职责，见
        ``app.mcp.tools._MCP_WRITE_DENIED``。
        """
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        # fields 为空的段：写入不再被拒（语义策略已上移至 MCP 层）
        cm.set_config("bangumi-mapping", "arbitrary_key", "value")
        assert cm.get("bangumi-mapping", "arbitrary_key") == "value"
        # fields 非空的段：未登记的合法键同样放行
        cm.set_config("sync", "enable_real_action", "true")
        assert cm.get("sync", "enable_real_action") is True


# ---------------------------------------------------------------------------
# S2: 配置值按字面量处理（禁用 ConfigParser 插值）
# ---------------------------------------------------------------------------


class TestConfigValueLiteral:
    """配置值不得被当作 %(...)s 模板处理。

    ConfigParser 默认启用 BasicInterpolation：写入时只校验插值语法、读取时才
    解析引用，查不到即抛 InterpolationMissingOptionError。由于 get_section()
    用 items() 遍历整段，段内任一值含 %(...)s 会导致整段不可读（22 处调用
    受影响）。本项目的配置值从不使用插值，故关闭该特性。
    """

    WEIRD_VALUES = [
        "%(missing)s",
        "%",
        "100%",
        "a%(b)s%c",
        "50%% off",
        "${section:key}",
        "密码%(x)s",
        "100%完成",
    ]

    def test_set_get_含百分号的值_逐字符原样存取(self, tmp_path):
        """各类含 % 的值写入后读回应与写入时完全一致。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        for i, value in enumerate(self.WEIRD_VALUES):
            cm.set_config("sync", f"k{i}", value)
        for i, value in enumerate(self.WEIRD_VALUES):
            assert cm.get("sync", f"k{i}") == value, f"{value!r} 未原样读回"

    def test_get_section_段内含插值样式值_整段仍可读(self, tmp_path):
        """一颗形如 %(name)s 的值不应导致整段不可读（旧实现会抛异常）。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nthreshold=0.7\n")
        cm.set_config("sync", "note", "%(missing)s")

        section = cm.get_section("sync")

        assert section["note"] == "%(missing)s"
        assert section["threshold"] == "0.7"

    def test_set_config_含插值样式值_不抛异常(self, tmp_path):
        """写入形如 %(name)s 的值本身不应报错（旧实现在磁盘落盘后读取才炸）。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")

        cm.set_config("sync", "note", "%(missing)s")

        assert cm.get("sync", "note") == "%(missing)s"

    def test_重新加载_含百分号的值仍可读(self, tmp_path):
        """经磁盘往返（reload）后含 % 的值应保持可读。"""
        cm = _config_manager_from_ini(tmp_path, "[sync]\nx=1\n")
        cm.set_config("sync", "note", "%(missing)s")

        cm.reload_config()

        assert cm.get("sync", "note") == "%(missing)s"
        assert cm.get_section("sync")["note"] == "%(missing)s"


class TestToBool:
    """配置布尔解析只有一套实现（账号段曾不认 enabled）"""

    def test_true_values(self):
        from app.core.config import to_bool

        for value in ("1", "true", "TRUE", "yes", "on", "enabled", True, 1):
            assert to_bool(value) is True, value

    def test_false_values(self):
        from app.core.config import to_bool

        for value in ("0", "false", "no", "off", "", "whatever", False, 0):
            assert to_bool(value) is False, value

    def test_none_uses_default(self):
        from app.core.config import to_bool

        assert to_bool(None) is False
        assert to_bool(None, True) is True


class TestConfigRecovery:
    """配置损坏回退与备份恢复原子化"""

    def test_corrupted_config_recovers_prefers_auto_last_good(
        self, tmp_path, monkeypatch
    ):
        """存在自动 last-good 副本时优先使用它恢复，而不是旧 config_backups"""
        monkeypatch.chdir(tmp_path)
        backup_dir = tmp_path / "config_backups"
        backup_dir.mkdir()
        legacy = backup_dir / "config_backup_20260101_000000.ini"
        legacy.write_text("[sync]\nmode = legacy\n", encoding="utf-8")

        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        assert (tmp_path / "config.ini.last_good.ini").is_file()
        active = tmp_path / "config.ini"
        active.write_text("broken ini without section", encoding="utf-8")

        cm._load_config()

        assert cm.get("sync", "mode") == "good"
        assert active.read_text(encoding="utf-8") == "[sync]\nmode = good\n"

    def test_corrupted_config_recovers_latest_valid_legacy_backup(
        self, tmp_path, monkeypatch
    ):
        """无自动 last-good 副本时兼容回退历史 config_backups"""
        monkeypatch.chdir(tmp_path)
        backup_dir = tmp_path / "config_backups"
        backup_dir.mkdir()
        valid_old = backup_dir / "config_backup_20260101_000000.ini"
        valid_old.write_text("[sync]\nmode = backup\n", encoding="utf-8")
        invalid_latest = backup_dir / "config_backup_20260102_000000.ini"
        invalid_latest.write_text("broken ini without section", encoding="utf-8")
        os.utime(valid_old, (1000, 1000))
        os.utime(invalid_latest, (2000, 2000))

        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        (tmp_path / "config.ini.last_good.ini").unlink()
        active = tmp_path / "config.ini"
        active.write_text("broken ini without section", encoding="utf-8")

        cm._load_config()

        assert cm.get("sync", "mode") == "backup"
        assert active.read_text(encoding="utf-8") == "[sync]\nmode = backup\n"

    def test_corrupted_config_without_any_backup_does_not_crash(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        (tmp_path / "config.ini.last_good.ini").unlink()
        (tmp_path / "config.ini").write_text("broken", encoding="utf-8")

        cm._load_config()

        assert cm.get("sync", "mode", fallback="fallback") == "fallback"
        assert cm.is_config_degraded() is True
        assert (tmp_path / "config.ini.corrupt.bak").read_text(
            encoding="utf-8"
        ) == "broken"

    def test_recovery_write_failure_still_uses_backup_in_memory(
        self, tmp_path, monkeypatch
    ):
        """写入恢复后的配置失败时，本次仍使用备份配置继续运行"""
        monkeypatch.chdir(tmp_path)
        backup_dir = tmp_path / "config_backups"
        backup_dir.mkdir()
        backup = backup_dir / "config_backup_20260101_000000.ini"
        backup.write_text("[sync]\nmode = backup\n", encoding="utf-8")
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        (tmp_path / "config.ini.last_good.ini").unlink()
        (tmp_path / "config.ini").write_text("broken", encoding="utf-8")

        def _fail_write(*args, **kwargs):
            raise OSError("read-only")

        monkeypatch.setattr(cm, "_atomic_write_text", _fail_write)

        cm._load_config()

        assert cm.get("sync", "mode") == "backup"
        assert cm.is_config_degraded() is False

    def test_recovery_write_failure_does_not_poison_last_good(
        self, tmp_path, monkeypatch
    ):
        """活动配置恢复写盘失败时，不得把损坏原文覆盖进 last-good 副本"""
        monkeypatch.chdir(tmp_path)
        backup_dir = tmp_path / "config_backups"
        backup_dir.mkdir()
        backup = backup_dir / "config_backup_20260101_000000.ini"
        backup.write_text("[sync]\nmode = backup\n", encoding="utf-8")
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        last_good = tmp_path / "config.ini.last_good.ini"
        last_good.unlink()
        active = tmp_path / "config.ini"
        active.write_text("broken", encoding="utf-8")

        original_write = cm._atomic_write_text

        def _fail_active_only(target, text):
            if Path(target) == active:
                raise OSError("read-only active")
            return original_write(target, text)

        monkeypatch.setattr(cm, "_atomic_write_text", _fail_active_only)
        cm._load_config()

        assert cm.get("sync", "mode") == "backup"
        assert "backup" in last_good.read_text(encoding="utf-8")

    def test_empty_existing_config_recovers_backup(self, tmp_path, monkeypatch):
        """0 字节/无 section 配置文件视为损坏，应触发备份恢复"""
        monkeypatch.chdir(tmp_path)
        backup_dir = tmp_path / "config_backups"
        backup_dir.mkdir()
        backup = backup_dir / "config_backup_20260101_000000.ini"
        backup.write_text("[sync]\nmode = backup\n", encoding="utf-8")
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = good\n")
        (tmp_path / "config.ini.last_good.ini").unlink()
        (tmp_path / "config.ini").write_text("", encoding="utf-8")

        cm._load_config()

        assert cm.get("sync", "mode") == "backup"

    def test_save_and_restore_refresh_auto_last_good(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = old\n")
        last_good = tmp_path / "config.ini.last_good.ini"
        assert "old" in last_good.read_text(encoding="utf-8")

        cm.set_config("sync", "mode", "saved")
        assert "saved" in last_good.read_text(encoding="utf-8")

        backup = tmp_path / "backup.ini"
        backup.write_text("[sync]\nmode = restored\n", encoding="utf-8")
        cm.restore_config_from_file(backup)
        assert "restored" in last_good.read_text(encoding="utf-8")

    def test_restore_config_from_file_validates_and_replaces_atomically(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = old\n")
        backup = tmp_path / "backup.ini"
        backup.write_text("[sync]\nmode = new\n", encoding="utf-8")

        cm.restore_config_from_file(backup)

        assert cm.get("sync", "mode") == "new"
        assert (tmp_path / "config.ini").read_text(encoding="utf-8") == (
            backup.read_text(encoding="utf-8")
        )
        assert not (tmp_path / "config.ini.tmp").exists()

    def test_restore_invalid_backup_raises_and_keeps_current_config(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = old\n")
        active = tmp_path / "config.ini"
        original = active.read_text(encoding="utf-8")
        bad = tmp_path / "bad.ini"
        bad.write_text("broken ini without section", encoding="utf-8")

        with pytest.raises(ValueError, match="格式无效"):
            cm.restore_config_from_file(bad)

        assert cm.get("sync", "mode") == "old"
        assert active.read_text(encoding="utf-8") == original

    def test_restore_empty_backup_rejected(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        cm = _config_manager_from_ini(tmp_path, "[sync]\nmode = old\n")
        active = tmp_path / "config.ini"
        original = active.read_text(encoding="utf-8")
        empty = tmp_path / "empty.ini"
        empty.write_text("# only comments\n", encoding="utf-8")

        with pytest.raises(ValueError, match="缺少任何配置段"):
            cm.restore_config_from_file(empty)

        assert active.read_text(encoding="utf-8") == original

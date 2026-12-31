"""INI → 插件 DB 迁移：幂等，成功后清旧段。"""

from __future__ import annotations

from app.core.config import config_manager
from app.plugins.migration import MIGRATION_NAME, migrate_ini_plugins_to_db
from app.plugins.store import plugin_store


def test_migrates_feiniu_and_clears_ini():
    with config_manager._lock:
        parser = config_manager._get_config_parser_nolock()
        if not parser.has_section("feiniu"):
            parser.add_section("feiniu")
        parser.set("feiniu", "enabled", "true")
        parser.set("feiniu", "db_path", "/tmp/trimmedia.db")
        parser.set("feiniu", "min_percent", "90")
        config_manager._save_config(parser)

    from app.core.database import database_manager

    if database_manager.plugins.migration_applied(MIGRATION_NAME):

        def _reset(conn):
            conn.execute(
                "DELETE FROM plugin_migrations WHERE name = ?", (MIGRATION_NAME,)
            )

        database_manager.plugins._run_write(_reset, error_msg="重置迁移标记失败")

    migrated = migrate_ini_plugins_to_db()
    assert migrated >= 1
    record = plugin_store.get_record("builtin-feiniu")
    assert record is not None
    assert record.enabled is True
    assert record.config.get("db_path") == "/tmp/trimmedia.db"
    parser = config_manager.get_config_parser()
    assert not parser.has_section("feiniu")
    assert migrate_ini_plugins_to_db() == 0


def test_webhooks_default_on_even_without_ini():
    from app.core.database import database_manager

    if database_manager.plugins.migration_applied(MIGRATION_NAME):
        migrate_ini_plugins_to_db()
    else:
        migrate_ini_plugins_to_db()
    for plugin_id in (
        "builtin-plex",
        "builtin-emby",
        "builtin-jellyfin",
        "builtin-custom",
    ):
        record = plugin_store.get_record(plugin_id)
        assert record is not None
        assert record.enabled is True

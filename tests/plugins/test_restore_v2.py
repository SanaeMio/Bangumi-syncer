"""还原点 v2 允许 plugins/ 前缀成员。"""

from app.services.restore_point_service import (
    RESTORE_POINT_FORMAT_VERSION,
    _member_allowed,
)


def test_format_version_is_two():
    assert RESTORE_POINT_FORMAT_VERSION == 2


def test_plugin_prefix_members_allowed():
    assert _member_allowed("plugins/manifest.json")
    assert _member_allowed("plugins/packages/demo-plugin.zip")
    assert not _member_allowed("etc/passwd")
    assert _member_allowed("config/config.ini")

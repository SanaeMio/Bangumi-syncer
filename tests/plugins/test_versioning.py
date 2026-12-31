from app.plugins.sdk import PLUGIN_API_VERSION
from app.plugins.versioning import satisfies_range


def test_default_range_accepts_current_api():
    assert satisfies_range(PLUGIN_API_VERSION, ">=1.0,<2.0")
    assert not satisfies_range("2.0.0", ">=1.0,<2.0")
    assert satisfies_range("1.5.0", ">=1.0,<2.0")

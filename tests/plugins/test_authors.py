"""插件多作者清单与展示文案。"""

from app.plugins.loader import discover_builtin
from app.plugins.models import PluginManifest, format_author_label


def test_format_author_label_compact():
    assert format_author_label([]) == ""
    assert format_author_label(["SanaeMio"]) == "SanaeMio"
    assert format_author_label(["SanaeMio", "LFlops"]) == "SanaeMio、LFlops"
    assert (
        format_author_label(["SanaeMio", "LFlops", "wan0ge"])
        == "SanaeMio、LFlops 等1人"
    )
    assert format_author_label(["A", "B", "C", "D"]) == "A、B 等2人"


def test_manifest_accepts_author_string_and_list():
    as_str = PluginManifest(
        id="demo-plugin",
        name="Demo",
        version="1.0.0",
        category="utility",
        authors="SanaeMio、LFlops",
        api_version=">=1.0,<2.0",
        config_version=1,
    )
    assert as_str.authors == ["SanaeMio", "LFlops"]
    assert as_str.author == "SanaeMio"
    assert as_str.author_label == "SanaeMio、LFlops"

    legacy = PluginManifest(
        id="demo-plugin",
        name="Demo",
        version="1.0.0",
        category="utility",
        author="jacksen168sub",
        api_version=">=1.0,<2.0",
        config_version=1,
    )
    assert legacy.authors == ["jacksen168sub"]


def test_builtin_coauthors():
    by_id = {manifest.id: manifest.authors for manifest, _path in discover_builtin()}
    assert by_id["builtin-trakt"] == ["SanaeMio", "LFlops", "wan0ge", "kasuha07"]
    assert by_id["builtin-fongmi"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-bangumi-archive"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-bangumi-replay"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-airing-today"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-notify-dingtalk"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-notify-wecom"] == ["SanaeMio", "musnow"]
    assert by_id["builtin-llm-match"] == ["SanaeMio", "LFlops"]
    assert by_id["builtin-summary"] == ["SanaeMio", "LFlops"]
    assert by_id["builtin-notify-webhook"] == ["SanaeMio", "jacksen168sub"]
    assert by_id["builtin-notify-email"] == ["SanaeMio", "jacksen168sub"]
    assert by_id["builtin-plex"] == ["SanaeMio"]

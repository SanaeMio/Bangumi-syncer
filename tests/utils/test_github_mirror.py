"""GitHub 自定义镜像配置解析与候选地址测试。"""

from __future__ import annotations

from unittest.mock import patch

from app.utils import github_mirror


def _patch_cfg(values: dict):
    def fake_get(section, key, fallback=None):
        if (section, key) in values:
            return values[(section, key)]
        return fallback

    return patch.object(github_mirror.config_manager, "get", side_effect=fake_get)


class TestMirrorConfig:
    def test_default_empty_and_disabled(self):
        with _patch_cfg({}):
            assert github_mirror.get_github_mirror() is None
            assert github_mirror.get_github_mirror_use_proxy() is False

    def test_mirror_trim_and_trailing_slash(self):
        with _patch_cfg({("dev", "github_mirror"): " https://gh-proxy.com "}):
            assert github_mirror.get_github_mirror() == "https://gh-proxy.com/"
        with _patch_cfg({("dev", "github_mirror"): "http://mirror.local/gh/"}):
            assert github_mirror.get_github_mirror() == "http://mirror.local/gh/"

    def test_mirror_invalid_scheme_ignored(self):
        for raw in ("gh-proxy.com", "ftp://mirror", "javascript:alert(1)", "   "):
            with _patch_cfg({("dev", "github_mirror"): raw}):
                assert github_mirror.get_github_mirror() is None

    def test_use_proxy_bool_strings(self):
        for raw, expected in (
            (True, True),
            ("true", True),
            ("1", True),
            ("on", True),
            (False, False),
            ("false", False),
            ("0", False),
            ("", False),
            (None, False),
            ("unknown", False),
        ):
            with _patch_cfg({("dev", "github_mirror_use_proxy"): raw}):
                assert github_mirror.get_github_mirror_use_proxy() is expected


class TestMirrorCandidates:
    def test_no_mirror_returns_official_only(self):
        url = "https://github.com/SanaeMio/Bangumi-syncer/releases.atom"
        with _patch_cfg({}):
            assert github_mirror.github_url_candidates(url) == [url]

    def test_mirror_prefixes_github_hosts(self):
        mirror = "https://gh-proxy.com/"
        for url in (
            "https://github.com/SanaeMio/Bangumi-syncer/releases.atom",
            "https://api.github.com/repos/SanaeMio/Bangumi-syncer/releases/latest",
            "https://raw.githubusercontent.com/SanaeMio/Bangumi-syncer/main/a.json",
            "https://release-assets.githubusercontent.com/path/file.zip",
        ):
            with _patch_cfg({("dev", "github_mirror"): mirror}):
                assert github_mirror.github_url_candidates(url) == [
                    f"{mirror}{url}",
                    url,
                ]

    def test_non_github_url_not_prefixed(self):
        url = "https://fastly.jsdelivr.net/gh/SanaeMio/Bangumi-syncer@main/a.json"
        with _patch_cfg({("dev", "github_mirror"): "https://gh-proxy.com/"}):
            assert github_mirror.github_url_candidates(url) == [url]
            assert github_mirror.is_github_mirror_url(url) is False

    def test_mirror_url_detection(self):
        mirror = "https://gh-proxy.com/"
        official = "https://github.com/a/b"
        with _patch_cfg({("dev", "github_mirror"): mirror}):
            assert github_mirror.is_github_mirror_url(f"{mirror}{official}") is True
            assert github_mirror.is_github_mirror_url(official) is False


class TestProxyPolicy:
    def test_mirror_default_direct(self):
        mirror_url = "https://gh-proxy.com/https://github.com/a/b"
        with _patch_cfg({("dev", "github_mirror"): "https://gh-proxy.com/"}):
            assert github_mirror.github_proxy_for_url(mirror_url, "http://p") is None
            assert (
                github_mirror.github_proxy_for_url("https://github.com/a/b", "http://p")
                == "http://p"
            )

    def test_mirror_proxy_enabled(self):
        mirror_url = "https://gh-proxy.com/https://github.com/a/b"
        with _patch_cfg(
            {
                ("dev", "github_mirror"): "https://gh-proxy.com/",
                ("dev", "github_mirror_use_proxy"): "True",
            }
        ):
            assert (
                github_mirror.github_proxy_for_url(mirror_url, "http://p") == "http://p"
            )

    def test_http_kwargs_for_url(self):
        mirror_url = "https://gh-proxy.com/https://github.com/a/b"
        official_url = "https://github.com/a/b"
        values = {
            ("dev", "github_mirror"): "https://gh-proxy.com/",
            ("dev", "script_proxy"): "http://p",
            ("dev", "ssl_verify"): False,
        }
        with _patch_cfg(values):
            mirror_kw = github_mirror.github_http_kwargs_for_url(mirror_url)
            official_kw = github_mirror.github_http_kwargs_for_url(official_url)
        assert "proxy" not in mirror_kw
        assert mirror_kw["verify"] is False
        assert official_kw["proxy"] == "http://p"
        assert official_kw["verify"] is False

        values[("dev", "github_mirror_use_proxy")] = True
        with _patch_cfg(values):
            mirror_kw = github_mirror.github_http_kwargs_for_url(mirror_url)
        assert mirror_kw["proxy"] == "http://p"

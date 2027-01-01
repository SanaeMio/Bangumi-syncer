"""插件 README / CHANGELOG 读取、路径守卫与 Markdown 清洗。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, plugins as plugins_api
from app.plugins.docs import (
    README_NAMES,
    docs_from_github,
    docs_from_package,
    docs_from_source_spec,
)
from app.plugins.loader import discover_builtin
from app.plugins.manager import plugin_manager
from app.plugins.models import PluginOrigin
from app.plugins.policy import resolve_plugin_doc


def setup_function() -> None:
    from app.plugins import docs as plugin_docs

    plugin_docs._cache.clear()


def test_resolve_plugin_doc_reads_root_readme(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "README.md").write_text("# 说明\n", encoding="utf-8")
    found = resolve_plugin_doc(pkg, README_NAMES)
    assert found is not None
    assert found.name == "README.md"


def test_resolve_plugin_doc_rejects_path_escape(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (tmp_path / "secret.md").write_text("nope", encoding="utf-8")
    assert resolve_plugin_doc(pkg, ("../secret.md",)) is None
    assert resolve_plugin_doc(pkg, ("..\\secret.md",)) is None


def test_docs_from_package_sanitizes_readme_and_changelog(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "README.md").write_text(
        "# Hi\n\n<script>alert(1)</script>\n[x](javascript:alert(1))\n",
        encoding="utf-8",
    )
    (pkg / "CHANGELOG.md").write_text("## 1.0.0\n\n- 初版\n", encoding="utf-8")
    out = docs_from_package(pkg, origin=PluginOrigin.community)
    assert "<script>" not in out["readme_html"]
    assert "javascript:" not in out["readme_html"]
    assert "Hi" in out["readme_html"]
    assert "1.0.0" in out["changelog_html"]
    assert "初版" in out["changelog_html"]


def test_builtin_without_changelog_points_to_host_releases(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    out = docs_from_package(pkg, origin=PluginOrigin.builtin)
    assert out["readme_html"] == ""
    assert "README" in out["readme_hint"]
    assert "主程序" in out["changelog_hint"]
    assert out["changelog_link"]["href"].endswith("/releases")


def test_docs_from_github_uses_releases_when_no_changelog(monkeypatch):
    def fake_get(url: str, *, timeout: float = 20.0) -> tuple[int, str]:
        if url.endswith("/README.md"):
            return 200, "# 社区插件"
        if "CHANGELOG" in url or url.endswith("/CHANGES.md"):
            return 404, ""
        if "/releases" in url:
            return 200, json.dumps(
                [
                    {
                        "name": "v1.2.0",
                        "published_at": "2026-04-01T00:00:00Z",
                        "body": "修好了匹配",
                    }
                ]
            )
        return 404, ""

    monkeypatch.setattr("app.plugins.docs._http_get", fake_get)
    out = docs_from_github("owner", "demo")
    assert "社区插件" in out["readme_html"]
    assert "v1.2.0" in out["changelog_html"]
    assert "修好了匹配" in out["changelog_html"]


def test_docs_from_source_spec_rejects_non_github():
    with pytest.raises(ValueError, match="GitHub"):
        docs_from_source_spec("https://example.com/not-github")


def test_docs_http_routes():
    app = FastAPI()
    app.include_router(plugins_api.router)

    async def mock_user(request=None, credentials=None):
        return {"username": "u"}

    app.dependency_overrides[deps.get_current_user_flexible] = mock_user
    client = TestClient(app)
    try:
        bad = client.get(
            "/api/plugins/marketplace/docs",
            params={"source": "https://example.com/x"},
        )
        assert bad.status_code == 400
        missing = client.get("/api/plugins/no-such-plugin/docs")
        assert missing.status_code == 404
        import asyncio

        asyncio.run(plugin_manager.discover())
        ok = client.get("/api/plugins/builtin-notify-in-app/docs")
        assert ok.status_code == 200
        body = ok.json()
        assert "站内信" in body["readme_html"]
        assert "1.0.0" in body["changelog_html"]
        assert body["changelog_hint"] == ""
    finally:
        app.dependency_overrides.clear()


def test_every_builtin_ships_readme_and_changelog():
    found = discover_builtin()
    assert found
    missing: list[str] = []
    for manifest, path in found:
        out = docs_from_package(path, origin=PluginOrigin.builtin)
        if not out["readme_html"]:
            missing.append(f"{manifest.id}/README.md")
        if not out["changelog_html"]:
            missing.append(f"{manifest.id}/CHANGELOG.md")
        else:
            assert manifest.version in out["changelog_html"]
            assert "参考实现" not in out["changelog_html"]
            assert "plugin.json" not in out["changelog_html"]
    assert missing == []

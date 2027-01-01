"""插件权限边界：路由前缀、出站 URL、安装确认、MCP 工具与密钥脱敏。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import APIRouter
from pydantic import ValidationError

from app.plugins.models import (
    PluginCategory,
    PluginManifest,
    PluginOrigin,
    PluginPermission,
)
from app.plugins.policy import (
    assert_public_http_url,
    community_route_prefix,
    mask_plugin_config,
    resolve_plugin_icon,
    sanitize_nav_href,
)
from app.plugins.router import plugin_router
from app.plugins.sdk import PluginContext, PluginError


def _manifest(**extra) -> PluginManifest:
    data = {
        "id": "demo-plugin",
        "name": "Demo",
        "version": "1.0.0",
        "category": PluginCategory.utility,
        "api_version": ">=1.0,<2.0",
        "permissions": [
            PluginPermission.network_http,
            PluginPermission.routes_register,
            PluginPermission.webhook_register,
            PluginPermission.scheduler_register,
        ],
        "config_version": 1,
    }
    data.update(extra)
    return PluginManifest(**data)


def test_community_route_prefix_forced():
    assert community_route_prefix("demo-plugin", webhook=False) == (
        "/plugin-runtime/demo-plugin"
    )
    assert community_route_prefix("demo-plugin", webhook=True) == "/Webhook/demo-plugin"


def test_router_rejects_foreign_prefix():
    recorded: list[str] = []

    class _DummyApp:
        def include_router(self, router, prefix="", dependencies=None):
            recorded.append(prefix)

    plugin_router._app = _DummyApp()  # type: ignore[assignment]
    plugin_router.include("demo-plugin", APIRouter(), prefix="/api", webhook=False)
    plugin_router._app = None
    plugin_router._routers.pop("demo-plugin", None)
    assert recorded == ["/plugin-runtime/demo-plugin"]


def test_http_blocks_private_and_file():
    ctx = PluginContext(
        "demo-plugin", _manifest(), origin=PluginOrigin.community, config={}
    )
    with pytest.raises(PluginError):
        ctx.http.get("file:///etc/passwd")
    with pytest.raises(PluginError):
        ctx.http.get("http://127.0.0.1/secret")
    with pytest.raises(PluginError):
        ctx.http.get("http://169.254.169.254/latest/meta-data")
    with pytest.raises(ValueError):
        assert_public_http_url("http://10.0.0.1/")


def test_nav_href_must_be_site_path():
    with pytest.raises(ValueError):
        sanitize_nav_href("javascript:alert(1)")
    with pytest.raises(ValueError):
        sanitize_nav_href("//evil.example")
    assert sanitize_nav_href("/plugins/demo-plugin") == "/plugins/demo-plugin"


def test_scheduler_id_cannot_spoof_other_plugin():
    ctx = PluginContext("demo-plugin", _manifest(), origin=PluginOrigin.community)
    captured: dict[str, str] = {}

    class _Reg:
        def register_spec(self, spec):
            captured["id"] = spec.scheduler_id

    with patch("app.core.scheduler_registry.scheduler_registry", _Reg()):
        ctx.scheduler.register("plugin:other:job", runner=object())
    assert captured["id"] == "plugin:demo-plugin:job"


def test_mask_plugin_config_hides_secrets():
    masked = mask_plugin_config(
        {"username": "a", "access_token": "tok", "webhook_url": "https://x"}
    )
    assert masked["username"] == "a"
    assert masked["access_token"] == "***"
    assert masked["webhook_url"] == "***"


def test_icon_path_stays_inside_plugin_dir(tmp_path: Path):
    outside = tmp_path / "secret.svg"
    outside.write_text("<svg></svg>")
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "icon.svg").write_text("<svg></svg>")
    manifest = _manifest(icon="icon.svg")
    assert resolve_plugin_icon(pkg, manifest) == (pkg / "icon.svg").resolve()
    evil = _manifest(icon="icon.svg")
    evil.icon = "../secret.svg"  # type: ignore[misc]
    assert resolve_plugin_icon(pkg, evil) is None
    with pytest.raises(ValidationError):
        _manifest(icon="../secret.svg")
    with pytest.raises(ValidationError):
        _manifest(icon="https://evil.example/x.svg")


def test_permissions_must_be_echoed():
    from fastapi import HTTPException

    from app.api.plugins import _permissions_acked
    from app.plugins.installer import extra_high_risk

    manifest = _manifest()
    assert not _permissions_acked(manifest, False, [])
    with pytest.raises(HTTPException) as raised:
        _permissions_acked(manifest, True, ["network:http"])
    assert raised.value.status_code == 400
    accepted = [item.value for item in manifest.permissions]
    assert _permissions_acked(manifest, True, accepted)
    high = extra_high_risk([], manifest.permissions)
    assert PluginPermission.network_http in high


def test_github_source_rejects_odd_names():
    from app.plugins.marketplace import parse_source_spec

    assert parse_source_spec("github:../etc/passwd")["kind"] == "unknown"
    assert parse_source_spec("github:ok/repo#v1")["kind"] == "github"
    parsed = parse_source_spec("https://github.com/ok/repo")
    assert parsed == {
        "kind": "github",
        "owner": "ok",
        "repo": "repo",
        "ref": "HEAD",
    }
    parsed = parse_source_spec("github.com/ok/repo.git")
    assert parsed["kind"] == "github" and parsed["repo"] == "repo"
    parsed = parse_source_spec("ok/repo#v1.2")
    assert parsed["ref"] == "v1.2"


def test_registry_url_blocks_private():
    from app.plugins.marketplace import _fetch_registry

    with pytest.raises(ValueError):
        _fetch_registry("http://127.0.0.1/plugins.json")


@pytest.mark.asyncio
async def test_call_plugin_tool_requires_write():
    from app.mcp import tools

    token = MagicMock()
    token.scopes = ["read"]
    with patch("app.mcp.tools.get_access_token", return_value=token):
        with pytest.raises(Exception, match="write"):
            await tools.call_plugin_tool("plugin_demo_plugin_ping", {})

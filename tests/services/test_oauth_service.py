"""OAuthService 的 state 消费、PKCE 与令牌交换行为测试。"""

import base64
import hashlib
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

from app.services.oauth.provider import OAuthProvider, OAuthProviderRegistry
from app.services.oauth.service import OAuthService, generate_pkce_pair


@pytest.fixture
def db(temp_dir, reset_singletons):
    with patch("app.core.database.logger"):
        from app.core.database import DatabaseManager

        db_path = temp_dir / "oauth.db"
        yield DatabaseManager(str(db_path))


@pytest.fixture
def service(db, monkeypatch):
    # OAuthService 内部引用模块级 database_manager 单例，
    # 替换为测试用真实 DatabaseManager 实例，验证 rowcount 行为
    from app.services.oauth import service as oauth_service_mod

    monkeypatch.setattr(oauth_service_mod, "database_manager", db)

    registry = OAuthProviderRegistry()
    registry.register(
        OAuthProvider(
            name="bangumi",
            authorize_url="https://bgm.tv/oauth/authorize",
            token_url="https://bgm.tv/oauth/access_token",
            redirect_path="/api/bangumi/auth/callback",
            scopes=[],
            extra_auth_params={},
        )
    )
    registry.register(
        OAuthProvider(
            name="trakt",
            authorize_url="https://auth.trakt.tv/oauth/authorize",
            token_url="https://auth.trakt.tv/oauth/token",
            redirect_path="/api/trakt/auth/callback",
            scopes=["public", "offline_access"],
            extra_auth_params={"response_type": "code"},
            get_credentials=lambda: ("trakt_cid", ""),
            get_redirect_uri=lambda: "http://localhost:8000/api/trakt/auth/callback",
            use_pkce=True,
            token_content_type="json",
        )
    )
    return OAuthService(registry)


def test_consume_state_success(service, db):
    state = service.create_state("bangumi", "bangumi-alpha")
    result = service.consume_state("bangumi", state)
    assert result is not None
    assert result["account_key"] == "bangumi-alpha"
    assert result["redirect_uri"] == ""
    assert result["code_verifier"] == ""


def test_consume_state_preserves_redirect_uri(service, db):
    """create_state 传入的 redirect_uri 在 consume_state 时应原样返回。"""
    state = service.create_state(
        "bangumi", "bangumi-alpha", redirect_uri="http://example/cb"
    )
    result = service.consume_state("bangumi", state)
    assert result is not None
    assert result["account_key"] == "bangumi-alpha"
    assert result["redirect_uri"] == "http://example/cb"


def test_consume_state_preserves_pkce_code_verifier(service, db):
    """create_state 传入的 code_verifier 在 consume_state 时应原子返回并删除。"""
    verifier, _ = generate_pkce_pair()
    state = service.create_state(
        "trakt",
        "alice",
        redirect_uri="http://localhost:8000/api/trakt/auth/callback",
        code_verifier=verifier,
    )
    result = service.consume_state("trakt", state)
    assert result is not None
    assert result["account_key"] == "alice"
    assert result["redirect_uri"] == "http://localhost:8000/api/trakt/auth/callback"
    assert result["code_verifier"] == verifier
    assert service.consume_state("trakt", state) is None


def test_consume_state_rejects_double_consume(service, db):
    """同一 state 第二次消费必须返回 None（CSRF 防护核心）。

    模拟并发场景：两个请求都通过了 SELECT，但只有第一个 DELETE 命中行，
    第二个 DELETE 返回 0 行 → consume_state 必须返回 None。
    """
    state = service.create_state("bangumi", "bangumi-alpha")
    first = service.consume_state("bangumi", state)
    second = service.consume_state("bangumi", state)
    assert first is not None
    assert first["account_key"] == "bangumi-alpha"
    assert second is None


def test_consume_state_invalid_returns_none(service, db):
    assert service.consume_state("bangumi", "nonexistent-state") is None


def test_consume_state_provider_mismatch_returns_none(service, db):
    state = service.create_state("bangumi", "bangumi-alpha")
    # 用不同 provider 消费应失败，state 保留供正确 provider 重试
    assert service.consume_state("trakt", state) is None
    # 正确 provider 仍可消费
    result = service.consume_state("bangumi", state)
    assert result is not None
    assert result["account_key"] == "bangumi-alpha"


def test_generate_pkce_pair_s256():
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert challenge == expected


def test_build_authorize_url_with_pkce_challenge(service):
    provider = service.get_provider("trakt")
    url = service.build_authorize_url(
        provider,
        state="st1",
        code_challenge="chal123",
    )
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "auth.trakt.tv"
    assert parsed.path == "/oauth/authorize"
    assert qs["client_id"] == ["trakt_cid"]
    assert qs["scope"] == ["public offline_access"]
    assert qs["code_challenge"] == ["chal123"]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["state"] == ["st1"]


def test_exchange_code_pkce_json_without_secret(service):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"access_token": "at", "refresh_token": "rt"}
    resp.raise_for_status = MagicMock()

    client = MagicMock()
    client.__enter__.return_value = client
    client.post.return_value = resp

    with patch("app.utils.http_client.create_sync_client", return_value=client):
        data = service.exchange_code("trakt", "code123", code_verifier="ver123")

    assert data == {"access_token": "at", "refresh_token": "rt"}
    client.post.assert_called_once()
    call_args, call_kwargs = client.post.call_args
    assert call_args[0] == "https://auth.trakt.tv/oauth/token"
    assert "json" in call_kwargs
    body = call_kwargs["json"]
    assert body["grant_type"] == "authorization_code"
    assert body["client_id"] == "trakt_cid"
    assert body["code"] == "code123"
    assert body["code_verifier"] == "ver123"
    assert "client_secret" not in body


def test_exchange_code_pkce_retries_without_stale_client_secret(service):
    """公开 PKCE 应用若残留旧 client_secret 被拒，应自动去掉 client_secret 重试一次。"""
    service.registry.register(
        OAuthProvider(
            name="trakt_stale",
            authorize_url="https://auth.trakt.tv/oauth/authorize",
            token_url="https://auth.trakt.tv/oauth/token",
            redirect_path="/api/trakt/auth/callback",
            scopes=["public", "offline_access"],
            get_credentials=lambda: ("trakt_cid", "stale_secret"),
            get_redirect_uri=lambda: "http://localhost:8000/api/trakt/auth/callback",
            use_pkce=True,
            token_content_type="json",
        )
    )
    err_resp = MagicMock(status_code=401, text='{"error":"invalid_client"}')
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"access_token": "at2"}
    ok_resp.raise_for_status = MagicMock()

    client = MagicMock()
    client.__enter__.return_value = client
    client.post.side_effect = [err_resp, ok_resp]

    with patch("app.utils.http_client.create_sync_client", return_value=client):
        data = service.exchange_code("trakt_stale", "code123", code_verifier="ver123")

    assert data == {"access_token": "at2"}
    assert client.post.call_count == 2
    first_body = client.post.call_args_list[0].kwargs["json"]
    second_body = client.post.call_args_list[1].kwargs["json"]
    assert first_body["client_secret"] == "stale_secret"
    assert "client_secret" not in second_body
    assert second_body["code_verifier"] == "ver123"


def test_refresh_token_pkce_json_without_secret_or_redirect(service):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"access_token": "new_at", "refresh_token": "new_rt"}
    resp.raise_for_status = MagicMock()

    client = MagicMock()
    client.__enter__.return_value = client
    client.post.return_value = resp

    with patch("app.utils.http_client.create_sync_client", return_value=client):
        data = service.refresh_token("trakt", "old_rt")

    assert data == {"access_token": "new_at", "refresh_token": "new_rt"}
    body = client.post.call_args.kwargs["json"]
    assert body == {
        "grant_type": "refresh_token",
        "client_id": "trakt_cid",
        "refresh_token": "old_rt",
    }

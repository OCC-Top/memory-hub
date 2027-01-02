"""Tests for Memory Hub OAuth 2.1 authorization server (RFC 9728/8414/7591/7009 + PKCE S256)."""

import base64
import hashlib
import importlib
import re
import sys
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.oauth import (
    validate_redirect_uri,
    validate_resource_uri,
    verify_pkce_s256,
)


def _pkce_pair(verifier: str = "a" * 64) -> tuple[str, str]:
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


class FakePool:
    def __init__(self):
        self.projects = [
            {"id": 1, "name": "alpha", "external_id": "ext-alpha", "is_default": True},
            {"id": 2, "name": "beta", "external_id": "ext-beta", "is_default": False},
        ]

    async def fetch(self, sql, *args):
        q = " ".join(sql.split()).lower()
        if "from project" in q and "external_id" in q:
            return self.projects
        return []

    async def fetchrow(self, sql, *args):
        return {"dimensions": 1024, "vectors": 10}


class FakeHttp:
    def __init__(self):
        self.forwarded = []

    async def request(self, method, url, json=None, headers=None):
        self.forwarded.append({"method": method, "json": json})
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": (json or {}).get("id", 1),
                "result": {"content": [{"type": "text", "text": "ok"}]},
            },
            headers={"content-type": "application/json"},
        )


@pytest.fixture
def oauth_env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "admin").write_text("p" * 32, encoding="utf-8")
    (cfg / "reader").write_text("reader-pass", encoding="utf-8")

    monkeypatch.setenv("CONFIG", str(cfg))
    monkeypatch.setenv("STATE_DB", str(tmp_path / "hub.db"))
    monkeypatch.setenv("PUBLIC_HOSTS", "testserver")
    monkeypatch.setenv("ALLOW_NETS", "127.0.0.1/32")
    monkeypatch.setenv("LAB_PLAINTEXT_DB", "1")
    monkeypatch.setenv("OAUTH_ENABLED", "1")
    monkeypatch.setenv("OAUTH_DCR_ENABLED", "1")
    monkeypatch.setenv("OAUTH_MAX_CLIENTS", "5")

    sys.modules.pop("app", None)
    app_mod = importlib.import_module("app")
    app_mod.app.state.pool = FakePool()
    app_mod.app.state.http = FakeHttp()
    client = TestClient(
        app_mod.app, base_url="https://testserver", client=("127.0.0.1", 50000)
    )
    return client, app_mod


def test_pkce_and_uri_helpers():
    verifier, challenge = _pkce_pair("v" * 48)
    assert verify_pkce_s256(verifier, challenge) is True
    assert verify_pkce_s256("x" * 48, challenge) is False
    assert verify_pkce_s256("short", challenge) is False

    assert validate_redirect_uri("https://claude.ai/api/mcp/auth_callback").startswith("https://")
    assert validate_redirect_uri("http://127.0.0.1:4321/cb").startswith("http://127.0.0.1")
    assert validate_redirect_uri("http://localhost:8080/callback").startswith("http://localhost")
    for bad in [
        "http://evil.example/cb",
        "https://ok.example/cb#frag",
        "https://user:pass@ok.example/cb",
        "https://*.example/cb",
        "javascript:alert(1)",
    ]:
        with pytest.raises(ValueError):
            validate_redirect_uri(bad)

    assert validate_resource_uri(None, "https://testserver") == "https://testserver/mcp"
    assert (
        validate_resource_uri("https://testserver/mcp/", "https://testserver")
        == "https://testserver/mcp"
    )
    with pytest.raises(ValueError):
        validate_resource_uri("https://other.example/mcp", "https://testserver")


def test_discovery_metadata_and_mcp_www_authenticate(oauth_env):
    client, _ = oauth_env

    # Unauthenticated /mcp returns 401 with RFC 9728 resource_metadata pointer
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401
    assert 'resource_metadata="https://testserver/.well-known/oauth-protected-resource"' in r.headers.get(
        "www-authenticate", ""
    )

    pr = client.get("/.well-known/oauth-protected-resource")
    assert pr.status_code == 200
    assert pr.json()["resource"] == "https://testserver/mcp"
    assert pr.json()["authorization_servers"] == ["https://testserver"]

    as_meta = client.get(
        "/.well-known/oauth-authorization-server",
        headers={"Origin": "https://claude.ai"},
    )
    assert as_meta.status_code == 200
    data = as_meta.json()
    assert data["code_challenge_methods_supported"] == ["S256"]
    assert data["registration_endpoint"] == "https://testserver/oauth/register"


def test_dcr_validation_and_cap(oauth_env):
    client, _ = oauth_env

    bad = client.post(
        "/oauth/register",
        json={"client_name": "Bad", "redirect_uris": ["http://evil.example/cb"]},
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_redirect_uri"

    for i in range(5):
        ok = client.post(
            "/oauth/register",
            json={
                "client_name": f"Client {i}",
                "redirect_uris": ["https://client.example/callback"],
            },
        )
        assert ok.status_code == 201
        assert ok.json()["client_id"].startswith("mhc_")

    capped = client.post(
        "/oauth/register",
        json={
            "client_name": "Overflow",
            "redirect_uris": ["https://client.example/callback"],
        },
    )
    assert capped.status_code == 403


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "csrf_token missing from consent page"
    return m.group(1)


def _authorize_and_exchange(client: TestClient, reg: dict, verifier: str, challenge: str, *, scope="read", project_mode="scoped", allowed_projects=("ext-alpha",)):
    r_get = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz-state",
            "scope": f"mcp:{scope}",
            "resource": "https://testserver/mcp",
        },
    )
    assert r_get.status_code == 200
    csrf = _extract_csrf(r_get.text)

    r_post = client.post(
        "/oauth/authorize",
        data={
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz-state",
            "resource": "https://testserver/mcp",
            "csrf_token": csrf,
            "password": "p" * 32,
            "scope": scope,
            "project_mode": project_mode,
            "allowed_projects": list(allowed_projects),
            "refresh_ttl_days": "30",
            "action": "approve",
        },
        follow_redirects=False,
    )
    assert r_post.status_code == 302
    parsed = urlparse(r_post.headers["location"])
    qs = parse_qs(parsed.query)
    assert qs["state"] == ["xyz-state"]
    code = qs["code"][0]

    r_tok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": reg["redirect_uris"][0],
            "client_id": reg["client_id"],
            "code_verifier": verifier,
            "resource": "https://testserver/mcp",
        },
    )
    return code, r_tok


def test_full_oauth_pkce_flow_and_scoped_mcp(oauth_env):
    client, _ = oauth_env
    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "Claude Test",
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
        },
    ).json()

    verifier, challenge = _pkce_pair("k" * 50)
    code, r_tok = _authorize_and_exchange(client, reg, verifier, challenge, scope="read")
    assert r_tok.status_code == 200
    tok_data = r_tok.json()
    assert tok_data["token_type"] == "Bearer"
    access = tok_data["access_token"]
    refresh = tok_data["refresh_token"]

    # Code replay rejected
    replay = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": reg["redirect_uris"][0],
            "client_id": reg["client_id"],
            "code_verifier": verifier,
        },
    )
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"

    # Allowed read on alpha succeeds
    ok = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {access}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "bm_read", "arguments": {"project": "alpha", "identifier": "a.md"}},
        },
    )
    assert ok.status_code == 200

    # Disallowed project beta is denied
    denied_proj = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {access}"},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "bm_read", "arguments": {"project": "beta", "identifier": "b.md"}},
        },
    )
    assert denied_proj.status_code == 403

    # Write tool on read-only OAuth token is denied
    denied_write = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {access}"},
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "bm_write", "arguments": {"project": "alpha", "identifier": "a.md", "content": "x"}},
        },
    )
    assert denied_write.status_code == 403

    # Refresh token rotation works
    r_ref = client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": reg["client_id"],
        },
    )
    assert r_ref.status_code == 200
    new_access = r_ref.json()["access_token"]
    new_refresh = r_ref.json()["refresh_token"]
    assert new_access != access
    assert new_refresh != refresh

    # Replaying old refresh token revokes the entire family and invalidates new_access
    r_replay = client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": reg["client_id"],
        },
    )
    assert r_replay.status_code == 400
    assert r_replay.json()["error"] == "invalid_grant"

    after_replay = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {new_access}"},
        json={"jsonrpc": "2.0", "id": 4, "method": "initialize"},
    )
    assert after_replay.status_code == 401


def test_pkce_mismatch_csrf_deny_and_revoke(oauth_env):
    client, _ = oauth_env
    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "Deny Client",
            "redirect_uris": ["http://127.0.0.1:9999/cb"],
        },
    ).json()

    # Wrong PKCE verifier rejected
    _, challenge = _pkce_pair("good" + "z" * 44)
    _, bad_tok = _authorize_and_exchange(client, reg, "wrong" + "z" * 44, challenge)
    assert bad_tok.status_code == 400
    assert bad_tok.json()["error"] == "invalid_grant"

    # CSRF mismatch rejected
    r_get = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st1",
        },
    )
    assert r_get.status_code == 200
    r_csrf = client.post(
        "/oauth/authorize",
        data={
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st1",
            "csrf_token": "tampered",
            "action": "approve",
        },
    )
    assert r_csrf.status_code == 403

    # User deny redirects with access_denied
    csrf = _extract_csrf(r_get.text)
    r_deny = client.post(
        "/oauth/authorize",
        data={
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st1",
            "csrf_token": csrf,
            "action": "deny",
        },
        follow_redirects=False,
    )
    assert r_deny.status_code == 302
    assert "error=access_denied" in r_deny.headers["location"]

    # RFC 7009 revoke invalidates access token immediately and returns 200
    verifier, ch2 = _pkce_pair("rev" + "r" * 45)
    _, r_ok = _authorize_and_exchange(client, reg, verifier, ch2)
    access = r_ok.json()["access_token"]
    r_rev = client.post("/oauth/revoke", data={"token": access})
    assert r_rev.status_code == 200
    assert (
        client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {access}"},
            json={"jsonrpc": "2.0", "id": 9, "method": "initialize"},
        ).status_code
        == 401
    )

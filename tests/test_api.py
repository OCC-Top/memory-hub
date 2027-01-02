"""API & MCP gateway tests for Memory Hub V1.1 using mocked upstream & PG pool."""

import importlib
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient


class FakePool:
    def __init__(self, *, deny_relation: bool = False):
        self.deny_relation = deny_relation
        self.dimensions = 384
        self.vectors = 38
        self.projects = [
            {"id": 1, "name": "alpha", "external_id": "ext-alpha", "is_default": True},
            {"id": 2, "name": "beta", "external_id": "ext-beta", "is_default": False},
        ]
        self.entities = [
            {"id": 10, "title": "A1", "file_path": "a1.md", "permalink": "a1", "updated_at": "2027-01-01"},
            {"id": 11, "title": "A2", "file_path": "a2.md", "permalink": "a2", "updated_at": "2027-01-01"},
            {"id": 12, "title": "Solo", "file_path": "solo.md", "permalink": "solo", "updated_at": "2027-01-01"},
        ]
        self.relations = [
            {"id": 1, "from_id": 10, "to_id": 11, "to_name": "A2", "relation_type": "links_to"},
            {"id": 2, "from_id": 11, "to_id": 10, "to_name": "A1", "relation_type": "links_to"},
            {"id": 3, "from_id": 10, "to_id": None, "to_name": "Ghost", "relation_type": "links_to"},
        ]

    async def fetch(self, sql, *args):
        q = " ".join(sql.split()).lower()
        if "from project" in q and "external_id" in q and "is_default" in q:
            return self.projects
        if "from entity e" in q:
            return self.entities
        if "from relation r" in q:
            if self.deny_relation:
                raise PermissionError("permission denied for table relation")
            return self.relations
        return []

    async def fetchrow(self, sql, *args):
        q = " ".join(sql.split()).lower()
        if "search_vector_embeddings" in q:
            return {"dimensions": self.dimensions, "vectors": self.vectors}
        return None


class FakeHttp:
    def __init__(self):
        self.forwarded: list[dict] = []

    async def request(self, method, url, json=None, headers=None):
        self.forwarded.append({"method": method, "json": json, "headers": headers})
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
def hub_client(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "admin").write_text("a" * 32, encoding="utf-8")
    (cfg / "reader").write_text("reader-pass", encoding="utf-8")
    status_file = tmp_path / "backup-status.json"
    status_file.write_text(
        json.dumps(
            {
                "version": 1,
                "last_success_at": 1798810000,
                "verified": True,
                "verified_at": 1798810010,
                "coverage": ["hub_state", "notes", "postgres"],
                "checksums": {"hub.db": "sha256:123"},
                "notes_count": 3,
                "revoked_tokens_count": 0,
                "note": "nightly ok",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("CONFIG", str(cfg))
    monkeypatch.setenv("STATE_DB", str(tmp_path / "hub.db"))
    monkeypatch.setenv("BACKUP_STATUS_FILE", str(status_file))
    monkeypatch.setenv("PUBLIC_HOSTS", "testserver")
    monkeypatch.setenv("ALLOW_NETS", "127.0.0.1/32")
    monkeypatch.setenv("LAB_PLAINTEXT_DB", "1")

    sys.modules.pop("app", None)
    app_mod = importlib.import_module("app")
    fake_pool = FakePool()
    fake_http = FakeHttp()
    app_mod.app.state.pool = fake_pool
    app_mod.app.state.http = fake_http

    client = TestClient(
        app_mod.app, base_url="https://testserver", client=("127.0.0.1", 50000)
    )
    r = client.post("/api/login", json={"password": "a" * 32})
    assert r.status_code == 200
    return client, app_mod, fake_pool, fake_http


def test_scoped_mcp_authz_and_audit_flow(hub_client):
    client, app_mod, fake_pool, fake_http = hub_client

    # Issue scoped read key for alpha only
    r = client.post(
        "/api/keys",
        json={
            "name": "alpha-agent",
            "scope": "read",
            "days": 7,
            "project_mode": "scoped",
            "allowed_projects": ["ext-alpha"],
        },
    )
    assert r.status_code == 200
    token = r.json()["token"]
    auth = {"Authorization": f"Bearer {token}"}

    # 1. bm_project_list only exposes alpha
    r = client.post(
        "/mcp",
        headers=auth,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "bm_project_list", "arguments": {"output_format": "json"}},
        },
    )
    assert r.status_code == 200
    listed = json.loads(r.json()["result"]["content"][0]["text"])
    assert [p["name"] for p in listed["projects"]] == ["alpha"]

    # 2. Authorized read on alpha succeeds
    r = client.post(
        "/mcp",
        headers=auth,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "bm_read",
                "arguments": {"project": "ext-alpha", "identifier": "a1.md"},
            },
        },
    )
    assert r.status_code == 200
    assert fake_http.forwarded[-1]["json"]["params"]["arguments"]["project"] == "alpha"

    # 3. Unauthorized read on beta is denied (403)
    secret_marker = "TOP_SECRET_NOTE_BODY_SHOULD_NOT_BE_LOGGED"
    r = client.post(
        "/mcp",
        headers=auth,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "bm_read",
                "arguments": {"project": "beta", "identifier": secret_marker},
            },
        },
    )
    assert r.status_code == 403

    # 3b. Global bm_search (all_projects=True) is rewritten to authorized projects only
    r = client.post(
        "/mcp",
        headers=auth,
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "bm_search",
                "arguments": {"query": "test", "all_projects": True},
            },
        },
    )
    assert r.status_code == 200
    rewritten = fake_http.forwarded[-1]["json"]["params"]["arguments"]
    assert rewritten["all_projects"] is False
    assert rewritten["projects"] == ["alpha"]

    # 4. Audit logs record both ok and denied without leaking secrets or bodies
    audit = client.get("/api/audit").json()
    assert len(audit["rows"]) == 4
    outcomes = {row["outcome"] for row in audit["rows"]}
    assert outcomes == {"ok", "denied"}
    assert token not in json.dumps(audit)
    assert secret_marker not in json.dumps(audit)

    # 5. CSV export works and contains no secret
    csv_resp = client.get("/api/audit/export?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "bm_read" in csv_resp.text
    assert token not in csv_resp.text

    # 6. Prune & retention update
    prune_resp = client.post("/api/audit/prune", json={"days": 30, "save_default": True})
    assert prune_resp.status_code == 200
    assert prune_resp.json()["retention_days"] == 30


def test_graph_and_backup_endpoints(hub_client):
    client, app_mod, fake_pool, _ = hub_client

    g = client.get("/api/graph?project=alpha&limit=50")
    assert g.status_code == 200
    body = g.json()
    assert body["stats"]["bidirectional_pairs"] == 1
    assert body["stats"]["isolated_notes"] == 1
    assert body["stats"]["broken_links"] == 1

    # Graceful 503 if bm_reader lacks relation SELECT
    fake_pool.deny_relation = True
    g_denied = client.get("/api/graph?project=alpha")
    assert g_denied.status_code == 503
    assert "relation" in g_denied.json()["detail"]

    # Backup status endpoint
    b = client.get("/api/backup")
    assert b.status_code == 200
    assert b.json()["verified"] is True
    assert b.json()["coverage"] == ["hub_state", "notes", "postgres"]


def test_manual_relation_create_dedup_and_delete(hub_client, monkeypatch):
    client, app_mod, _, _ = hub_client
    notes_db = {
        "a1.md": {
            "file_path": "a1.md",
            "title": "Alpha One",
            "checksum": "chk-a1-1",
            "content": "---\ntitle: Alpha One\n---\n\nBody A1\n",
        },
        "a2.md": {
            "file_path": "a2.md",
            "title": "Alpha Two",
            "checksum": "chk-a2-1",
            "content": "---\ntitle: Alpha Two\n---\n\nBody A2\n",
        },
    }

    async def fake_bm(tool, **kwargs):
        if tool == "read":
            return dict(notes_db[kwargs["identifier"]])
        if tool == "write":
            ident = kwargs["identifier"]
            cur = notes_db[ident]
            if kwargs.get("expected_checksum") != cur["checksum"]:
                raise AssertionError("checksum mismatch")
            cur["content"] = kwargs["content"]
            cur["checksum"] = cur["checksum"] + "x"
            return dict(cur)
        raise AssertionError(tool)

    monkeypatch.setattr(app_mod, "bm", fake_bm)

    # Project notes list
    pn = client.get("/api/project-notes?project=alpha")
    assert pn.status_code == 200
    assert len(pn.json()["rows"]) == 3

    # Bidirectional link creation
    r = client.post(
        "/api/relations",
        json={
            "project": "alpha",
            "source_path": "a1.md",
            "target_path": "a2.md",
            "relation_type": "relates_to",
            "context": "manual link",
            "bidirectional": True,
        },
    )
    assert r.status_code == 200
    assert r.json()["source_added"] is True
    assert r.json()["target_added"] is True
    assert "- relates_to [[Alpha Two]] (manual link)" in notes_db["a1.md"]["content"]
    assert "- relates_to [[Alpha One]] (manual link)" in notes_db["a2.md"]["content"]

    # Duplicate rejected with 409
    dup = client.post(
        "/api/relations",
        json={
            "project": "alpha",
            "source_path": "a1.md",
            "target_path": "a2.md",
            "relation_type": "relates_to",
            "bidirectional": True,
        },
    )
    assert dup.status_code == 409

    # List outgoing relations
    listed = client.get("/api/relations?project=alpha&path=a1.md").json()
    assert len(listed["relations"]) == 1
    assert listed["relations"][0]["target"] == "Alpha Two"

    # Stale checksum rejected on delete
    stale = client.post(
        "/api/relations/delete",
        json={
            "project": "alpha",
            "source_path": "a1.md",
            "relation_type": "relates_to",
            "target": "Alpha Two",
            "checksum": "wrong-checksum",
        },
    )
    assert stale.status_code == 409

    # Valid delete removes relation
    deleted = client.post(
        "/api/relations/delete",
        json={
            "project": "alpha",
            "source_path": "a1.md",
            "relation_type": "relates_to",
            "target": "Alpha Two",
            "checksum": listed["checksum"],
        },
    )
    assert deleted.status_code == 200
    assert "Alpha Two" not in notes_db["a1.md"]["content"]


def test_admin_password_change_and_no_plaintext_in_db(hub_client, tmp_path):
    client, app_mod, _, _ = hub_client
    old_pw = "a" * 32
    new_pw = "BrandNewStrongPass!2027"

    # Wrong current password -> 401
    r = client.post(
        "/api/password",
        json={"current_password": "wrong-password", "new_password": new_pw},
    )
    assert r.status_code == 401

    # Too short new password -> 422
    r = client.post(
        "/api/password",
        json={"current_password": old_pw, "new_password": "short"},
    )
    assert r.status_code == 422

    # Same password -> 400
    r = client.post(
        "/api/password",
        json={"current_password": old_pw, "new_password": old_pw},
    )
    assert r.status_code == 400

    # Valid password change rotates session and persists scrypt hash
    r = client.post(
        "/api/password",
        json={"current_password": old_pw, "new_password": new_pw},
    )
    assert r.status_code == 200
    # Current client stays authenticated with rotated cookie
    assert client.get("/api/backup").status_code == 200

    # Plaintext is not stored in hub.db
    db_bytes = Path(app_mod.store.db_path).read_bytes()
    assert old_pw.encode() not in db_bytes
    assert new_pw.encode() not in db_bytes

    # Logout, then verify old password fails and new password succeeds
    assert client.post("/api/logout", json={}).status_code == 200
    assert client.post("/api/login", json={"password": old_pw}).status_code == 401
    assert client.post("/api/login", json={"password": new_pw}).status_code == 200


def test_search_settings_and_below_threshold_override(hub_client, monkeypatch):
    client, app_mod, _, _ = hub_client
    captured = []

    async def fake_bm(tool, **kwargs):
        captured.append((tool, kwargs))
        return {"results": []}

    monkeypatch.setattr(app_mod, "bm", fake_bm)

    # Default settings expose all 3 curated multilingual models + active_model
    s = client.get("/api/search/settings")
    assert s.status_code == 200
    body = s.json()
    assert len(body["models"]) == 3
    assert body["active_dimensions"] == 384
    assert body["active_model"] == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    # Update min_similarity and preferred_model
    upd = client.post(
        "/api/search/settings",
        json={
            "min_similarity": 0.45,
            "preferred_model": "intfloat/multilingual-e5-large",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["min_similarity"] == 0.45
    assert upd.json()["preferred_model"] == "intfloat/multilingual-e5-large"
    assert "multilingual-e5-large" in upd.json()["switch_command"]

    # Reject unknown model
    bad = client.post(
        "/api/search/settings", json={"preferred_model": "unknown/model"}
    )
    assert bad.status_code == 400

    # /api/search maps vector -> semantic and passes saved min_similarity
    r = client.get("/api/search?project=alpha&q=nom&mode=vector")
    assert r.status_code == 200
    assert captured[-1][1]["mode"] == "semantic"
    assert captured[-1][1]["min_similarity"] == 0.45

    # Explicit min_similarity override (e.g. "show below threshold" button)
    r2 = client.get("/api/search?project=alpha&q=nom&mode=hybrid&min_similarity=0.05")
    assert r2.status_code == 200
    assert captured[-1][1]["mode"] == "hybrid"
    assert captured[-1][1]["min_similarity"] == 0.05


def test_mcp_discovery_empty_resources_and_init_filtering(hub_client, monkeypatch):
    client, app_mod, _, fake_http = hub_client

    # Issue two tokens to verify cross-token session isolation
    k1 = client.post(
        "/api/keys",
        json={"name": "agent-1", "scope": "read", "days": 7, "project_mode": "scoped", "allowed_projects": ["ext-alpha"]},
    ).json()
    k2 = client.post(
        "/api/keys",
        json={"name": "agent-2", "scope": "read", "days": 7, "project_mode": "scoped", "allowed_projects": ["ext-alpha"]},
    ).json()
    auth1 = {"Authorization": f"Bearer {k1['token']}"}
    auth2 = {"Authorization": f"Bearer {k2['token']}"}

    # Unauthenticated discover rejected before returning anything
    assert (
        client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "server/discover"}).status_code
        == 401
    )

    # Batch request and invalid IDs rejected with 400
    assert (
        client.post(
            "/mcp",
            headers=auth1,
            json=[{"jsonrpc": "2.0", "id": 1, "method": "server/discover"}],
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/mcp",
            headers=auth1,
            json={"jsonrpc": "2.0", "id": True, "method": "server/discover"},
        ).status_code
        == 400
    )

    # server/discover compat mode returns -32601 without forwarding upstream or incrementing calls
    monkeypatch.setattr(app_mod, "MCP_SERVER_DISCOVER_MODE", "compat")
    r_compat = client.post(
        "/mcp",
        headers=auth1,
        json={"jsonrpc": "2.0", "id": 0, "method": "server/discover"},
    )
    assert r_compat.status_code == 200
    assert r_compat.headers["cache-control"] == "private, no-store"
    assert r_compat.json()["id"] == 0
    assert r_compat.json()["error"]["code"] == -32601
    assert len(fake_http.forwarded) == 0

    # server/discover enabled mode returns minimal server capabilities
    monkeypatch.setattr(app_mod, "MCP_SERVER_DISCOVER_MODE", "enabled")
    r_en = client.post(
        "/mcp",
        headers=auth1,
        json={"jsonrpc": "2.0", "id": "disc-1", "method": "server/discover"},
    )
    assert r_en.status_code == 200
    assert r_en.headers["cache-control"] == "private, no-store"
    result = r_en.json()["result"]
    assert r_en.json()["id"] == "disc-1"
    assert result["resultType"] == "server"
    assert result["supportedVersions"] == ["2025-11-25"]
    assert result["capabilities"] == {"tools": {}}
    assert len(fake_http.forwarded) == 0

    # resources/list without session returns 400
    assert (
        client.post(
            "/mcp",
            headers=auth1,
            json={"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
        ).status_code
        == 400
    )

    # Bind a session for agent-1 and verify cross-token access is denied (404)
    app_mod.bindings["sess-a1"] = (k1["id"], app_mod.now() + 3600)
    assert (
        client.post(
            "/mcp",
            headers={**auth2, "mcp-session-id": "sess-a1"},
            json={"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
        ).status_code
        == 404
    )

    # resources/list & resources/templates/list return empty arrays, omit nextCursor
    s_hdr = {**auth1, "mcp-session-id": "sess-a1"}
    rl = client.post(
        "/mcp",
        headers=s_hdr,
        json={"jsonrpc": "2.0", "id": 0, "method": "resources/list"},
    )
    assert rl.status_code == 200
    assert rl.headers["cache-control"] == "private, no-store"
    assert rl.json()["id"] == 0
    assert rl.json()["result"] == {"resources": []}
    assert "nextCursor" not in rl.json()["result"]

    rtl = client.post(
        "/mcp",
        headers=s_hdr,
        json={"jsonrpc": "2.0", "id": "tpl-1", "method": "resources/templates/list"},
    )
    assert rtl.status_code == 200
    assert rtl.json()["result"] == {"resourceTemplates": []}

    # Invalid cursor returns -32602
    rc = client.post(
        "/mcp",
        headers=s_hdr,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "resources/list",
            "params": {"cursor": "bad"},
        },
    )
    assert rc.status_code == 200
    assert rc.json()["error"]["code"] == -32602

    # Notification returns 202 with empty body
    rn = client.post(
        "/mcp",
        headers=s_hdr,
        json={"jsonrpc": "2.0", "method": "resources/list"},
    )
    assert rn.status_code == 202
    assert rn.content == b""

    # None of the local protocol queries forwarded upstream or incremented business calls
    assert len(fake_http.forwarded) == 0
    keys = {k["id"]: k for k in client.get("/api/keys").json()}
    assert keys[k1["id"]]["calls"] == 0
    assert keys[k1["id"]]["stats"]["protocol"] == 6
    assert keys[k1["id"]]["stats"]["ok"] == 0

    # Unsupported resource methods and disguised tools/call stay denied (403)
    for bad_req in [
        {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "memory://a"}},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/subscribe", "params": {"uri": "memory://a"}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "server/discover", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "resources/list", "arguments": {}}},
    ]:
        assert client.post("/mcp", headers=s_hdr, json=bad_req).status_code == 403

    # Audit category filtering works cleanly
    proto_audit = client.get(f"/api/audit?agent_id={k1['id']}&category=protocol").json()["rows"]
    denied_audit = client.get(f"/api/audit?agent_id={k1['id']}&category=denied").json()["rows"]
    assert len(proto_audit) == 6
    assert len(denied_audit) == 4

    # initialize capability filter works for both JSON and SSE
    raw_init = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": "2025-11-25",
                "capabilities": {
                    "tools": {"listChanged": True},
                    "resources": {"subscribe": False, "listChanged": True},
                    "prompts": {"listChanged": True},
                    "logging": {},
                },
            },
        }
    ).encode()
    filtered_json = json.loads(app_mod.filter_initialize(raw_init, "application/json"))
    assert filtered_json["result"]["capabilities"] == {"tools": {}}

    sse_body = b"event: message\r\ndata: " + raw_init + b"\r\n\r\n"
    filtered_sse = app_mod.filter_initialize(sse_body, "text/event-stream").decode()
    data_line = [l for l in filtered_sse.splitlines() if l.startswith("data:")][0]
    assert json.loads(data_line[5:])["result"]["capabilities"] == {"tools": {}}


def test_key_extend_upgrade_permissions_rotate_and_purge(hub_client):
    client, app_mod, _, _ = hub_client

    # Create a legacy V1.0 all-projects read token directly in SQLite
    issued = app_mod.store.issue_key("legacy-nick", "read", 10, project_mode="all")
    key_id = issued["id"]
    old_token = issued["token"]
    app_mod.store.db.execute(
        "UPDATE agents SET legacy_all_projects=1 WHERE id=?", (key_id,)
    )
    old_exp = app_mod.store.get_key(key_id)["expires"]

    # Record an audit log entry tied to this token (must survive permanent deletion)
    app_mod.store.log_audit(key_id, "bm_read", "alpha", "ok", None, 12)

    # Active token cannot be permanently deleted (409)
    assert client.delete(f"/api/keys/{key_id}?permanent=true").status_code == 409

    # Upgrade legacy token + adjust permissions + extend expiry + rotate secret
    upd = client.patch(
        f"/api/keys/{key_id}",
        json={
            "name": "renamed-nick",
            "scope": "write",
            "project_mode": "scoped",
            "allowed_projects": ["ext-alpha"],
            "extend_days": 30,
            "rotate": True,
        },
    )
    assert upd.status_code == 200
    body = upd.json()
    new_token = body["token"]
    assert new_token != old_token
    updated_key = body["key"]
    assert updated_key["name"] == "renamed-nick"
    assert updated_key["scope"] == "write"
    assert updated_key["project_mode"] == "scoped"
    assert updated_key["allowed_projects"] == ["ext-alpha"]
    assert updated_key["legacy_all_projects"] is False
    assert updated_key["expires"] >= old_exp + 30 * 86400 - 5

    # Old token immediately stops working; new token works
    assert (
        client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {old_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {new_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "server/discover"},
        ).status_code
        == 200
    )

    # Revoke token -> PATCH is now rejected (409)
    assert client.delete(f"/api/keys/{key_id}").status_code == 200
    assert (
        client.patch(f"/api/keys/{key_id}", json={"extend_days": 10}).status_code == 409
    )

    # Permanently delete revoked token -> removed from /api/keys, audit history preserved
    assert client.delete(f"/api/keys/{key_id}?permanent=true").status_code == 200
    assert all(k["id"] != key_id for k in client.get("/api/keys").json())
    assert len(client.get(f"/api/audit?agent_id={key_id}").json()["rows"]) >= 1

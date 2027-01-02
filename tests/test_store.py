"""Unit tests for hub.store: V1.0 migration, scoped keys, audit, and revocation merge."""

import sqlite3
import time

import pytest

from hub.store import HubStore, digest, merge_revocations_into


def test_v1_schema_migration_marks_legacy_all_projects(tmp_path):
    db_path = tmp_path / "hub.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE agents(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, prefix TEXT NOT NULL,
            digest TEXT UNIQUE NOT NULL, scope TEXT NOT NULL, created INTEGER NOT NULL,
            expires INTEGER NOT NULL, revoked INTEGER, used INTEGER, calls INTEGER DEFAULT 0
        );
        CREATE TABLE sessions(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        INSERT INTO agents(name, prefix, digest, scope, created, expires)
        VALUES('legacy-agent', 'mh_legacy1', 'abc123', 'write', 1000, 9999999999);
        """
    )
    conn.commit()
    conn.close()

    store = HubStore(db_path)
    try:
        keys = store.list_keys()
        assert len(keys) == 1
        assert keys[0]["name"] == "legacy-agent"
        assert keys[0]["project_mode"] == "all"
        assert keys[0]["allowed_projects"] == []
        assert keys[0]["legacy_all_projects"] is True
        assert "digest" not in keys[0]
    finally:
        store.close()


def test_scoped_key_lifecycle_and_validation(tmp_path):
    store = HubStore(tmp_path / "hub.db")
    try:
        with pytest.raises(ValueError):
            store.issue_key("empty", "read", 7, project_mode="scoped", allowed_projects=[])

        issued = store.issue_key(
            "reader-a",
            "read",
            30,
            project_mode="scoped",
            allowed_projects=["ext-a", "ext-a", "ext-b"],
        )
        tok = issued["token"]
        auth = store.authenticate_key(tok)
        assert auth is not None
        assert auth["project_mode"] == "scoped"
        assert auth["allowed_projects"] == ["ext-a", "ext-b"]
        assert auth["legacy_all_projects"] is False

        store.record_call(auth["id"])
        assert store.list_keys()[0]["calls"] == 1

        store.revoke_key(auth["id"])
        assert store.authenticate_key(tok) is None
    finally:
        store.close()


def test_audit_logging_stats_and_pruning(tmp_path):
    store = HubStore(tmp_path / "hub.db")
    try:
        k1 = store.issue_key("a1", "read", 10, project_mode="all")
        now_ts = int(time.time())
        store.log_audit(k1["id"], "bm_read", "alpha", "ok", None, 40, ts=now_ts)
        store.log_audit(k1["id"], "bm_delete", "beta", "denied", "scope_denied", 5, ts=now_ts)
        store.log_audit(
            k1["id"], "bm_search", "alpha", "upstream_error", "upstream_502", 120, ts=now_ts - 86400 * 40
        )

        rows = store.query_audit(agent_id=k1["id"], outcome="denied")
        assert len(rows) == 1
        assert rows[0]["tool"] == "bm_delete"
        assert rows[0]["reason"] == "scope_denied"

        stats = store.audit_stats()
        assert stats[k1["id"]]["total"] == 3
        assert stats[k1["id"]]["ok"] == 1
        assert stats[k1["id"]]["denied"] == 1
        assert stats[k1["id"]]["upstream_error"] == 1

        assert store.set_retention_days(30) == 30
        assert store.get_retention_days() == 30
        deleted = store.prune_audit()
        assert deleted == 1
        assert len(store.query_audit()) == 2
    finally:
        store.close()


def test_audit_protocol_classification_keeps_history_and_stats_clean(tmp_path):
    store = HubStore(tmp_path / "hub.db")
    try:
        k = store.issue_key("codex", "read", 10, project_mode="all")
        now_ts = int(time.time())
        # Historical denied row stays denied
        store.log_audit(k["id"], "server/discover", None, "denied", "method_forbidden", 2, ts=now_ts)
        # New protocol queries classified as protocol and excluded from tool stats
        store.log_audit(k["id"], "server/discover", None, "ok", "protocol_compat", 1, ts=now_ts)
        store.log_audit(k["id"], "resources/list", None, "ok", "protocol_query", 1, ts=now_ts)
        # Normal business tool call
        store.log_audit(k["id"], "bm_read", "alpha", "ok", None, 25, ts=now_ts)

        assert len(store.query_audit(category="protocol")) == 2
        assert len(store.query_audit(category="denied")) == 1
        assert len(store.query_audit(category="tool")) == 1

        stats = store.audit_stats()[k["id"]]
        assert stats["total"] == 2
        assert stats["ok"] == 1
        assert stats["denied"] == 1
        assert stats["protocol"] == 2
    finally:
        store.close()


def test_merge_revocations_prevents_resurrection(tmp_path):
    snapshot_db = tmp_path / "snapshot.db"
    current_db = tmp_path / "current.db"

    s1 = HubStore(snapshot_db)
    issued = s1.issue_key("agent-x", "write", 30, project_mode="all")
    tok = issued["token"]
    s1.close()

    # Copy snapshot to current, then revoke token in current
    current_db.write_bytes(snapshot_db.read_bytes())
    s_cur = HubStore(current_db)
    key_id = s_cur.list_keys()[0]["id"]
    s_cur.revoke_key(key_id)
    assert s_cur.authenticate_key(tok) is None
    s_cur.close()

    # Restoring snapshot_db and merging revocations from current_db keeps token revoked
    merged = merge_revocations_into(snapshot_db, current_db)
    assert merged == 1

    s_restored = HubStore(snapshot_db)
    try:
        assert s_restored.authenticate_key(tok) is None
        assert s_restored.list_keys()[0]["revoked"] is not None
    finally:
        s_restored.close()


def test_admin_password_scrypt_hashing_and_cli_reset(tmp_path, monkeypatch):
    import io
    from scripts import reset_password

    db_path = tmp_path / "hub.db"
    store = HubStore(db_path)
    try:
        assert store.has_admin_password() is False
        with pytest.raises(ValueError):
            store.set_admin_password("short")
        secret_pw = "MySuperSecretAdminPass!2027"
        tok = store.create_session()
        assert store.verify_session(tok) is True
        store.set_admin_password(secret_pw, clear_all_sessions=True)
        assert store.has_admin_password() is True
        assert store.verify_admin_password(secret_pw) is True
        assert store.verify_admin_password("wrong-password-123") is False
        # Existing sessions were invalidated on password change
        assert store.verify_session(tok) is False
    finally:
        store.close()

    # Plaintext password must NEVER appear in SQLite bytes
    assert secret_pw.encode("utf-8") not in db_path.read_bytes()

    # CLI reset via --stdin updates hash and clears active sessions
    store = HubStore(db_path, clear_sessions=False)
    active_sess = store.create_session()
    store.close()

    new_pw = "ResetViaTerminalCLI#2027"
    monkeypatch.setattr("sys.stdin", io.StringIO(new_pw + "\n"))
    assert reset_password.main(["--state-db", str(db_path), "--stdin"]) == 0
    assert new_pw.encode("utf-8") not in db_path.read_bytes()

    store = HubStore(db_path, clear_sessions=False)
    try:
        assert store.verify_admin_password(secret_pw) is False
        assert store.verify_admin_password(new_pw) is True
        assert store.verify_session(active_sess) is False
    finally:
        store.close()

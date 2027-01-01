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

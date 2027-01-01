"""Unit tests for hub.graph, hub.backup, and scripts/backup_hub.py."""

import json

import pytest

from hub.backup import read_backup_status
from hub.graph import build_graph
from hub.store import HubStore
from scripts import backup_hub


def test_build_graph_bidirectional_isolated_and_broken_links():
    entities = [
        {"id": 1, "title": "Alpha", "file_path": "alpha.md", "permalink": "alpha", "updated_at": "2027-01-01"},
        {"id": 2, "title": "Beta", "file_path": "beta.md", "permalink": "beta", "updated_at": "2027-01-01"},
        {"id": 3, "title": "Lonely", "file_path": "lonely.md", "permalink": "lonely", "updated_at": "2027-01-01"},
    ]
    relations = [
        {"id": 10, "from_id": 1, "to_id": 2, "to_name": "Beta", "relation_type": "links_to"},
        {"id": 11, "from_id": 2, "to_id": 1, "to_name": "Alpha", "relation_type": "links_to"},
        {"id": 12, "from_id": 1, "to_id": None, "to_name": "Missing Note", "relation_type": "links_to"},
    ]

    g = build_graph(entities, relations, limit=20)
    by_id = {n["id"]: n for n in g["nodes"]}
    assert by_id["e:1"]["kind"] == "note"
    assert by_id["e:1"]["bidirectional_count"] == 1
    assert by_id["e:3"]["kind"] == "isolated"
    assert by_id["broken:Missing Note"]["kind"] == "broken"

    assert g["stats"]["isolated_notes"] == 1
    assert g["stats"]["broken_links"] == 1
    assert g["stats"]["bidirectional_pairs"] == 1
    assert any(e["bidirectional"] for e in g["edges"])
    assert any(e["broken"] for e in g["edges"])


def test_build_graph_respects_limit_and_one_hop_center():
    entities = [
        {"id": i, "title": f"N{i}", "file_path": f"n{i}.md", "permalink": f"n{i}", "updated_at": "2027-01-01"}
        for i in range(1, 31)
    ]
    relations = [
        {"id": i, "from_id": 1, "to_id": i, "to_name": f"N{i}", "relation_type": "links_to"}
        for i in range(2, 20)
    ]
    g = build_graph(entities, relations, limit=10)
    assert len(g["nodes"]) <= 10
    assert g["stats"]["truncated"] is True

    hop = build_graph(entities, relations, center_id=1, limit=12)
    assert len(hop["nodes"]) == 12
    assert any(n["entity_id"] == 1 for n in hop["nodes"])


def test_read_backup_status_handles_missing_invalid_and_valid(tmp_path):
    missing = tmp_path / "none.json"
    assert read_backup_status(missing)["configured"] is False

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    assert read_backup_status(bad)["valid"] is False

    good = tmp_path / "status.json"
    good.write_text(
        json.dumps(
            {
                "version": 1,
                "last_success_at": 1798810000,
                "verified": True,
                "verified_at": 1798810005,
                "coverage": ["hub_state", "notes", "postgres"],
                "checksums": {"hub.db": "sha256:abc"},
                "notes_count": 22,
                "revoked_tokens_count": 1,
                "note": "ok",
            }
        ),
        encoding="utf-8",
    )
    res = read_backup_status(good)
    assert res["configured"] is True
    assert res["valid"] is True
    assert res["verified"] is True
    assert res["coverage"] == ["hub_state", "notes", "postgres"]


def test_backup_verify_and_revocation_safe_restore_cli(tmp_path):
    state_db = tmp_path / "live" / "hub.db"
    state_db.parent.mkdir()
    notes_dir = tmp_path / "live" / "notes"
    notes_dir.mkdir()
    (notes_dir / "hello.md").write_text("# Hello\nBody", encoding="utf-8")

    store = HubStore(state_db)
    tok = store.issue_key("agent-1", "write", 30, project_mode="all")["token"]
    key_id = store.list_keys()[0]["id"]
    store.close()

    bundle_dir = tmp_path / "bundle"
    status_file = tmp_path / "live" / "backup-status.json"

    assert (
        backup_hub.main(
            [
                "backup",
                "--state-db",
                str(state_db),
                "--notes-dir",
                str(notes_dir),
                "--out-dir",
                str(bundle_dir),
                "--status-file",
                str(status_file),
            ]
        )
        == 0
    )
    assert backup_hub.main(["verify", "--bundle", str(bundle_dir)]) == 0
    status = read_backup_status(status_file)
    assert status["verified"] is True
    assert status["notes_count"] == 1

    # Revoke token in live DB after the backup was taken
    store = HubStore(state_db)
    store.revoke_key(key_id)
    assert store.authenticate_key(tok) is None
    store.close()

    # Restore old bundle over live DB — revoked token MUST stay revoked
    restored_notes = tmp_path / "restored_notes"
    assert (
        backup_hub.main(
            [
                "restore",
                "--bundle",
                str(bundle_dir),
                "--state-db",
                str(state_db),
                "--notes-dir",
                str(restored_notes),
            ]
        )
        == 0
    )
    assert (restored_notes / "hello.md").read_text(encoding="utf-8") == "# Hello\nBody"

    store_after = HubStore(state_db)
    try:
        assert store_after.authenticate_key(tok) is None
        assert store_after.list_keys()[0]["revoked"] is not None
    finally:
        store_after.close()

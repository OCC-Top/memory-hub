#!/usr/bin/env python3
"""Restricted standalone backup, verify, and revocation-safe restore CLI for Memory Hub.

Runs outside the web container (e.g. via cron or host maintenance script).
Never embeds credentials and never resurrects revoked tokens during restore.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hub.store import merge_revocations_into


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def sqlite_online_backup(src_path: Path, dst_path: Path) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def count_revoked_tokens(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM agents WHERE revoked IS NOT NULL"
        ).fetchone()
        return int(row[0] if row else 0)
    finally:
        conn.close()


def sqlite_integrity_ok(db_path: Path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")
    finally:
        conn.close()


def cmd_backup(args: argparse.Namespace) -> int:
    state_db = Path(args.state_db)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    coverage: list[str] = []
    checksums: dict[str, str] = {}

    # 1. Consistent SQLite online backup
    hub_backup = out_dir / "hub.db"
    sqlite_online_backup(state_db, hub_backup)
    if not sqlite_integrity_ok(hub_backup):
        raise RuntimeError("Backed up hub.db failed integrity_check")
    coverage.append("hub_state")
    checksums["hub.db"] = sha256_file(hub_backup)
    revoked_count = count_revoked_tokens(hub_backup)

    # 2. Optional notes directory backup with per-file checksums
    notes_count = None
    if args.notes_dir:
        notes_src = Path(args.notes_dir)
        notes_dst = out_dir / "notes"
        if notes_dst.exists():
            shutil.rmtree(notes_dst)
        notes_manifest: dict[str, str] = {}
        for f in sorted(notes_src.rglob("*")):
            if f.is_file():
                rel = f.relative_to(notes_src).as_posix()
                target = notes_dst / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target)
                notes_manifest[rel] = sha256_file(target)
        manifest_path = out_dir / "notes-manifest.json"
        manifest_path.write_text(
            json.dumps(notes_manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        checksums["notes-manifest.json"] = sha256_file(manifest_path)
        coverage.append("notes")
        notes_count = sum(1 for k in notes_manifest if k.lower().endswith(".md"))

    # 3. Optional PostgreSQL dump artifact (already produced by restricted db dump)
    if args.pg_dump_file:
        pg_src = Path(args.pg_dump_file)
        pg_dst = out_dir / pg_src.name
        shutil.copy2(pg_src, pg_dst)
        checksums[pg_src.name] = sha256_file(pg_dst)
        coverage.append("postgres")

    ts = int(time.time())
    manifest = {
        "version": 1,
        "last_success_at": ts,
        "verified": True,
        "verified_at": ts,
        "coverage": coverage,
        "checksums": checksums,
        "notes_count": notes_count,
        "revoked_tokens_count": revoked_count,
        "note": args.note or "ok",
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if args.status_file:
        status_path = Path(args.status_file)
        status_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = status_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, status_path)

    print(json.dumps({"ok": True, "bundle": str(out_dir), "coverage": coverage}))
    return 0


def verify_bundle(bundle_dir: Path) -> dict:
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError("Missing manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checksums = manifest.get("checksums") or {}
    for rel, expected in checksums.items():
        fp = bundle_dir / rel
        if not fp.exists():
            raise RuntimeError(f"Missing artifact: {rel}")
        actual = sha256_file(fp)
        if actual != expected:
            raise RuntimeError(f"Checksum mismatch for {rel}")
    hub_db = bundle_dir / "hub.db"
    if hub_db.exists() and not sqlite_integrity_ok(hub_db):
        raise RuntimeError("hub.db integrity check failed")
    notes_manifest_path = bundle_dir / "notes-manifest.json"
    if notes_manifest_path.exists():
        notes_manifest = json.loads(notes_manifest_path.read_text(encoding="utf-8"))
        for rel, expected in notes_manifest.items():
            fp = bundle_dir / "notes" / rel
            if not fp.exists() or sha256_file(fp) != expected:
                raise RuntimeError(f"Note checksum mismatch: {rel}")
    return manifest


def cmd_verify(args: argparse.Namespace) -> int:
    manifest = verify_bundle(Path(args.bundle))
    print(json.dumps({"ok": True, "verified": True, "coverage": manifest.get("coverage", [])}))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    bundle_dir = Path(args.bundle)
    verify_bundle(bundle_dir)

    state_target = Path(args.state_db)
    state_target.parent.mkdir(parents=True, exist_ok=True)
    staged_db = state_target.with_suffix(".restoring")
    shutil.copy2(bundle_dir / "hub.db", staged_db)

    preserved_sources: list[Path] = []
    if args.preserve_revocations_from:
        preserved_sources.append(Path(args.preserve_revocations_from))
    if state_target.exists():
        preserved_sources.append(state_target)

    merged_revocations = 0
    for src in preserved_sources:
        if src.exists():
            merged_revocations += merge_revocations_into(staged_db, src)

    if not sqlite_integrity_ok(staged_db):
        staged_db.unlink(missing_ok=True)
        raise RuntimeError("Restored hub.db failed integrity_check")
    os.replace(staged_db, state_target)

    restored_notes = 0
    if args.notes_dir and (bundle_dir / "notes").exists():
        notes_target = Path(args.notes_dir)
        notes_target.mkdir(parents=True, exist_ok=True)
        notes_manifest = json.loads(
            (bundle_dir / "notes-manifest.json").read_text(encoding="utf-8")
        )
        for rel, expected in notes_manifest.items():
            src_file = bundle_dir / "notes" / rel
            dst_file = notes_target / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            if sha256_file(dst_file) != expected:
                raise RuntimeError(f"Restored note checksum mismatch: {rel}")
            restored_notes += 1

    print(
        json.dumps(
            {
                "ok": True,
                "state_db": str(state_target),
                "merged_revocations": merged_revocations,
                "restored_notes": restored_notes,
            }
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Memory Hub backup/verify/restore CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified backup bundle")
    p_bak.add_argument("--state-db", required=True)
    p_bak.add_argument("--out-dir", required=True)
    p_bak.add_argument("--notes-dir")
    p_bak.add_argument("--pg-dump-file")
    p_bak.add_argument("--status-file")
    p_bak.add_argument("--note", default="ok")
    p_bak.set_defaults(func=cmd_backup)

    p_ver = sub.add_parser("verify", help="Verify checksums and SQLite integrity")
    p_ver.add_argument("--bundle", required=True)
    p_ver.set_defaults(func=cmd_verify)

    p_res = sub.add_parser("restore", help="Restore bundle while preserving revocations")
    p_res.add_argument("--bundle", required=True)
    p_res.add_argument("--state-db", required=True)
    p_res.add_argument("--notes-dir")
    p_res.add_argument("--preserve-revocations-from")
    p_res.set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

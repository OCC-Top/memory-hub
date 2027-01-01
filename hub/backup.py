"""Read-only backup status manifest reader for Memory Hub V1.1."""

from __future__ import annotations

import json
from pathlib import Path


def read_backup_status(path: str | Path) -> dict:
    """Read a backup status manifest produced by an external restricted backup task."""
    p = Path(path)
    if not p.exists():
        return {"configured": False, "valid": False}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("manifest root must be an object")
    except Exception:
        return {"configured": True, "valid": False, "error": "备份状态清单格式无效"}

    coverage = data.get("coverage")
    if not isinstance(coverage, list):
        coverage = []
    checksums = data.get("checksums")
    if not isinstance(checksums, dict):
        checksums = {}

    return {
        "configured": True,
        "valid": True,
        "version": data.get("version", 1),
        "last_success_at": data.get("last_success_at"),
        "verified": bool(data.get("verified", False)),
        "verified_at": data.get("verified_at"),
        "coverage": [str(x) for x in coverage],
        "checksums_count": len(checksums),
        "notes_count": data.get("notes_count"),
        "revoked_tokens_count": data.get("revoked_tokens_count"),
        "note": str(data.get("note", ""))[:160],
    }

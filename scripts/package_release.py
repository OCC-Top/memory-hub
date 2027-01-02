#!/usr/bin/env python3
"""Package a Memory Hub release bundle containing pre-built UI, installer, and SHA256SUMS."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INCLUDE_PATHS = [
    "app.py",
    "hub",
    "scripts",
    "dist",
    "Dockerfile",
    "compose.example.yaml",
    "install.sh",
    "requirements.txt",
    "package.json",
    "LICENSE",
    "README.md",
    "README.en.md",
    "README.fr.md",
    "docs/DEVELOPMENT.md",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def should_skip(path: Path) -> bool:
    return any(
        part in ("__pycache__", ".pytest_cache", "node_modules", ".venv", ".git")
        or part.endswith(".pyc")
        for part in path.parts
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Memory Hub release artifacts.")
    parser.add_argument("--version", required=True, help="Release tag (e.g. v1.1.3)")
    parser.add_argument("--out-dir", required=True, help="Output directory")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not (ROOT / "dist" / "index.html").is_file():
        raise SystemExit("dist/index.html missing — run `npm run build` first.")

    archive_name = f"memory-hub-{args.version}.tar.gz"
    archive_path = out_dir / archive_name
    prefix = f"memory-hub-{args.version}"

    with tarfile.open(archive_path, "w:gz") as tar:
        for rel in INCLUDE_PATHS:
            full = ROOT / rel
            if not full.exists():
                raise SystemExit(f"Required release file missing: {rel}")
            if full.is_file():
                tar.add(full, arcname=f"{prefix}/{rel}")
            else:
                for item in sorted(full.rglob("*")):
                    if item.is_file() and not should_skip(item.relative_to(ROOT)):
                        arc = f"{prefix}/{item.relative_to(ROOT).as_posix()}"
                        tar.add(item, arcname=arc)

    installer_copy = out_dir / "install.sh"
    shutil.copy2(ROOT / "install.sh", installer_copy)
    installer_copy.chmod(0o755)

    sums_lines = [
        f"{sha256_file(archive_path)}  {archive_name}",
        f"{sha256_file(installer_copy)}  install.sh",
    ]
    (out_dir / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

    print(f"Built {archive_path} ({archive_path.stat().st_size} bytes)")
    print(f"Copied {installer_copy}")
    print(f"Wrote {out_dir / 'SHA256SUMS.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

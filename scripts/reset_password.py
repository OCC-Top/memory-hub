#!/usr/bin/env python3
"""Reset the Memory Hub administrator password (stores scrypt hash only, never plaintext).

Usage inside container:
    docker exec -it memory-hub python scripts/reset_password.py
    docker exec -it memory-hub python scripts/reset_password.py --generate

Usage on host:
    python3 scripts/reset_password.py --state-db ./data/hub.db
"""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hub.store import MIN_PASSWORD_LEN, HubStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reset the Memory Hub administrator password (stored as scrypt hash)."
    )
    parser.add_argument(
        "--state-db",
        default=os.getenv("STATE_DB", "/state/hub.db"),
        help="Path to hub.db (default: $STATE_DB or /state/hub.db)",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--generate",
        action="store_true",
        help="Generate a random high-entropy password and print it once",
    )
    group.add_argument(
        "--stdin",
        action="store_true",
        help="Read the new password from stdin (non-interactive)",
    )
    args = parser.parse_args(argv)

    if args.generate:
        new_pw = secrets.token_urlsafe(24)
    elif args.stdin:
        new_pw = sys.stdin.read().strip()
    else:
        first = getpass.getpass(f"New admin password (min {MIN_PASSWORD_LEN} chars): ")
        if len(first) < MIN_PASSWORD_LEN:
            print(
                f"Error: password must be at least {MIN_PASSWORD_LEN} characters.",
                file=sys.stderr,
            )
            return 1
        second = getpass.getpass("Confirm new admin password: ")
        if first != second:
            print("Error: passwords do not match.", file=sys.stderr)
            return 1
        new_pw = first

    if len(new_pw) < MIN_PASSWORD_LEN or len(new_pw) > 256:
        print(
            f"Error: password length must be between {MIN_PASSWORD_LEN} and 256 characters.",
            file=sys.stderr,
        )
        return 1

    store = HubStore(args.state_db, clear_sessions=False)
    try:
        store.set_admin_password(new_pw, clear_all_sessions=True)
    finally:
        store.close()

    if args.generate:
        print(f"Generated new admin password (shown once): {new_pw}")
    print("Admin password updated (scrypt hash saved) and all active sessions cleared.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

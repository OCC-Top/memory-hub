"""SQLite state store: agents, sessions, audit logs, retention, and revocation-safe restore."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path


MIN_PASSWORD_LEN = 12
SCRYPT_N = 1 << 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

DEFAULT_MIN_SIMILARITY = 0.38
PROTOCOL_METHODS = ("server/discover", "resources/list", "resources/templates/list")


def classify_audit_row(tool: str, outcome: str) -> str:
    """Classify an audit row without modifying historical database records."""
    if outcome == "denied":
        return "denied"
    if outcome == "ok" and tool in PROTOCOL_METHODS:
        return "protocol"
    return "tool"

EMBEDDING_MODELS = [
    {
        "id": "minilm-l12",
        "model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "label": "MiniLM-L12-v2",
        "dimensions": 384,
        "ram_hint": "0.5–1 GB",
        "disk_mb": 470,
        "recommended_min_similarity": 0.38,
    },
    {
        "id": "mpnet-base",
        "model": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        "label": "paraphrase-multilingual-mpnet-base-v2",
        "dimensions": 768,
        "ram_hint": "1.2–2 GB",
        "disk_mb": 1100,
        "recommended_min_similarity": 0.42,
    },
    {
        "id": "multilingual-e5-large",
        "model": "intfloat/multilingual-e5-large",
        "label": "intfloat/multilingual-e5-large",
        "dimensions": 1024,
        "ram_hint": "2.5–4 GB",
        "disk_mb": 2240,
        "recommended_min_similarity": 0.72,
    },
]
EMBEDDING_MODEL_NAMES = {m["model"] for m in EMBEDDING_MODELS}
EMBEDDING_BY_DIMS = {m["dimensions"]: m["model"] for m in EMBEDDING_MODELS}


def now() -> int:
    return int(time.time())


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a random 16-byte salt (never plaintext)."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"密码长度至少需要 {MIN_PASSWORD_LEN} 个字符")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=64 * 1024 * 1024,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Constant-time verification against a stored scrypt hash."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=128 * 1024 * 1024,
            dklen=len(expected),
        )
    except (ValueError, OverflowError):
        return False
    return secrets.compare_digest(derived, expected)


class HubStore:
    def __init__(self, db_path: str | Path, *, clear_sessions: bool = True):
        self.db_path = str(db_path)
        self.db = sqlite3.connect(
            self.db_path, isolation_level=None, check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        self._init_schema(clear_sessions=clear_sessions)

    def close(self) -> None:
        self.db.close()

    def _init_schema(self, *, clear_sessions: bool) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS agents(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                prefix TEXT NOT NULL,
                digest TEXT UNIQUE NOT NULL,
                scope TEXT NOT NULL,
                created INTEGER NOT NULL,
                expires INTEGER NOT NULL,
                revoked INTEGER,
                used INTEGER,
                calls INTEGER DEFAULT 0,
                project_mode TEXT NOT NULL DEFAULT 'all',
                allowed_projects TEXT NOT NULL DEFAULT '[]',
                legacy_all_projects INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sessions(
                digest TEXT PRIMARY KEY,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_logs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                agent_id INTEGER,
                tool TEXT NOT NULL,
                project TEXT,
                outcome TEXT NOT NULL,
                reason TEXT,
                duration_ms INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS ix_audit_logs_ts ON audit_logs(ts);
            CREATE INDEX IF NOT EXISTS ix_audit_logs_agent_id ON audit_logs(agent_id);
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oauth_clients(
                client_id TEXT PRIMARY KEY,
                client_secret_digest TEXT,
                client_name TEXT NOT NULL,
                redirect_uris TEXT NOT NULL,
                token_endpoint_auth_method TEXT NOT NULL DEFAULT 'none',
                created INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oauth_codes(
                code_digest TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                redirect_uri TEXT NOT NULL,
                code_challenge TEXT NOT NULL,
                resource TEXT NOT NULL,
                scope TEXT NOT NULL,
                project_mode TEXT NOT NULL,
                allowed_projects TEXT NOT NULL,
                refresh_ttl_days INTEGER NOT NULL DEFAULT 30,
                expires INTEGER NOT NULL,
                used INTEGER
            );
            CREATE INDEX IF NOT EXISTS ix_oauth_codes_expires ON oauth_codes(expires);
            CREATE TABLE IF NOT EXISTS oauth_refresh_tokens(
                token_digest TEXT PRIMARY KEY,
                family_id TEXT NOT NULL,
                agent_id INTEGER NOT NULL,
                client_id TEXT NOT NULL,
                resource TEXT NOT NULL,
                created INTEGER NOT NULL,
                expires INTEGER NOT NULL,
                used INTEGER,
                revoked INTEGER
            );
            CREATE INDEX IF NOT EXISTS ix_oauth_rt_family ON oauth_refresh_tokens(family_id);
            CREATE INDEX IF NOT EXISTS ix_oauth_rt_agent ON oauth_refresh_tokens(agent_id);
            """
        )
        cols = {
            row["name"]
            for row in self.db.execute("PRAGMA table_info(agents)").fetchall()
        }
        migrated_from_v1 = False
        if "project_mode" not in cols:
            self.db.execute(
                "ALTER TABLE agents ADD COLUMN project_mode TEXT NOT NULL DEFAULT 'all'"
            )
            migrated_from_v1 = True
        if "allowed_projects" not in cols:
            self.db.execute(
                "ALTER TABLE agents ADD COLUMN allowed_projects TEXT NOT NULL DEFAULT '[]'"
            )
        if "legacy_all_projects" not in cols:
            self.db.execute(
                "ALTER TABLE agents ADD COLUMN legacy_all_projects INTEGER NOT NULL DEFAULT 0"
            )
            migrated_from_v1 = True
        if "auth_type" not in cols:
            self.db.execute(
                "ALTER TABLE agents ADD COLUMN auth_type TEXT NOT NULL DEFAULT 'manual'"
            )
        if "oauth_client_id" not in cols:
            self.db.execute(
                "ALTER TABLE agents ADD COLUMN oauth_client_id TEXT"
            )
        if migrated_from_v1:
            self.db.execute(
                "UPDATE agents SET legacy_all_projects=1 WHERE project_mode='all'"
            )
        if clear_sessions:
            self.db.execute("DELETE FROM sessions")

    # --- Sessions ---

    def create_session(self, ttl_seconds: int = 28800) -> str:
        token = secrets.token_urlsafe(36)
        ts = now()
        self.db.execute("DELETE FROM sessions WHERE expires<=?", (ts,))
        self.db.execute(
            "INSERT INTO sessions(digest, expires) VALUES(?, ?)",
            (digest(token), ts + ttl_seconds),
        )
        return token

    def verify_session(self, token: str) -> bool:
        if not token:
            return False
        row = self.db.execute(
            "SELECT 1 FROM sessions WHERE digest=? AND expires>?",
            (digest(token), now()),
        ).fetchone()
        return row is not None

    def delete_session(self, token: str) -> None:
        if not token:
            return
        self.db.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))

    def clear_sessions(self) -> None:
        self.db.execute("DELETE FROM sessions")

    # --- Admin Password (scrypt hash only, never plaintext) ---

    def has_admin_password(self) -> bool:
        row = self.db.execute(
            "SELECT value FROM settings WHERE key='admin_password_hash'"
        ).fetchone()
        return bool(row and str(row["value"]).startswith("scrypt$"))

    def set_admin_password(self, password: str, *, clear_all_sessions: bool = True) -> None:
        hashed = hash_password(password)
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES('admin_password_hash', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (hashed,),
        )
        if clear_all_sessions:
            self.clear_sessions()

    def set_admin_password_hash(
        self, stored_hash: str, *, clear_all_sessions: bool = True
    ) -> None:
        if not stored_hash or not stored_hash.startswith("scrypt$"):
            raise ValueError("Invalid scrypt hash format")
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES('admin_password_hash', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (stored_hash,),
        )
        if clear_all_sessions:
            self.clear_sessions()

    def verify_admin_password(self, password: str) -> bool:
        row = self.db.execute(
            "SELECT value FROM settings WHERE key='admin_password_hash'"
        ).fetchone()
        if not row:
            return False
        return verify_password(password, str(row["value"]))

    # --- Agent Keys ---

    @staticmethod
    def _decode_projects(raw: str | None) -> list[str]:
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
        return [str(x) for x in parsed if isinstance(x, str) and x]

    def issue_key(
        self,
        name: str,
        scope: str,
        days: int,
        project_mode: str = "scoped",
        allowed_projects: list[str] | None = None,
    ) -> dict:
        if project_mode not in ("all", "scoped"):
            raise ValueError("Invalid project_mode")
        projects: list[str] = []
        if project_mode == "scoped":
            projects = list(
                dict.fromkeys(
                    p.strip()
                    for p in (allowed_projects or [])
                    if isinstance(p, str) and p.strip()
                )
            )
            if not projects:
                raise ValueError("Scoped key requires at least one allowed project")
        token = "mh_" + secrets.token_urlsafe(32)
        ts = now()
        cur = self.db.execute(
            """
            INSERT INTO agents(
                name, prefix, digest, scope, created, expires,
                project_mode, allowed_projects, legacy_all_projects
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                name,
                token[:10],
                digest(token),
                scope,
                ts,
                ts + 86400 * days,
                project_mode,
                json.dumps(projects, ensure_ascii=False),
            ),
        )
        return {"id": cur.lastrowid, "token": token}

    def list_keys(self) -> list[dict]:
        rows = self.db.execute(
            """
            SELECT id, name, prefix, scope, created, expires, revoked, used, calls,
                   project_mode, allowed_projects, legacy_all_projects,
                   auth_type, oauth_client_id
            FROM agents ORDER BY id DESC
            """
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["allowed_projects"] = self._decode_projects(item["allowed_projects"])
            item["legacy_all_projects"] = bool(item["legacy_all_projects"])
            result.append(item)
        return result

    def authenticate_key(self, token: str) -> dict | None:
        if not token:
            return None
        row = self.db.execute(
            """
            SELECT id, name, scope, project_mode, allowed_projects, legacy_all_projects
            FROM agents
            WHERE digest=? AND revoked IS NULL AND expires>?
            """,
            (digest(token), now()),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["allowed_projects"] = self._decode_projects(item["allowed_projects"])
        item["legacy_all_projects"] = bool(item["legacy_all_projects"])
        return item

    def revoke_key(self, key_id: int) -> None:
        ts = now()
        self.db.execute(
            "UPDATE agents SET revoked=? WHERE id=? AND revoked IS NULL",
            (ts, key_id),
        )
        self.db.execute(
            "UPDATE oauth_refresh_tokens SET revoked=? WHERE agent_id=? AND revoked IS NULL",
            (ts, key_id),
        )

    def get_key(self, key_id: int) -> dict | None:
        row = self.db.execute(
            """
            SELECT id, name, prefix, scope, created, expires, revoked, used, calls,
                   project_mode, allowed_projects, legacy_all_projects,
                   auth_type, oauth_client_id
            FROM agents WHERE id=?
            """,
            (key_id,),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["allowed_projects"] = self._decode_projects(item["allowed_projects"])
        item["legacy_all_projects"] = bool(item["legacy_all_projects"])
        return item

    def update_key(
        self,
        key_id: int,
        *,
        name: str | None = None,
        scope: str | None = None,
        project_mode: str | None = None,
        allowed_projects: list[str] | None = None,
        extend_days: int = 0,
        rotate: bool = False,
    ) -> dict | None:
        row = self.db.execute(
            """
            SELECT id, name, prefix, digest, scope, expires, revoked,
                   project_mode, allowed_projects, legacy_all_projects
            FROM agents WHERE id=?
            """,
            (key_id,),
        ).fetchone()
        if not row:
            return None
        if row["revoked"] is not None:
            raise PermissionError("已撤销的令牌无法修改")

        new_name = name.strip() if isinstance(name, str) and name.strip() else row["name"]
        new_scope = scope if scope is not None else row["scope"]
        if new_scope not in ("read", "write"):
            raise ValueError("Invalid scope")

        new_mode = project_mode if project_mode is not None else row["project_mode"]
        if new_mode not in ("all", "scoped"):
            raise ValueError("Invalid project_mode")

        current_projects = self._decode_projects(row["allowed_projects"])
        if new_mode == "all":
            new_projects: list[str] = []
        else:
            raw_list = allowed_projects if allowed_projects is not None else current_projects
            new_projects = list(
                dict.fromkeys(
                    p.strip() for p in raw_list if isinstance(p, str) and p.strip()
                )
            )
            if not new_projects:
                raise ValueError("Scoped key requires at least one allowed project")

        new_expires = int(row["expires"])
        if extend_days > 0:
            new_expires = max(new_expires, now()) + int(extend_days) * 86400

        new_legacy = int(row["legacy_all_projects"])
        if project_mode is not None or allowed_projects is not None or rotate:
            new_legacy = 0

        new_prefix = row["prefix"]
        new_digest = row["digest"]
        new_token: str | None = None
        if rotate:
            new_token = "mh_" + secrets.token_urlsafe(32)
            new_prefix = new_token[:10]
            new_digest = digest(new_token)

        self.db.execute(
            """
            UPDATE agents
            SET name=?, prefix=?, digest=?, scope=?, expires=?,
                project_mode=?, allowed_projects=?, legacy_all_projects=?
            WHERE id=?
            """,
            (
                new_name,
                new_prefix,
                new_digest,
                new_scope,
                new_expires,
                new_mode,
                json.dumps(new_projects, ensure_ascii=False),
                new_legacy,
                key_id,
            ),
        )
        return {"key": self.get_key(key_id), "token": new_token}

    def purge_revoked_key(self, key_id: int) -> str:
        row = self.db.execute(
            "SELECT id, revoked FROM agents WHERE id=?", (key_id,)
        ).fetchone()
        if not row:
            return "not_found"
        if row["revoked"] is None:
            return "not_revoked"
        self.db.execute(
            "DELETE FROM oauth_refresh_tokens WHERE agent_id=?", (key_id,)
        )
        self.db.execute(
            "DELETE FROM agents WHERE id=? AND revoked IS NOT NULL", (key_id,)
        )
        return "deleted"

    # --- OAuth 2.1 Clients, Codes & Rotating Refresh Tokens ---

    def register_oauth_client(
        self,
        client_name: str,
        redirect_uris: list[str],
        token_endpoint_auth_method: str = "none",
        *,
        max_clients: int = 100,
    ) -> dict:
        if token_endpoint_auth_method not in (
            "none",
            "client_secret_basic",
            "client_secret_post",
        ):
            raise ValueError("Unsupported token_endpoint_auth_method")
        if not redirect_uris:
            raise ValueError("At least one redirect_uri is required")
        count = self.db.execute("SELECT count(*) FROM oauth_clients").fetchone()[0]
        if count >= max_clients:
            raise OverflowError("Maximum registered OAuth clients reached")
        safe_name = (client_name or "MCP Client").strip()[:64] or "MCP Client"
        client_id = "mhc_" + secrets.token_urlsafe(18)
        client_secret: str | None = None
        secret_digest: str | None = None
        if token_endpoint_auth_method != "none":
            client_secret = "mhs_" + secrets.token_urlsafe(32)
            secret_digest = digest(client_secret)
        ts = now()
        self.db.execute(
            """
            INSERT INTO oauth_clients(
                client_id, client_secret_digest, client_name,
                redirect_uris, token_endpoint_auth_method, created
            ) VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                client_id,
                secret_digest,
                safe_name,
                json.dumps(list(dict.fromkeys(redirect_uris)), ensure_ascii=False),
                token_endpoint_auth_method,
                ts,
            ),
        )
        result = {
            "client_id": client_id,
            "client_name": safe_name,
            "redirect_uris": list(dict.fromkeys(redirect_uris)),
            "token_endpoint_auth_method": token_endpoint_auth_method,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "client_id_issued_at": ts,
        }
        if client_secret is not None:
            result["client_secret"] = client_secret
        return result

    def get_oauth_client(self, client_id: str) -> dict | None:
        if not client_id:
            return None
        row = self.db.execute(
            """
            SELECT client_id, client_secret_digest, client_name,
                   redirect_uris, token_endpoint_auth_method, created
            FROM oauth_clients WHERE client_id=?
            """,
            (client_id,),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["redirect_uris"] = self._decode_projects(item["redirect_uris"])
        return item

    @staticmethod
    def verify_oauth_client_secret(client: dict, client_secret: str | None) -> bool:
        method = client.get("token_endpoint_auth_method", "none")
        if method == "none":
            return True
        expected = client.get("client_secret_digest")
        if not expected or not client_secret:
            return False
        return secrets.compare_digest(expected, digest(client_secret))

    def create_oauth_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        resource: str,
        scope: str,
        project_mode: str,
        allowed_projects: list[str],
        refresh_ttl_days: int = 30,
        ttl_seconds: int = 120,
    ) -> str:
        if scope not in ("read", "write"):
            raise ValueError("Invalid scope")
        if project_mode not in ("all", "scoped"):
            raise ValueError("Invalid project_mode")
        projects: list[str] = []
        if project_mode == "scoped":
            projects = list(
                dict.fromkeys(
                    p.strip() for p in allowed_projects if isinstance(p, str) and p.strip()
                )
            )
            if not projects:
                raise ValueError("Scoped grant requires at least one project")
        ts = now()
        self.db.execute("DELETE FROM oauth_codes WHERE expires<=?", (ts,))
        code = "mho_" + secrets.token_urlsafe(32)
        self.db.execute(
            """
            INSERT INTO oauth_codes(
                code_digest, client_id, redirect_uri, code_challenge, resource,
                scope, project_mode, allowed_projects, refresh_ttl_days, expires
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest(code),
                client_id,
                redirect_uri,
                code_challenge,
                resource,
                scope,
                project_mode,
                json.dumps(projects, ensure_ascii=False),
                max(1, min(365, int(refresh_ttl_days))),
                ts + ttl_seconds,
            ),
        )
        return code

    def consume_oauth_code(
        self, code: str, client_id: str, redirect_uri: str
    ) -> dict | None:
        if not code:
            return None
        ts = now()
        row = self.db.execute(
            """
            SELECT code_digest, client_id, redirect_uri, code_challenge, resource,
                   scope, project_mode, allowed_projects, refresh_ttl_days, expires, used
            FROM oauth_codes WHERE code_digest=?
            """,
            (digest(code),),
        ).fetchone()
        if not row:
            return None
        if row["used"] is not None or row["expires"] <= ts:
            return None
        if row["client_id"] != client_id or row["redirect_uri"] != redirect_uri:
            return None
        self.db.execute(
            "UPDATE oauth_codes SET used=? WHERE code_digest=? AND used IS NULL",
            (ts, row["code_digest"]),
        )
        item = dict(row)
        item["allowed_projects"] = self._decode_projects(item["allowed_projects"])
        return item

    def issue_oauth_tokens(
        self,
        *,
        client_id: str,
        client_name: str,
        scope: str,
        project_mode: str,
        allowed_projects: list[str],
        resource: str,
        access_ttl: int = 3600,
        refresh_ttl_days: int = 30,
    ) -> dict:
        ts = now()
        access_token = "mh_" + secrets.token_urlsafe(32)
        refresh_token = "mhr_" + secrets.token_urlsafe(32)
        family_id = "mhf_" + secrets.token_urlsafe(16)
        safe_name = (client_name or "MCP Client").strip()[:64] or "MCP Client"
        cur = self.db.execute(
            """
            INSERT INTO agents(
                name, prefix, digest, scope, created, expires,
                project_mode, allowed_projects, legacy_all_projects,
                auth_type, oauth_client_id
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, 'oauth', ?)
            """,
            (
                safe_name,
                access_token[:10],
                digest(access_token),
                scope,
                ts,
                ts + access_ttl,
                project_mode,
                json.dumps(allowed_projects, ensure_ascii=False),
                client_id,
            ),
        )
        agent_id = cur.lastrowid
        self.db.execute(
            """
            INSERT INTO oauth_refresh_tokens(
                token_digest, family_id, agent_id, client_id, resource,
                created, expires
            ) VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest(refresh_token),
                family_id,
                agent_id,
                client_id,
                resource,
                ts,
                ts + max(1, min(365, int(refresh_ttl_days))) * 86400,
            ),
        )
        return {
            "agent_id": agent_id,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_in": access_ttl,
            "scope": "mcp:write" if scope == "write" else "mcp:read",
        }

    def rotate_oauth_refresh_token(
        self, refresh_token: str, client_id: str, *, access_ttl: int = 3600
    ) -> dict | None:
        if not refresh_token:
            return None
        ts = now()
        row = self.db.execute(
            """
            SELECT token_digest, family_id, agent_id, client_id, resource, expires, used, revoked
            FROM oauth_refresh_tokens WHERE token_digest=?
            """,
            (digest(refresh_token),),
        ).fetchone()
        if not row or row["client_id"] != client_id:
            return None
        # Replay or post-revocation reuse invalidates the entire family immediately.
        if row["used"] is not None or row["revoked"] is not None:
            self.db.execute(
                "UPDATE oauth_refresh_tokens SET revoked=? WHERE family_id=? AND revoked IS NULL",
                (ts, row["family_id"]),
            )
            self.revoke_key(row["agent_id"])
            return None
        agent = self.db.execute(
            "SELECT id, scope, revoked FROM agents WHERE id=?",
            (row["agent_id"],),
        ).fetchone()
        if row["expires"] <= ts or not agent or agent["revoked"] is not None:
            self.db.execute(
                "UPDATE oauth_refresh_tokens SET revoked=? WHERE family_id=? AND revoked IS NULL",
                (ts, row["family_id"]),
            )
            return None

        new_access = "mh_" + secrets.token_urlsafe(32)
        new_refresh = "mhr_" + secrets.token_urlsafe(32)
        self.db.execute(
            "UPDATE oauth_refresh_tokens SET used=? WHERE token_digest=?",
            (ts, row["token_digest"]),
        )
        self.db.execute(
            "UPDATE agents SET prefix=?, digest=?, expires=? WHERE id=?",
            (new_access[:10], digest(new_access), ts + access_ttl, row["agent_id"]),
        )
        self.db.execute(
            """
            INSERT INTO oauth_refresh_tokens(
                token_digest, family_id, agent_id, client_id, resource,
                created, expires
            ) VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest(new_refresh),
                row["family_id"],
                row["agent_id"],
                client_id,
                row["resource"],
                ts,
                row["expires"],
            ),
        )
        return {
            "access_token": new_access,
            "refresh_token": new_refresh,
            "expires_in": access_ttl,
            "scope": "mcp:write" if agent["scope"] == "write" else "mcp:read",
        }

    def revoke_oauth_token(self, token: str) -> bool:
        if not token:
            return False
        d = digest(token)
        agent_row = self.db.execute(
            "SELECT id FROM agents WHERE digest=?", (d,)
        ).fetchone()
        if agent_row:
            self.revoke_key(agent_row["id"])
            return True
        rt_row = self.db.execute(
            "SELECT agent_id, family_id FROM oauth_refresh_tokens WHERE token_digest=?",
            (d,),
        ).fetchone()
        if rt_row:
            ts = now()
            self.db.execute(
                "UPDATE oauth_refresh_tokens SET revoked=? WHERE family_id=? AND revoked IS NULL",
                (ts, rt_row["family_id"]),
            )
            self.revoke_key(rt_row["agent_id"])
            return True
        return False

    def record_call(self, key_id: int) -> None:
        self.db.execute(
            "UPDATE agents SET calls=calls+1, used=? WHERE id=?",
            (now(), key_id),
        )

    # --- Audit Logs & Stats ---

    def log_audit(
        self,
        agent_id: int | None,
        tool: str,
        project: str | None,
        outcome: str,
        reason: str | None,
        duration_ms: int,
        *,
        ts: int | None = None,
    ) -> None:
        if outcome not in ("ok", "denied", "upstream_error"):
            raise ValueError("Invalid audit outcome")
        clean_reason = (reason or "")[:64] or None
        clean_tool = (tool or "unknown")[:64]
        clean_project = (project or "")[:256] or None
        self.db.execute(
            """
            INSERT INTO audit_logs(ts, agent_id, tool, project, outcome, reason, duration_ms)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts if ts is not None else now(),
                agent_id,
                clean_tool,
                clean_project,
                outcome,
                clean_reason,
                max(0, int(duration_ms)),
            ),
        )

    def query_audit(
        self,
        *,
        agent_id: int | None = None,
        tool: str | None = None,
        project: str | None = None,
        outcome: str | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        clauses = []
        params: list = []
        if agent_id is not None:
            clauses.append("l.agent_id = ?")
            params.append(agent_id)
        if tool:
            clauses.append("l.tool = ?")
            params.append(tool)
        if project:
            clauses.append("l.project = ?")
            params.append(project)
        if outcome:
            clauses.append("l.outcome = ?")
            params.append(outcome)
        placeholders = ",".join("?" for _ in PROTOCOL_METHODS)
        if category == "denied":
            clauses.append("l.outcome = 'denied'")
        elif category == "protocol":
            clauses.append(f"l.outcome = 'ok' AND l.tool IN ({placeholders})")
            params.extend(PROTOCOL_METHODS)
        elif category == "tool":
            clauses.append(
                f"l.outcome != 'denied' AND NOT (l.outcome = 'ok' AND l.tool IN ({placeholders}))"
            )
            params.extend(PROTOCOL_METHODS)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        safe_limit = max(1, min(int(limit), 1000))
        safe_offset = max(0, int(offset))
        rows = self.db.execute(
            f"""
            SELECT l.id, l.ts, l.agent_id, a.name AS agent_name, a.prefix AS agent_prefix,
                   l.tool, l.project, l.outcome, l.reason, l.duration_ms
            FROM audit_logs l
            LEFT JOIN agents a ON a.id = l.agent_id
            {where}
            ORDER BY l.id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, safe_limit, safe_offset),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["category"] = classify_audit_row(item["tool"], item["outcome"])
            result.append(item)
        return result

    def audit_stats(self) -> dict[int, dict]:
        placeholders = ",".join("?" for _ in PROTOCOL_METHODS)
        rows = self.db.execute(
            f"""
            SELECT agent_id,
                   SUM(CASE WHEN NOT (outcome='ok' AND tool IN ({placeholders})) THEN 1 ELSE 0 END) AS total,
                   SUM(CASE WHEN outcome='ok' AND tool NOT IN ({placeholders}) THEN 1 ELSE 0 END) AS ok,
                   SUM(CASE WHEN outcome='denied' THEN 1 ELSE 0 END) AS denied,
                   SUM(CASE WHEN outcome='upstream_error' THEN 1 ELSE 0 END) AS upstream_error,
                   SUM(CASE WHEN outcome='ok' AND tool IN ({placeholders}) THEN 1 ELSE 0 END) AS protocol,
                   CAST(ROUND(AVG(CASE WHEN NOT (outcome='ok' AND tool IN ({placeholders})) THEN duration_ms END)) AS INTEGER) AS avg_ms,
                   MAX(ts) AS last_ts
            FROM audit_logs
            WHERE agent_id IS NOT NULL
            GROUP BY agent_id
            """,
            (*PROTOCOL_METHODS, *PROTOCOL_METHODS, *PROTOCOL_METHODS, *PROTOCOL_METHODS),
        ).fetchall()
        return {
            int(row["agent_id"]): {
                "total": int(row["total"] or 0),
                "ok": int(row["ok"] or 0),
                "denied": int(row["denied"] or 0),
                "upstream_error": int(row["upstream_error"] or 0),
                "protocol": int(row["protocol"] or 0),
                "avg_ms": int(row["avg_ms"] or 0),
                "last_ts": row["last_ts"],
            }
            for row in rows
        }

    def get_retention_days(self) -> int:
        row = self.db.execute(
            "SELECT value FROM settings WHERE key='audit_retention_days'"
        ).fetchone()
        if not row:
            return 90
        try:
            val = int(row["value"])
            return max(1, min(val, 365))
        except ValueError:
            return 90

    def set_retention_days(self, days: int) -> int:
        val = max(1, min(int(days), 365))
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES('audit_retention_days', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(val),),
        )
        return val

    def prune_audit(self, days: int | None = None) -> int:
        keep_days = self.get_retention_days() if days is None else max(1, min(int(days), 365))
        cutoff = now() - keep_days * 86400
        cur = self.db.execute("DELETE FROM audit_logs WHERE ts < ?", (cutoff,))
        return int(cur.rowcount or 0)

    # --- Search & Embedding Model Preferences ---

    def get_min_similarity(self) -> float:
        row = self.db.execute(
            "SELECT value FROM settings WHERE key='search_min_similarity'"
        ).fetchone()
        if not row:
            return DEFAULT_MIN_SIMILARITY
        try:
            val = float(row["value"])
            return round(max(0.05, min(val, 0.95)), 2)
        except ValueError:
            return DEFAULT_MIN_SIMILARITY

    def set_min_similarity(self, value: float) -> float:
        val = round(max(0.05, min(float(value), 0.95)), 2)
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES('search_min_similarity', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (f"{val:.2f}",),
        )
        return val

    def get_preferred_model(self) -> str | None:
        row = self.db.execute(
            "SELECT value FROM settings WHERE key='embedding_model'"
        ).fetchone()
        if not row:
            return None
        val = str(row["value"])
        return val if val in EMBEDDING_MODEL_NAMES else None

    def set_preferred_model(self, model: str) -> str:
        if model not in EMBEDDING_MODEL_NAMES:
            raise ValueError("不支持的向量模型")
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES('embedding_model', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (model,),
        )
        return model


def merge_revocations_into(target_db_path: str | Path, source_db_path: str | Path) -> int:
    """Ensure any token revoked in source_db_path stays revoked in target_db_path.

    Returns the number of token rows in target_db_path updated to revoked.
    """
    src = sqlite3.connect(str(source_db_path))
    dst = sqlite3.connect(str(target_db_path), isolation_level=None)
    try:
        revoked_rows = src.execute(
            "SELECT digest, revoked FROM agents WHERE revoked IS NOT NULL"
        ).fetchall()
        updated = 0
        for tok_digest, rev_ts in revoked_rows:
            cur = dst.execute(
                """
                UPDATE agents
                SET revoked = CASE
                    WHEN revoked IS NULL THEN ?
                    WHEN revoked > ? THEN ?
                    ELSE revoked
                END
                WHERE digest = ? AND (revoked IS NULL OR revoked > ?)
                """,
                (rev_ts, rev_ts, rev_ts, tok_digest, rev_ts),
            )
            updated += int(cur.rowcount or 0)
        return updated
    finally:
        src.close()
        dst.close()

<div align="center">

# Memory Hub

**Self-hosted Web Console & Project-Scoped MCP Gateway for Basic Memory**

[简体中文](README.md) | English | [Français](README.fr.md)

[![Release](https://img.shields.io/badge/release-v1.2.1-087968.svg)](https://github.com/OCC-Top/memory-hub/releases)
[![License](https://img.shields.io/badge/license-MITNC--1.1-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.13+-3776AB.svg)](https://www.python.org/)
[![Node](https://img.shields.io/badge/node-22+-339933.svg)](https://nodejs.org/)
[![Basic Memory](https://img.shields.io/badge/Basic%20Memory-1.1.0-087968.svg)](https://github.com/basicmachines-co/basic-memory)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17%20%2B%20pgvector-336791.svg)](https://github.com/pgvector/pgvector)

</div>

---

## Overview

Memory Hub is a lightweight, self-hosted web console and independent Agent MCP gateway for **Basic Memory 1.1.0** backed by **PostgreSQL + pgvector**. It focuses on three core goals: **seeing what is in your knowledge base, editing notes safely, and issuing or revoking scoped per-agent access independently**.

It maintains a single source of truth for Markdown files and vector embeddings, requires no external LLM APIs, does not replace existing MCP endpoints, and is designed for deployment inside trusted private networks.

## Key Features

- **Workspace Overview**: Real-time metrics for projects, note counts, vector chunks, dimensions, PostgreSQL / pgvector versions, database size, and read-only backup status.
- **Knowledge Library & Safe Editing**: Browse Markdown notes per project with sanitized live preview (`markdown-it` + `DOMPurify`, HTML/scripts disabled), run full-text, hybrid, and semantic vector search, and protect writes/deletes with upstream checksum verification against concurrent overwrites.
- **Project-Level MCP Authorization (V1.1)**: Issue per-agent Bearer tokens (1–365 days, full secret shown once) bound to stable project identifiers (`project.external_id`). Enforces project scope across tool arguments, cross-project path smuggling, `bm_search` batch/global queries, and `bm_move` targets, while filtering `bm_project_list` responses. Legacy V1.0 tokens migrate smoothly in compatibility mode with clear UI migration badges.
- **Audit Logs & Per-Agent Statistics (V1.1)**: Records timestamp, internal token ID, tool name, project, outcome (`ok` / `denied` / `upstream_error`), and latency without ever storing request bodies, Authorization headers, credentials, or note contents. Includes filtering, sanitized JSON/CSV export, and configurable retention pruning.
- **Interactive Knowledge Graph (V1.1)**: Powered by Cytoscape.js with lazy loading, strict node limits, on-demand 1-hop expansion, visual distinction for bidirectional links, isolated notes, and broken links, and click-to-open note navigation.
- **Revocation-Safe Backup & Restore (V1.1)**: Ships a standalone restricted CLI (`scripts/backup_hub.py`) for online SQLite backups, SHA-256 verification, and read-only status manifests. Restoring an older state database automatically merges existing revocation records so revoked tokens are never resurrected.

## Architecture & Security Boundaries

```text
Browser (HTTPS + Session Cookie) ──┐
                                   ▼
AI Agents (HTTPS + Bearer Token) ─► Memory Hub (FastAPI + Vue 3 + SQLite)
                                      ├── MCP Writes & Search ──► Basic Memory 1.1.0 (Streamable HTTP)
                                      └── Read-Only Metrics   ──► PostgreSQL 17 + pgvector (bm_reader)
```

| Layer | Responsibility | Security & Data Boundary |
| --- | --- | --- |
| **Frontend** (Vue 3, Lucide, Cytoscape.js, markdown-it, DOMPurify) | Overview, library, graph, projects, tokens & audit UI | Single admin session via `Secure; HttpOnly; SameSite=Strict` cookie (8h TTL, cleared on restart) |
| **Backend Gateway** (FastAPI, FastMCP, HTTPX) | Auth, project-scoped MCP proxy, audit logging, read-only backup manifest | Forwards only whitelisted tools and control methods; never sends client credentials upstream |
| **Read-Only DB Pool** (asyncpg) | Note listings, metrics, and graph relations | Enforces `default_transaction_read_only=on` and pinned PostgreSQL leaf-certificate TLS verification |
| **Local State Store** (SQLite) | Token hashes, project scopes, audit logs, and admin sessions | Persisted in a dedicated volume; container runs as UID `1000` with a read-only rootfs and no host privileges |

## Multilingual Embedding Model Selection

The embedding model is chosen **during installation** via `./install.sh` based on your host RAM, keeping the web container least-privilege. To switch later, run `scripts/switch_model.py` on the host and reindex upstream Basic Memory vectors.

| Model | Dims | Recommended RAM | Disk | Recommended `semantic_min_similarity` | Best fit |
| --- | --- | --- | --- | --- | --- |
| `MiniLM-L12-v2` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`) | 384 | 0.5–1 GB | ~470 MB | `0.38` | Low-RAM hosts / entry NAS, fast & light |
| `paraphrase-multilingual-mpnet-base-v2` | 768 | 1.2–2 GB | ~1.1 GB | `0.42` | 4 GB+ RAM hosts, balanced quality |
| `intfloat/multilingual-e5-large` | 1024 | 2.5–4 GB | ~2.2 GB | `0.72` | 8 GB+ RAM hosts, strongest ZH/EN/FR short-term alignment |

> You can still tune `semantic_min_similarity` live inside the Library search bar, and click **Show notes below threshold** whenever a query returns zero hits.

## Quick Start (Release Installer)

Download the pre-built release bundle and checksum file from [Releases](https://github.com/OCC-Top/memory-hub/releases/latest):

```bash
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.2.1/memory-hub-v1.2.1.tar.gz
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.2.1/SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt --ignore-missing

tar -xzf memory-hub-v1.2.1.tar.gz
cd memory-hub-v1.2.1
chmod +x install.sh
./install.sh
```

`install.sh` detects host RAM, recommends a multilingual model, writes `compose.yaml` and `.env`, and initializes the admin password as a salted `scrypt` hash (never plaintext on disk).

### 1. Prerequisites

- A reachable **Basic Memory 1.1.0** Streamable HTTP service and **PostgreSQL 17 + pgvector**.
- A read-only PostgreSQL role `bm_reader` (example database: `basic_memory`):

```sql
GRANT USAGE ON SCHEMA public TO bm_reader;
GRANT SELECT ON TABLE public.project, public.entity, public.relation, public.search_vector_embeddings TO bm_reader;
```

> If `relation` is not granted yet, all features except the Knowledge Graph continue to operate normally.

### 2. Prepare Configuration & Secrets

```bash
cp compose.example.yaml compose.yaml
mkdir -p data secrets
```

Restrict `data/` and `secrets/` to container UID `1000` and the host administrator. Place the following files in `secrets/` (**never commit them to Git**):

| File | Purpose |
| --- | --- |
| `admin` | *(Optional, first boot only)* High-entropy initial password (min 20 chars); automatically converted to a salted `scrypt` hash in `hub.db` on first start so the plaintext file can be removed, or initialize directly with `scripts/reset_password.py` |
| `reader` | Password for the read-only PostgreSQL role `bm_reader` |
| `pg.crt` | Pinned PostgreSQL server leaf certificate PEM (update on rotation) |
| `server.crt`, `server.key` | HTTPS certificate chain and private key for Memory Hub |

### 3. Configure Environment & Launch

Set the required environment variables in your local `compose.yaml` or `.env`:

- `BM_NETWORK`: External Docker network shared with Basic Memory
- `PUBLIC_HOSTS`: Allowed lowercase HTTPS `host:port` values (comma-separated)
- `ALLOW_NETS`: Allowed source CIDRs as seen by the container (comma-separated)
- `MCP_URL` / `PGHOST`: Internal upstream Basic Memory and PostgreSQL addresses
- `BACKUP_STATUS_FILE` *(optional)*: Read-only backup manifest path (default `/state/backup-status.json`)

Start the container:

```bash
docker compose up -d --build
```

Open the HTTPS URL to sign in, verify workspace status, exact-path reading, and the graph view, then issue scoped tokens for your agents.

## Agent MCP Access & Project Isolation

Each agent should authenticate with its own Bearer token issued from the **Access Tokens** page:

- **Endpoint**: `https://<host>:8444/mcp`
- **Transport**: Streamable HTTP (request/response JSON or buffered SSE; no standalone persistent GET event stream)
- **Authentication**: `Authorization: Bearer <token>` (inject via a secret manager or controlled environment variable)

Access policy:

- **Least privilege by default**: New tokens default to scoped project selection and read-only access (1–365 days); grant write/delete only when explicitly required.
- **Strict enforcement**: Validates `project`, `projects`, `all_projects`, `destination_project`, and blocks `<project>/path`, `memory://`, and `..` path traversal. Project creation/deletion via proxy is disabled.
- **V1.0 migration**: Existing V1.0 tokens automatically keep all-project compatibility mode and display a migration notice in the UI so you can rotate agents to project-scoped tokens without downtime.

## Backup & Restore

The web container never holds host-level management privileges. Run the standalone restricted CLI `scripts/backup_hub.py` from a host cron job or maintenance runner:

```bash
# 1. Create a verified backup bundle and update the read-only status manifest
python3 scripts/backup_hub.py backup \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --out-dir /path/to/backup-bundle \
  --status-file ./data/backup-status.json

# 2. Verify SHA-256 checksums and SQLite integrity
python3 scripts/backup_hub.py verify --bundle /path/to/backup-bundle

# 3. Restore state & notes while preserving existing token revocations
python3 scripts/backup_hub.py restore \
  --bundle /path/to/backup-bundle \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --preserve-revocations-from /path/to/current-hub.db
```

## Development & Testing

Requires **Node 22+** and **Python 3.13+**.

```bash
# Install dependencies and build the frontend into dist/
npm ci && npm run build
pip install -r requirements.txt pytest

# Run unit and API tests (project isolation, audit sanitization, graph & revocation-safe restore)
PYTHONPATH=. pytest -v
```

### Integration Tests (Disposable Stacks Only)

`tests/integration.py` performs live writes and deletes — **never point it at production**. Run against an isolated disposable stack:

```bash
DISPOSABLE_TEST=YES \
TEST_URL=https://127.0.0.1:8444 \
TEST_CA=/path/to/test-ca.crt \
TEST_PASSWORD_FILE=/path/to/test-admin-password \
python3 tests/integration.py
```

## Roadmap

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for milestone details and acceptance criteria:

- **V1.0** *(Released)*: Web console, safe Markdown editing/preview, full-text/hybrid/vector search, per-agent tokens & revocation.
- **V1.1** *(Released)*: Project-level authorization, sanitized audit logs & statistics, Cytoscape.js knowledge graph, read-only backup status & revocation-safe restore.
- **V2.0** *(Planned)*: Version history with safe rollback, vector-assisted duplicate detection & merge suggestions, orphan/stale memory review queue.

## License

This project is licensed under the **MIT + No Capture License (MITNC-1.1)** (`SPDX-License-Identifier: LicenseRef-MITNC-1.1`), a source-available license (not OSI Open Source). It grants free permission to use, copy, modify, distribute, and sell the work for all non-Excluded Parties while reserving text-and-data-mining (TDM) rights against Excluded Parties. See [LICENSE](LICENSE) for the complete terms.

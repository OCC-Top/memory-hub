# Memory Hub V1.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver all four V1.1 milestones for Memory Hub — project-level MCP authorization, audit logs & per-agent statistics, Cytoscape.js knowledge graph, and read-only backup status with revocation-safe restore.

**Architecture:** Keep `app.py` as the FastAPI router/middleware entrypoint while extracting V1.1 logic into focused modules under `hub/` (`store.py`, `authz.py`, `graph.py`, `backup.py`), adding a standalone `scripts/backup_hub.py` CLI for host/cron backup & restore, and extending the Vue 3 UI with `src/GraphView.vue` and upgraded token/audit/backup views.

**Tech Stack:** Python 3.13, FastAPI, asyncpg, SQLite, httpx, pytest; Vue 3, Vite, Cytoscape.js, Lucide.

**Spec:** [2027-01-01-memory-hub-v1.1-design.md](../specs/2027-01-01-memory-hub-v1.1-design.md)

## Global Constraints

- Container stays read-only rootfs (`USER 1000:1000`), no Docker socket or host admin credentials.
- Public repo (`docs/`, `README.md`, code) must contain zero internal IPs, hostnames, credentials, tokens, or real notes.
- Legacy V1.0 tokens migrate with `project_mode='all'` and `legacy_all_projects=1` (Scheme A) without breaking active agents, and display a migration difference badge in the UI.
- Audit logs and exports must never contain request bodies, Authorization headers, credentials, or note contents.
- Restoring an older backup snapshot must never re-enable tokens that were already revoked.

## Review Focus

- Cross-project smuggling via `identifier` / `path` / `destination` (e.g. `otherproj/secret.md`, `memory://otherproj/secret.md`, `../otherproj/secret.md`) on an otherwise authorized `project` parameter must return 403.
- `bm_search` with `all_projects=true`, `projects=[...]`, or omitted project must never return titles, snippets, or counts from unauthorized projects.
- `bm_project_list` called by a scoped token must filter out unauthorized projects for both JSON and plain-text `output_format`.
- Graph endpoint when `bm_reader` lacks `SELECT` on `relation` must return a clear 503/graceful message instead of crashing with 502.
- Restoring a snapshot of `hub.db` where a token was still active must preserve its revoked timestamp if the current DB (or revocation archive) already marked that token digest revoked.

---

### Task 1: Store & Schema Migration (`hub/store.py`)

**Files:**
- Create: `hub/__init__.py`
- Create: `hub/store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `HubStore(db_path: str)` with:
  - `issue_key(name: str, scope: str, days: int, project_mode: str = "scoped", allowed_projects: list[str] | None = None) -> dict`
  - `list_keys() -> list[dict]`
  - `authenticate_key(token: str) -> dict | None`
  - `revoke_key(key_id: int) -> None`
  - `record_call(key_id: int) -> None`
  - `create_session() -> str`, `verify_session(token: str) -> bool`, `delete_session(token: str) -> None`
  - `log_audit(agent_id: int | None, tool: str, project: str | None, outcome: str, reason: str | None, duration_ms: int) -> None`
  - `query_audit(agent_id: int | None = None, tool: str | None = None, project: str | None = None, outcome: str | None = None, limit: int = 100, offset: int = 0) -> list[dict]`
  - `audit_stats() -> dict[int, dict]`
  - `get_retention_days() -> int`, `set_retention_days(days: int) -> int`, `prune_audit(days: int | None = None) -> int`
  - `merge_revocations_into(target_db_path: str, source_db_path: str) -> int`

- [ ] **Step 1: Write failing tests in `tests/test_store.py`**
  - Test V1.0 schema migration: create a V1.0 `agents` table with an existing row, open `HubStore`, assert migrated row has `project_mode == "all"` and `legacy_all_projects == 1`.
  - Test scoped key issuance, lookup, revocation, and audit logging/filtering/stats/pruning.
  - Test `merge_revocations_into`: snapshot has active token, current DB has same digest revoked; after merge, snapshot DB has token revoked with original timestamp.
- [ ] **Step 2: Run `pytest tests/test_store.py -v` and verify failure**
- [ ] **Step 3: Implement `hub/__init__.py` and `hub/store.py`**
- [ ] **Step 4: Run `pytest tests/test_store.py -v` and verify pass**
- [ ] **Step 5: Commit `hub/store.py` and `tests/test_store.py`**

---

### Task 2: Project-Level MCP Authorization Engine (`hub/authz.py`)

**Files:**
- Create: `hub/authz.py`
- Test: `tests/test_authz.py`

**Interfaces:**
- Consumes: project catalog `list[dict]` with keys `id`, `name`, `external_id`, `is_default`.
- Produces:
  - `AuthzError(status: int, code: str, message: str)`
  - `authorize_tool_call(key: dict, tool_name: str, arguments: dict, projects: list[dict]) -> tuple[dict, str | None]` (returns sanitized/canonicalized arguments dict and normalized project label for audit)
  - `filter_project_list_response(projects: list[dict], key: dict, output_format: str | None) -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_authz.py`**
  - Test two projects (`alpha` / `ext-a`, `beta` / `ext-b`) with scoped token for `alpha`:
    - `bm_read`, `bm_list`, `bm_find`, `bm_recent`, `bm_context`, `bm_write`, `bm_edit`, `bm_delete` allowed on `alpha` (by name, `local/alpha`, or `ext-a`), denied (403) on `beta`.
    - Cross-project path smuggling (`identifier="beta/note.md"`, `identifier="memory://beta/note.md"`, `path="../beta/note.md"`, `destination="beta/x.md"`) returns 403 even when `project="alpha"`.
    - `bm_search`: `all_projects=True` rewritten to `all_projects=False, projects=["alpha"]`; `projects=["alpha", "beta"]` returns 403; omitted project defaults to `alpha` when single-project scoped, or fails 403 when multi-project without default.
    - `bm_move`: `project="alpha", destination_project="beta"` returns 403.
    - Unknown tool returns 403; read token calling write tool returns 403; `bm_man` allowed.
    - `filter_project_list_response` returns only `alpha` for both JSON and text format.
- [ ] **Step 2: Run `pytest tests/test_authz.py -v` and verify failure**
- [ ] **Step 3: Implement `hub/authz.py`**
- [ ] **Step 4: Run `pytest tests/test_authz.py -v` and verify pass**
- [ ] **Step 5: Commit `hub/authz.py` and `tests/test_authz.py`**

---

### Task 3: Knowledge Graph & Backup Status Modules (`hub/graph.py`, `hub/backup.py`, `scripts/backup_hub.py`)

**Files:**
- Create: `hub/graph.py`
- Create: `hub/backup.py`
- Create: `scripts/backup_hub.py`
- Test: `tests/test_graph_backup.py`

**Interfaces:**
- `hub/graph.py`: `build_graph(entities: list[dict], relations: list[dict], center_id: int | None = None, limit: int = 60) -> dict` and `fetch_project_graph(pool, project_name: str, center_id: int | None = None, limit: int = 60) -> dict`
- `hub/backup.py`: `read_backup_status(path: str | Path) -> dict`
- `scripts/backup_hub.py`: CLI subcommands `backup`, `verify`, `restore` (with `--preserve-revocations-from` / automatic current DB revocation preservation).

- [ ] **Step 1: Write failing tests in `tests/test_graph_backup.py`**
  - Test `build_graph` with bidirectional link (`A <-> B`), isolated note (`C`), and broken link (`A -> Missing` where `to_id is None`), plus `limit` truncation and `center_id` 1-hop expansion.
  - Test `read_backup_status` for missing file, invalid JSON, and valid manifest.
  - Test `scripts/backup_hub.py` end-to-end in `tmp_path`: create a `hub.db` + notes dir, run `backup`, run `verify`, revoke a token in current `hub.db`, run `restore` into a clean dir and over current dir, verify notes checksums match and revoked token remains revoked.
- [ ] **Step 2: Run `pytest tests/test_graph_backup.py -v` and verify failure**
- [ ] **Step 3: Implement `hub/graph.py`, `hub/backup.py`, and `scripts/backup_hub.py`**
- [ ] **Step 4: Run `pytest tests/test_graph_backup.py -v` and verify pass**
- [ ] **Step 5: Commit graph and backup modules + tests**

---

### Task 4: Wire Backend APIs & MCP Gateway in `app.py`

**Files:**
- Modify: `app.py`
- Modify: `Dockerfile`
- Test: `tests/test_api.py`

**Interfaces:**
- Routes added/updated in `app.py`:
  - `GET /api/status`: includes `external_id` on each project.
  - `GET /api/keys` / `POST /api/keys`: supports `project_mode`, `allowed_projects`, returns `legacy_all_projects` and per-agent audit stats.
  - `GET /api/audit`, `GET /api/audit/stats`, `GET /api/audit/export`, `POST /api/audit/prune`
  - `GET /api/graph`
  - `GET /api/backup`
  - `POST /mcp`: enforces `authorize_tool_call`, intercepts `bm_project_list` for scoped tokens, records audit logs with latency and outcome (`ok` / `denied` / `upstream_error`).

- [ ] **Step 1: Write failing API & MCP gateway tests in `tests/test_api.py`**
  - Use FastAPI `TestClient` with mocked upstream `httpx` & `asyncpg` pool and temp SQLite `STATE_DB`.
  - Verify scoped token creation, `bm_project_list` filtering, cross-project 403 + audit entry (no secret/body leakage), audit CSV/JSON export, prune, `/api/graph`, `/api/backup`.
- [ ] **Step 2: Run `pytest tests/test_api.py -v` and verify failure**
- [ ] **Step 3: Update `app.py` and `Dockerfile`**
- [ ] **Step 4: Run full `pytest -v` and verify all tests pass**
- [ ] **Step 5: Commit `app.py`, `Dockerfile`, and `tests/test_api.py`**

---

### Task 5: Frontend V1.1 (`src/GraphView.vue`, `src/App.vue`, `src/style.css`, `package.json`)

**Files:**
- Modify: `package.json` (add `cytoscape`)
- Create: `src/GraphView.vue`
- Modify: `src/App.vue`
- Modify: `src/style.css`

- [ ] **Step 1: Install `cytoscape` via `npm install cytoscape`**
- [ ] **Step 2: Create `src/GraphView.vue`** (Cytoscape.js graph with bidirectional/isolated/broken styling, filter chips, node cap display, 1-hop expand button, and click-to-open-note event)
- [ ] **Step 3: Update `src/App.vue` and `src/style.css`**:
  - Add「图谱」tab wired to `GraphView.vue` and current project.
  - Upgrade「访问令牌」tab: project scope picker on create, legacy V1.0 migration badge, per-agent stats columns (成功 / 拒绝 / 失败 / 均值耗时), audit log table with filters, CSV/JSON export, and retention days + prune control.
  - Add「备份与恢复状态」card on「概览」tab showing last success time, verification status, and coverage scope.
- [ ] **Step 4: Run `npm run build` and verify clean build output in `dist/`**
- [ ] **Step 5: Commit frontend changes**

---

### Task 6: Integration Test & Docs Update + Final Verification

**Files:**
- Modify: `tests/integration.py`
- Modify: `README.md`
- Modify: `docs/DEVELOPMENT.md`
- Modify: `compose.example.yaml`

- [ ] **Step 1: Extend `tests/integration.py`** to cover two-project authorization isolation, audit log verification (success + denied + no secret leakage), graph endpoint, and backup status endpoint.
- [ ] **Step 2: Update `README.md`, `docs/DEVELOPMENT.md`, and `compose.example.yaml`** (document V1.1 features, `relation` SELECT grant for `bm_reader`, `BACKUP_STATUS_FILE`, and `scripts/backup_hub.py`; ensure zero internal IPs or secrets).
- [ ] **Step 3: Run full verification suite (`pytest -v`, `npm run build`, `git diff --stat`, secret/IP scan)**
- [ ] **Step 4: Commit docs & integration test updates**

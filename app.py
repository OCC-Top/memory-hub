"""Memory Hub: one administrator, Basic Memory MCP, read-only pgvector metrics."""

from __future__ import annotations

import base64
import csv
import io
import ipaddress
import json
import os
import secrets
import ssl
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlencode

import asyncpg
import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from hub.authz import (
    CONTROL,
    READ,
    WRITE,
    AuthzError,
    authorize_tool_call,
    filter_project_list_response,
)
from hub.backup import read_backup_status
from hub.graph import GraphPermissionError, fetch_project_graph
from hub.oauth import (
    authorization_server_metadata,
    parse_requested_scope,
    protected_resource_metadata,
    render_authorize_page,
    validate_redirect_uri,
    validate_resource_uri,
    verify_pkce_s256,
)
from hub.relations import add_relation_line, parse_relations, remove_relation_line
from hub.store import (
    EMBEDDING_BY_DIMS,
    EMBEDDING_MODEL_NAMES,
    EMBEDDING_MODELS,
    HubStore,
    now,
)

os.umask(0o077)
config = Path(os.getenv("CONFIG", "/config"))
upstream = os.getenv("MCP_URL", "http://memory:8000/mcp")
backup_status_file = Path(os.getenv("BACKUP_STATUS_FILE", "/state/backup-status.json"))
try:
    APP_VERSION = json.loads(
        (Path(__file__).resolve().parent / "package.json").read_text(encoding="utf-8")
    ).get("version", "1.2.1")
except Exception:
    APP_VERSION = "1.2.1"
MCP_SERVER_DISCOVER_MODE = os.getenv("MCP_SERVER_DISCOVER_MODE", "compat").strip().lower()
MCP_EMPTY_RESOURCES = os.getenv("MCP_EMPTY_RESOURCES", "1").strip() == "1"
OAUTH_ENABLED = os.getenv("OAUTH_ENABLED", "1").strip() == "1"
OAUTH_DCR_ENABLED = os.getenv("OAUTH_DCR_ENABLED", "1").strip() == "1"
OAUTH_ACCESS_TTL = max(300, min(86400, int(os.getenv("OAUTH_ACCESS_TTL", "3600"))))
OAUTH_MAX_CLIENTS = max(1, min(500, int(os.getenv("OAUTH_MAX_CLIENTS", "100"))))
LOCAL_PROTOCOL_METHODS = frozenset(
    {"server/discover", "resources/list", "resources/templates/list"}
)
SUPPORTED_MCP_VERSIONS = ["2025-11-25"]
OAUTH_FORM_PATHS = frozenset({"/oauth/token", "/oauth/revoke", "/oauth/authorize"})
OAUTH_S2S_PATHS = frozenset({"/oauth/register", "/oauth/token", "/oauth/revoke"})
dcr_hits: dict[str, deque] = defaultdict(deque)
networks = [
    ipaddress.ip_network(n) for n in os.getenv("ALLOW_NETS", "127.0.0.1/32").split(",")
]
hosts = set(os.environ["PUBLIC_HOSTS"].split(","))
store = HubStore(os.getenv("STATE_DB", "/state/hub.db"))
if not store.has_admin_password():
    bootstrap_hash = os.getenv("ADMIN_PASSWORD_HASH", "").strip()
    bootstrap_file = config / "admin"
    if bootstrap_hash:
        store.set_admin_password_hash(bootstrap_hash, clear_all_sessions=False)
    elif bootstrap_file.is_file():
        initial_pw = bootstrap_file.read_text(encoding="utf-8").strip()
        if len(initial_pw) < 20:
            raise RuntimeError(
                "Provide a random administrator password of at least 20 characters"
            )
        store.set_admin_password(initial_pw, clear_all_sessions=False)
        del initial_pw
    else:
        raise RuntimeError(
            "No administrator password configured. Run: "
            "docker exec -it memory-hub python scripts/reset_password.py"
        )
failures = defaultdict(deque)
bindings: dict[str, tuple[int, int]] = {}


@asynccontextmanager
async def lifespan(app):
    tls = False
    if os.getenv("LAB_PLAINTEXT_DB") != "1":
        # Trust only the pinned PostgreSQL leaf, even with Docker's internal DNS name.
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname = False
        tls.load_verify_locations(cafile=str(config / "pg.crt"))
        tls.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    async with (
        asyncpg.create_pool(
            host=os.getenv("PGHOST", "db"),
            database="basic_memory",
            user="bm_reader",
            password=(config / "reader").read_text().strip(),
            ssl=tls,
            min_size=1,
            max_size=3,
            command_timeout=12,
            server_settings={"default_transaction_read_only": "on"},
        ) as pool,
        httpx.AsyncClient(timeout=100, trust_env=False) as http,
    ):
        app.state.pool, app.state.http = pool, http
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def error(status: int, msg: str):
    return JSONResponse({"detail": msg}, status)


@app.middleware("http")
async def access(r: Request, call_next):
    ip = ipaddress.ip_address(r.client.host)
    host = r.headers.get("host", "").lower()
    if host not in hosts or not any(ip in n for n in networks):
        return error(403, "入口不可用")
    path = r.url.path
    origin = r.headers.get("origin")
    is_metadata = path.startswith("/.well-known/") and r.method == "GET"
    if not is_metadata and origin not in (None, "https://" + host):
        return error(403, "来源不匹配")
    if r.method in ("POST", "PUT", "PATCH"):
        ct = r.headers.get("content-type", "").lower()
        allow_form = path in OAUTH_FORM_PATHS and ct.startswith(
            "application/x-www-form-urlencoded"
        )
        if not (ct.startswith("application/json") or allow_form):
            return error(415, "需要 JSON")
        size = r.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 9 or int(size) > 4 * 1024 * 1024:
            return error(413, "请求过大或缺少长度")
    if path.startswith("/api/") and path != "/api/login":
        if not store.verify_session(r.cookies.get("__Host-hub", "")):
            return error(401, "请重新登录")
    response = await call_next(r)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.update(
        {
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https: http://127.0.0.1:* http://localhost:* http://[::1]:*; object-src 'none'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
    )
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, e):
    return error(422, "请检查输入格式和长度")


@app.exception_handler(Exception)
async def failed(request, e):
    return error(502, "上游服务暂不可用，请检查服务状态")


class Login(BaseModel):
    password: str = Field(max_length=256)


@app.post("/api/login")
async def login(data: Login, r: Request, response: Response):
    attempts = failures[r.client.host]
    while attempts and attempts[0] < now() - 300:
        attempts.popleft()
    if len(attempts) >= 10:
        raise HTTPException(429, "尝试过多，请稍后再试")
    if not store.verify_admin_password(data.password):
        attempts.append(now())
        raise HTTPException(401, "管理密码不正确")
    attempts.clear()
    session = store.create_session(28800)
    response.set_cookie(
        "__Host-hub",
        session,
        max_age=28800,
        httponly=True,
        secure=True,
        samesite="strict",
    )
    return {"ok": True}


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


@app.post("/api/password")
async def change_password(data: PasswordChange, r: Request, response: Response):
    attempts = failures[r.client.host]
    while attempts and attempts[0] < now() - 300:
        attempts.popleft()
    if len(attempts) >= 10:
        raise HTTPException(429, "尝试过多，请稍后再试")
    if not store.verify_admin_password(data.current_password):
        attempts.append(now())
        raise HTTPException(401, "当前管理密码不正确")
    if secrets.compare_digest(
        data.current_password.encode("utf-8"), data.new_password.encode("utf-8")
    ):
        raise HTTPException(400, "新密码不能与当前密码相同")
    attempts.clear()
    store.set_admin_password(data.new_password, clear_all_sessions=True)
    session = store.create_session(28800)
    response.set_cookie(
        "__Host-hub",
        session,
        max_age=28800,
        httponly=True,
        secure=True,
        samesite="strict",
    )
    return {"ok": True}


@app.post("/api/logout")
async def logout(r: Request, response: Response):
    store.delete_session(r.cookies.get("__Host-hub", ""))
    response.delete_cookie("__Host-hub", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


async def bm(tool: str, **kwargs):
    async with Client(upstream, timeout=90) as client:
        try:
            result = await client.call_tool(
                "bm_" + tool, dict(output_format="json", **kwargs)
            )
        except ToolError as e:
            message = str(e).lower()
            if "checksum" in message or "conflict" in message or "exist" in message:
                raise HTTPException(
                    409, "文件已存在或已被其他客户端更新，请重新读取后再操作"
                ) from None
            raise HTTPException(
                400, "Basic Memory 拒绝操作，请检查项目、路径和内容"
            ) from None
        text = result.content[0].text
        try:
            return json.loads(text)
        except ValueError:
            if tool in ("write", "delete", "project_create"):
                return {"message": text}
            raise HTTPException(502, "Basic Memory 返回格式异常") from None


async def active_projects(pool) -> list[dict]:
    rows = await pool.fetch(
        """
        SELECT id, name, external_id, COALESCE(is_default, false) AS is_default
        FROM project
        WHERE is_active
        ORDER BY id ASC
        """
    )
    return [dict(r) for r in rows]


@app.get("/api/status")
async def status():
    pool = app.state.pool
    projects = await bm("project_list")
    rows = await pool.fetch(
        """SELECT p.name, p.external_id, count(e.id) AS notes, max(e.updated_at) AS updated
        FROM project p LEFT JOIN entity e ON p.id=e.project_id WHERE p.is_active
        GROUP BY p.name, p.external_id"""
    )
    counts = {x["name"]: dict(x) for x in rows}
    metrics = await pool.fetchrow(
        """SELECT count(*) AS vectors, max(embedding_dims) AS dimensions,
        current_setting('server_version') AS pg, (SELECT extversion FROM pg_extension WHERE extname='vector') AS vector,
        pg_database_size(current_database()) AS bytes FROM search_vector_embeddings"""
    )
    return {
        "projects": [
            {
                "name": p["name"],
                "default": p["is_default"],
                "external_id": p.get("external_id")
                or counts.get(p["name"], {}).get("external_id"),
                **counts.get(p["name"], {}),
            }
            for p in projects["projects"]
        ],
        "db": dict(metrics),
    }


class Project(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")


@app.post("/api/projects")
async def add_project(item: Project):
    return await bm(
        "project_create",
        name=item.name,
        path=os.getenv("PROJECT_ROOT", "/state/hub-projects") + "/" + item.name,
        set_default=False,
    )


@app.get("/api/notes")
async def notes(project: str, page: int = 1):
    if page < 1:
        raise HTTPException(400)
    rows = await app.state.pool.fetch(
        """SELECT e.file_path, e.title, e.updated_at, e.permalink
        FROM entity e JOIN project p ON e.project_id=p.id
        WHERE p.name=$1 AND lower(e.file_path) LIKE '%.md'
        ORDER BY e.updated_at DESC, e.id DESC LIMIT 51 OFFSET $2""",
        project,
        (page - 1) * 50,
    )
    return {"rows": [dict(x) for x in rows[:50]], "more": len(rows) > 50}


@app.get("/api/search")
async def search(
    project: str,
    q: str,
    mode: Literal["hybrid", "vector", "semantic", "text"],
    page: int = 1,
    min_similarity: float | None = None,
):
    upstream_mode = "semantic" if mode == "vector" else mode
    opts: dict = dict(
        project=project, query=q, mode=upstream_mode, page=page, page_size=30
    )
    effective_sim: float | None = None
    if upstream_mode != "text":
        if min_similarity is not None:
            effective_sim = round(max(0.0, min(float(min_similarity), 1.0)), 3)
        else:
            effective_sim = store.get_min_similarity()
        opts["min_similarity"] = effective_sim
    result = await bm("search", **opts)
    rows = result["results"]
    return {
        "rows": rows,
        "more": len(rows) >= 30,
        "min_similarity": effective_sim,
        "mode": upstream_mode,
    }


async def _search_settings_payload() -> dict:
    row = await app.state.pool.fetchrow(
        "SELECT max(embedding_dims) AS dimensions, count(*) AS vectors FROM search_vector_embeddings"
    )
    dims = int(row["dimensions"]) if row and row["dimensions"] is not None else None
    vectors = int(row["vectors"]) if row and row["vectors"] is not None else 0
    active_model = EMBEDDING_BY_DIMS.get(dims) if dims else None
    preferred = store.get_preferred_model() or active_model or EMBEDDING_MODELS[0]["model"]
    min_sim = store.get_min_similarity()
    return {
        "min_similarity": min_sim,
        "preferred_model": preferred,
        "active_model": active_model,
        "active_dimensions": dims,
        "vectors": vectors,
        "models": EMBEDDING_MODELS,
        "switch_command": (
            f"python3 scripts/switch_model.py --model {preferred} "
            f"--min-similarity {min_sim:.2f}"
        ),
    }


@app.get("/api/search/settings")
async def get_search_settings():
    return await _search_settings_payload()


class SearchSettingsUpdate(BaseModel):
    min_similarity: float | None = Field(default=None, ge=0.05, le=0.95)
    preferred_model: str | None = None


@app.post("/api/search/settings")
async def update_search_settings(item: SearchSettingsUpdate):
    if item.min_similarity is not None:
        store.set_min_similarity(item.min_similarity)
    if item.preferred_model is not None:
        if item.preferred_model not in EMBEDDING_MODEL_NAMES:
            raise HTTPException(400, "不支持的向量模型")
        store.set_preferred_model(item.preferred_model)
    return await _search_settings_payload()


@app.get("/api/read")
async def read(project: str, path: str):
    return await bm("read", project=project, identifier=path, include_frontmatter=True)


class Note(BaseModel):
    project: str
    path: str = Field(min_length=1, max_length=512)
    checksum: str | None = None


class Write(Note):
    content: str
    title: str | None = None


@app.post("/api/write")
async def save(item: Write):
    if (
        not item.path.lower().endswith(".md")
        or any(a in ("", ".", "..") for a in item.path.split("/"))
        or any(x in item.path for x in ("\\", ":", "\0"))
    ):
        raise HTTPException(400, "需要项目内的 Markdown 相对路径")
    opt = (
        {"expected_checksum": item.checksum}
        if item.checksum
        else {"overwrite": False, "title": item.title}
    )
    return await bm(
        "write", project=item.project, identifier=item.path, content=item.content, **opt
    )


@app.post("/api/delete")
async def delete(item: Note):
    if not item.checksum or not item.path.lower().endswith(".md"):
        raise HTTPException(400, "请先读取笔记")
    return await bm(
        "delete",
        project=item.project,
        identifier=item.path,
        expected_checksum=item.checksum,
    )


class Key(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scope: Literal["read", "write"]
    days: int = Field(ge=1, le=365)
    project_mode: Literal["all", "scoped"] = "scoped"
    allowed_projects: list[str] = Field(default_factory=list)


@app.get("/api/keys")
async def keys():
    projs = await active_projects(app.state.pool)
    by_ext = {p["external_id"]: p["name"] for p in projs}
    stats = store.audit_stats()
    empty_stat = {
        "total": 0,
        "ok": 0,
        "denied": 0,
        "upstream_error": 0,
        "avg_ms": 0,
        "last_ts": None,
    }
    items = []
    for k in store.list_keys():
        k["allowed_project_names"] = [
            by_ext.get(ext, ext) for ext in k["allowed_projects"]
        ]
        k["stats"] = stats.get(k["id"], empty_stat)
        items.append(k)
    return items


@app.post("/api/keys")
async def issue(item: Key):
    resolved_ext_ids: list[str] = []
    if item.project_mode == "scoped":
        projs = await active_projects(app.state.pool)
        by_ext = {p["external_id"]: p["external_id"] for p in projs}
        by_name = {p["name"]: p["external_id"] for p in projs}
        for ref in item.allowed_projects:
            ext = by_ext.get(ref) or by_name.get(ref)
            if not ext:
                raise HTTPException(400, "所选项目不存在")
            if ext not in resolved_ext_ids:
                resolved_ext_ids.append(ext)
        if not resolved_ext_ids:
            raise HTTPException(400, "限定项目模式下请至少选择一个项目")
    issued = store.issue_key(
        item.name,
        item.scope,
        item.days,
        project_mode=item.project_mode,
        allowed_projects=resolved_ext_ids,
    )
    return {"token": issued["token"], "id": issued["id"]}


def _clear_key_bindings(key_id: int) -> None:
    for sid, (bound_id, _) in list(bindings.items()):
        if bound_id == key_id:
            bindings.pop(sid, None)


class KeyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    scope: Literal["read", "write"] | None = None
    project_mode: Literal["all", "scoped"] | None = None
    allowed_projects: list[str] | None = None
    extend_days: int = Field(default=0, ge=0, le=365)
    rotate: bool = False


@app.patch("/api/keys/{key}")
async def update_key(key: int, item: KeyUpdate):
    resolved_projects: list[str] | None = None
    if item.project_mode == "scoped" or (
        item.project_mode is None and item.allowed_projects is not None
    ):
        projs = await active_projects(app.state.pool)
        by_ext = {p["external_id"]: p["external_id"] for p in projs}
        by_name = {p["name"]: p["external_id"] for p in projs}
        raw_list = item.allowed_projects or []
        resolved_projects = []
        for ref in raw_list:
            ext = by_ext.get(ref) or by_name.get(ref)
            if not ext:
                raise HTTPException(400, "所选项目不存在")
            if ext not in resolved_projects:
                resolved_projects.append(ext)
        if not resolved_projects:
            raise HTTPException(400, "限定项目模式下请至少选择一个项目")
    try:
        res = store.update_key(
            key,
            name=item.name,
            scope=item.scope,
            project_mode=item.project_mode,
            allowed_projects=resolved_projects,
            extend_days=item.extend_days,
            rotate=item.rotate,
        )
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if res is None:
        raise HTTPException(404, "令牌不存在")
    if (
        item.rotate
        or item.scope is not None
        or item.project_mode is not None
        or item.allowed_projects is not None
    ):
        _clear_key_bindings(key)
    payload: dict = {"ok": True, "key": res["key"]}
    if res["token"]:
        payload["token"] = res["token"]
    return payload


@app.delete("/api/keys/{key}")
async def revoke(key: int, permanent: bool = False):
    if permanent:
        status = store.purge_revoked_key(key)
        if status == "not_found":
            raise HTTPException(404, "令牌不存在")
        if status == "not_revoked":
            raise HTTPException(409, "只能彻底删除已撤销的令牌")
        _clear_key_bindings(key)
        return {"ok": True, "deleted": True}
    store.revoke_key(key)
    _clear_key_bindings(key)
    return {"ok": True}


@app.get("/api/audit")
async def audit_list(
    agent_id: int | None = None,
    tool: str | None = None,
    project: str | None = None,
    outcome: Literal["ok", "denied", "upstream_error"] | None = None,
    category: Literal["tool", "protocol", "denied"] | None = None,
    limit: int = 100,
    offset: int = 0,
):
    return {
        "rows": store.query_audit(
            agent_id=agent_id,
            tool=tool,
            project=project,
            outcome=outcome,
            category=category,
            limit=limit,
            offset=offset,
        ),
        "retention_days": store.get_retention_days(),
    }


@app.get("/api/audit/stats")
async def audit_stats():
    return {
        "by_agent": store.audit_stats(),
        "retention_days": store.get_retention_days(),
    }


@app.get("/api/audit/export")
async def audit_export(
    format: Literal["json", "csv"] = "json",
    agent_id: int | None = None,
    tool: str | None = None,
    project: str | None = None,
    outcome: Literal["ok", "denied", "upstream_error"] | None = None,
    category: Literal["tool", "protocol", "denied"] | None = None,
    limit: int = 1000,
):
    rows = store.query_audit(
        agent_id=agent_id,
        tool=tool,
        project=project,
        outcome=outcome,
        category=category,
        limit=limit,
        offset=0,
    )
    fields = [
        "id",
        "ts",
        "agent_id",
        "agent_name",
        "agent_prefix",
        "category",
        "tool",
        "project",
        "outcome",
        "reason",
        "duration_ms",
    ]
    clean_rows = [{f: r.get(f) for f in fields} for r in rows]
    if format == "csv":
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fields)
        writer.writeheader()
        writer.writerows(clean_rows)
        return PlainTextResponse(
            buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="memory-hub-audit.csv"'
            },
        )
    return JSONResponse(
        {"rows": clean_rows},
        headers={"Content-Disposition": 'attachment; filename="memory-hub-audit.json"'},
    )


class AuditPrune(BaseModel):
    days: int | None = Field(default=None, ge=1, le=365)
    save_default: bool = False


@app.post("/api/audit/prune")
async def audit_prune(item: AuditPrune):
    if item.days is not None and item.save_default:
        store.set_retention_days(item.days)
    deleted = store.prune_audit(item.days)
    return {"deleted": deleted, "retention_days": store.get_retention_days()}


@app.get("/api/graph")
async def graph(project: str, center: int | None = None, limit: int = 60):
    try:
        return await fetch_project_graph(
            app.state.pool, project, center_id=center, limit=limit
        )
    except GraphPermissionError as exc:
        raise HTTPException(503, str(exc)) from None


@app.get("/api/project-notes")
async def project_notes(project: str):
    rows = await app.state.pool.fetch(
        """SELECT e.id, e.file_path, e.title, e.permalink
        FROM entity e JOIN project p ON e.project_id=p.id
        WHERE p.name=$1 AND p.is_active AND lower(e.file_path) LIKE '%.md'
        ORDER BY e.updated_at DESC, e.id DESC LIMIT 500""",
        project,
    )
    return {"rows": [dict(x) for x in rows]}


def _valid_md_path(path: str) -> bool:
    return (
        path.lower().endswith(".md")
        and not any(a in ("", ".", "..") for a in path.split("/"))
        and not any(x in path for x in ("\\", ":", "\0"))
    )


@app.get("/api/relations")
async def list_relations(project: str, path: str):
    if not _valid_md_path(path):
        raise HTTPException(400, "需要项目内的 Markdown 相对路径")
    note = await bm("read", project=project, identifier=path, include_frontmatter=True)
    return {
        "file_path": note.get("file_path") or path,
        "title": note.get("title") or path,
        "checksum": note.get("checksum"),
        "relations": parse_relations(note.get("content") or ""),
    }


class RelationCreate(BaseModel):
    project: str
    source_path: str = Field(min_length=1, max_length=512)
    target_path: str = Field(min_length=1, max_length=512)
    relation_type: str = Field(default="links_to", pattern=r"^[a-z][a-z0-9_]{0,39}$")
    context: str | None = Field(default=None, max_length=120)
    bidirectional: bool = False


@app.post("/api/relations")
async def create_relation(item: RelationCreate):
    if not _valid_md_path(item.source_path) or not _valid_md_path(item.target_path):
        raise HTTPException(400, "需要项目内的 Markdown 相对路径")
    if item.source_path == item.target_path:
        raise HTTPException(400, "不能将笔记关联到自身")

    src = await bm(
        "read", project=item.project, identifier=item.source_path, include_frontmatter=True
    )
    dst = await bm(
        "read", project=item.project, identifier=item.target_path, include_frontmatter=True
    )
    src_title = (src.get("title") or item.source_path).strip()
    dst_title = (dst.get("title") or item.target_path).strip()

    try:
        new_src, src_added = add_relation_line(
            src.get("content") or "", item.relation_type, dst_title, item.context
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

    dst_added = False
    new_dst = dst.get("content") or ""
    if item.bidirectional:
        try:
            new_dst, dst_added = add_relation_line(
                new_dst, item.relation_type, src_title, item.context
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    if not src_added and not dst_added:
        raise HTTPException(409, "该关联已存在")

    if src_added:
        await bm(
            "write",
            project=item.project,
            identifier=item.source_path,
            content=new_src,
            expected_checksum=src.get("checksum"),
        )
    if dst_added:
        await bm(
            "write",
            project=item.project,
            identifier=item.target_path,
            content=new_dst,
            expected_checksum=dst.get("checksum"),
        )
    return {
        "ok": True,
        "source_added": src_added,
        "target_added": dst_added,
        "relation_type": item.relation_type,
        "source_title": src_title,
        "target_title": dst_title,
    }


class RelationDelete(BaseModel):
    project: str
    source_path: str = Field(min_length=1, max_length=512)
    relation_type: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    target: str = Field(min_length=1, max_length=256)
    checksum: str | None = None


@app.post("/api/relations/delete")
async def delete_relation(item: RelationDelete):
    if not _valid_md_path(item.source_path):
        raise HTTPException(400, "需要项目内的 Markdown 相对路径")
    src = await bm(
        "read", project=item.project, identifier=item.source_path, include_frontmatter=True
    )
    if item.checksum and src.get("checksum") and item.checksum != src.get("checksum"):
        raise HTTPException(409, "笔记已被其他客户端更新，请重新读取后再操作")
    new_src, removed = remove_relation_line(
        src.get("content") or "", item.relation_type, item.target
    )
    if not removed:
        raise HTTPException(404, "未找到对应的手动关联")
    await bm(
        "write",
        project=item.project,
        identifier=item.source_path,
        content=new_src,
        expected_checksum=src.get("checksum"),
    )
    return {"ok": True}


@app.get("/api/backup")
async def backup_status():
    return read_backup_status(backup_status_file)


def _oauth_origin(r: Request) -> str:
    return "https://" + r.headers.get("host", "").lower()


def _oauth_error(status: int, code: str, description: str = "") -> JSONResponse:
    body = {"error": code}
    if description:
        body["error_description"] = description
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


async def _parse_oauth_params(r: Request) -> tuple[dict[str, str], dict[str, list[str]]]:
    ct = r.headers.get("content-type", "").lower()
    raw = await r.body()
    if ct.startswith("application/x-www-form-urlencoded"):
        multi = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        flat = {k: v[-1] for k, v in multi.items() if v}
        return flat, multi
    try:
        parsed = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        return {}, {}
    if not isinstance(parsed, dict):
        return {}, {}
    flat: dict[str, str] = {}
    multi: dict[str, list[str]] = {}
    for k, v in parsed.items():
        if isinstance(v, list):
            strs = [str(x) for x in v]
            multi[k] = strs
            if strs:
                flat[k] = strs[-1]
        elif v is not None:
            flat[k] = str(v)
            multi[k] = [str(v)]
    return flat, multi


def _extract_basic_client_creds(r: Request) -> tuple[str | None, str | None]:
    auth = r.headers.get("authorization", "")
    if auth[:6].lower() != "basic ":
        return None, None
    try:
        decoded = base64.b64decode(auth[6:].strip()).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None, None
    if ":" not in decoded:
        return None, None
    cid, csec = decoded.split(":", 1)
    return cid, csec


def _redirect_with_params(redirect_uri: str, params: dict[str, str]) -> RedirectResponse:
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(
        url=f"{redirect_uri}{sep}{urlencode(params)}",
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
async def oauth_protected_resource(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    return JSONResponse(
        protected_resource_metadata(_oauth_origin(r)),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/.well-known/oauth-authorization-server")
async def oauth_authorization_server(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    return JSONResponse(
        authorization_server_metadata(_oauth_origin(r), dcr_enabled=OAUTH_DCR_ENABLED),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/oauth/register")
async def oauth_register(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    if not OAUTH_DCR_ENABLED:
        return _oauth_error(403, "invalid_client_metadata", "Dynamic registration is disabled")
    hits = dcr_hits[r.client.host]
    while hits and hits[0] < now() - 3600:
        hits.popleft()
    if len(hits) >= 20:
        return _oauth_error(429, "temporarily_unavailable", "Too many registrations")
    try:
        payload = await r.json()
    except ValueError:
        return _oauth_error(400, "invalid_client_metadata", "Invalid JSON")
    if not isinstance(payload, dict):
        return _oauth_error(400, "invalid_client_metadata", "Expected JSON object")
    raw_uris = payload.get("redirect_uris")
    if not isinstance(raw_uris, list) or not raw_uris or len(raw_uris) > 10:
        return _oauth_error(400, "invalid_redirect_uri", "redirect_uris must be a non-empty list")
    try:
        valid_uris = [validate_redirect_uri(u) for u in raw_uris]
    except ValueError as exc:
        return _oauth_error(400, "invalid_redirect_uri", str(exc))
    auth_method = str(payload.get("token_endpoint_auth_method") or "none").strip()
    client_name = str(payload.get("client_name") or "MCP Client").strip()
    try:
        client = store.register_oauth_client(
            client_name,
            valid_uris,
            auth_method,
            max_clients=OAUTH_MAX_CLIENTS,
        )
    except ValueError as exc:
        return _oauth_error(400, "invalid_client_metadata", str(exc))
    except OverflowError:
        return _oauth_error(403, "invalid_client_metadata", "Client registration limit reached")
    hits.append(now())
    return JSONResponse(client, status_code=201, headers={"Cache-Control": "no-store"})


@app.get("/oauth/authorize")
async def oauth_authorize_get(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    qp = r.query_params
    response_type = qp.get("response_type", "")
    client_id = qp.get("client_id", "")
    redirect_uri = qp.get("redirect_uri", "")
    code_challenge = qp.get("code_challenge", "")
    code_challenge_method = qp.get("code_challenge_method", "")
    state = qp.get("state", "")
    scope = qp.get("scope", "")
    client = store.get_oauth_client(client_id)
    if not client:
        return _oauth_error(400, "invalid_client", "Unknown client_id")
    if not redirect_uri or redirect_uri not in client["redirect_uris"]:
        return _oauth_error(400, "invalid_redirect_uri", "redirect_uri not registered")
    if response_type != "code":
        return _redirect_with_params(
            redirect_uri, {"error": "unsupported_response_type", "state": state}
        )
    if code_challenge_method != "S256" or not code_challenge:
        return _redirect_with_params(
            redirect_uri, {"error": "invalid_request", "state": state}
        )
    try:
        resource = validate_resource_uri(qp.get("resource"), _oauth_origin(r))
    except ValueError:
        return _redirect_with_params(
            redirect_uri, {"error": "invalid_target", "state": state}
        )
    _, req_agent_scope = parse_requested_scope(scope)
    projects = await active_projects(app.state.pool)
    csrf_token = secrets.token_urlsafe(24)
    logged_in = store.verify_session(r.cookies.get("__Host-hub", ""))
    html_body = render_authorize_page(
        client_name=client["client_name"],
        redirect_uri=redirect_uri,
        client_id=client_id,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        state=state,
        resource=resource,
        requested_scope=req_agent_scope,
        projects=projects,
        csrf_token=csrf_token,
        logged_in=logged_in,
    )
    resp = HTMLResponse(html_body, headers={"Cache-Control": "no-store"})
    resp.set_cookie(
        "__Host-oauth-csrf",
        csrf_token,
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return resp


@app.post("/oauth/authorize")
async def oauth_authorize_post(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    flat, multi = await _parse_oauth_params(r)
    client_id = flat.get("client_id", "")
    redirect_uri = flat.get("redirect_uri", "")
    code_challenge = flat.get("code_challenge", "")
    code_challenge_method = flat.get("code_challenge_method", "")
    state = flat.get("state", "")
    action = flat.get("action", "deny")
    csrf_form = flat.get("csrf_token", "")
    csrf_cookie = r.cookies.get("__Host-oauth-csrf", "")

    client = store.get_oauth_client(client_id)
    if not client or redirect_uri not in client["redirect_uris"]:
        return _oauth_error(400, "invalid_request", "Invalid client or redirect_uri")
    if not csrf_cookie or not csrf_form or not secrets.compare_digest(csrf_cookie, csrf_form):
        return _oauth_error(403, "access_denied", "CSRF validation failed")
    if action != "approve":
        resp = _redirect_with_params(
            redirect_uri, {"error": "access_denied", "state": state}
        )
        resp.delete_cookie("__Host-oauth-csrf", secure=True, httponly=True, samesite="lax")
        return resp
    if code_challenge_method != "S256" or not code_challenge:
        return _redirect_with_params(
            redirect_uri, {"error": "invalid_request", "state": state}
        )
    try:
        resource = validate_resource_uri(flat.get("resource"), _oauth_origin(r))
    except ValueError:
        return _redirect_with_params(
            redirect_uri, {"error": "invalid_target", "state": state}
        )

    logged_in = store.verify_session(r.cookies.get("__Host-hub", ""))
    projects = await active_projects(app.state.pool)
    if not logged_in:
        attempts = failures[r.client.host]
        while attempts and attempts[0] < now() - 300:
            attempts.popleft()
        if len(attempts) >= 10:
            return _oauth_error(429, "temporarily_unavailable", "Too many attempts")
        if not store.verify_admin_password(flat.get("password", "")):
            attempts.append(now())
            html_body = render_authorize_page(
                client_name=client["client_name"],
                redirect_uri=redirect_uri,
                client_id=client_id,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                state=state,
                resource=resource,
                requested_scope=flat.get("scope", "read"),
                projects=projects,
                csrf_token=csrf_cookie,
                logged_in=False,
                error_message="管理密码不正确，请重试。",
            )
            return HTMLResponse(html_body, status_code=401, headers={"Cache-Control": "no-store"})
        attempts.clear()

    scope = "write" if flat.get("scope") == "write" else "read"
    project_mode = "all" if flat.get("project_mode") == "all" else "scoped"
    selected_projects = multi.get("allowed_projects", [])
    valid_ext_ids = {p["external_id"] for p in projects if p.get("external_id")}
    allowed_projects = [p for p in selected_projects if p in valid_ext_ids]
    if project_mode == "scoped" and not allowed_projects:
        html_body = render_authorize_page(
            client_name=client["client_name"],
            redirect_uri=redirect_uri,
            client_id=client_id,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            state=state,
            resource=resource,
            requested_scope=scope,
            projects=projects,
            csrf_token=csrf_cookie,
            logged_in=logged_in,
            error_message="限定项目模式下请至少选择一个项目。",
        )
        return HTMLResponse(html_body, status_code=400, headers={"Cache-Control": "no-store"})

    try:
        ttl_days = int(flat.get("refresh_ttl_days", "30"))
    except ValueError:
        ttl_days = 30
    code = store.create_oauth_code(
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        resource=resource,
        scope=scope,
        project_mode=project_mode,
        allowed_projects=allowed_projects,
        refresh_ttl_days=ttl_days,
    )
    resp = _redirect_with_params(redirect_uri, {"code": code, "state": state})
    resp.delete_cookie("__Host-oauth-csrf", secure=True, httponly=True, samesite="lax")
    return resp


@app.post("/oauth/token")
async def oauth_token(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    flat, _ = await _parse_oauth_params(r)
    basic_id, basic_secret = _extract_basic_client_creds(r)
    client_id = basic_id or flat.get("client_id", "")
    client_secret = basic_secret or flat.get("client_secret")
    grant_type = flat.get("grant_type", "")

    client = store.get_oauth_client(client_id)
    if not client or not store.verify_oauth_client_secret(client, client_secret):
        return _oauth_error(401, "invalid_client", "Client authentication failed")

    if grant_type == "authorization_code":
        code = flat.get("code", "")
        redirect_uri = flat.get("redirect_uri", "")
        code_verifier = flat.get("code_verifier", "")
        grant = store.consume_oauth_code(code, client_id, redirect_uri)
        if not grant:
            return _oauth_error(400, "invalid_grant", "Invalid or expired authorization code")
        if not verify_pkce_s256(code_verifier, grant["code_challenge"]):
            return _oauth_error(400, "invalid_grant", "PKCE verification failed")
        if flat.get("resource"):
            try:
                res = validate_resource_uri(flat.get("resource"), _oauth_origin(r))
            except ValueError:
                return _oauth_error(400, "invalid_target", "Resource mismatch")
            if res != grant["resource"]:
                return _oauth_error(400, "invalid_target", "Resource mismatch")
        issued = store.issue_oauth_tokens(
            client_id=client_id,
            client_name=client["client_name"],
            scope=grant["scope"],
            project_mode=grant["project_mode"],
            allowed_projects=grant["allowed_projects"],
            resource=grant["resource"],
            access_ttl=OAUTH_ACCESS_TTL,
            refresh_ttl_days=grant["refresh_ttl_days"],
        )
        return JSONResponse(
            {
                "access_token": issued["access_token"],
                "token_type": "Bearer",
                "expires_in": issued["expires_in"],
                "refresh_token": issued["refresh_token"],
                "scope": issued["scope"],
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    if grant_type == "refresh_token":
        rt = flat.get("refresh_token", "")
        rotated = store.rotate_oauth_refresh_token(
            rt, client_id, access_ttl=OAUTH_ACCESS_TTL
        )
        if not rotated:
            return _oauth_error(400, "invalid_grant", "Invalid or revoked refresh token")
        return JSONResponse(
            {
                "access_token": rotated["access_token"],
                "token_type": "Bearer",
                "expires_in": rotated["expires_in"],
                "refresh_token": rotated["refresh_token"],
                "scope": rotated["scope"],
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    return _oauth_error(400, "unsupported_grant_type", "Unsupported grant_type")


@app.post("/oauth/revoke")
async def oauth_revoke(r: Request):
    if not OAUTH_ENABLED:
        raise HTTPException(404)
    flat, _ = await _parse_oauth_params(r)
    token = flat.get("token", "")
    if token:
        store.revoke_oauth_token(token)
    return JSONResponse({}, status_code=200, headers={"Cache-Control": "no-store"})


@app.api_route("/mcp", methods=["POST", "DELETE"])
async def mcp(r: Request):
    t0 = time.monotonic()
    auth = r.headers.get("authorization", "")
    token = auth[7:] if auth[:7].lower() == "bearer " else ""
    key = store.authenticate_key(token)
    if not key:
        resp = error(401, "令牌无效或已过期")
        if OAUTH_ENABLED:
            host = r.headers.get("host", "").lower()
            resp.headers["WWW-Authenticate"] = (
                f'Bearer resource_metadata="https://{host}/.well-known/oauth-protected-resource"'
            )
        return resp
    sid = r.headers.get("mcp-session-id")
    if sid and (
        sid not in bindings
        or bindings[sid][0] != key["id"]
        or bindings[sid][1] <= now()
    ):
        return error(404, "会话不存在")
    headers = {
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
    }
    for h in ("mcp-session-id", "mcp-protocol-version"):
        if h in r.headers:
            headers[h] = r.headers[h]
    method = None
    body = None
    tool_name = None
    audit_project = None

    if r.method == "POST":
        try:
            body = await r.json()
            if not isinstance(body, dict):
                raise ValueError
            method = body.get("method")
            if (
                not isinstance(method, str)
                or not (1 <= len(method) <= 128)
                or body.get("jsonrpc") != "2.0"
            ):
                raise ValueError
            params = body.get("params")
            if params is not None and not isinstance(params, dict):
                raise ValueError
            is_notification = "id" not in body
            req_id = None
            if not is_notification:
                req_id = body["id"]
                if not isinstance(req_id, (str, int)) or isinstance(req_id, bool):
                    raise ValueError

            if method in LOCAL_PROTOCOL_METHODS:
                local_headers = {"Cache-Control": "private, no-store"}
                if method == "server/discover":
                    if MCP_SERVER_DISCOVER_MODE == "off":
                        elapsed = int((time.monotonic() - t0) * 1000)
                        store.log_audit(
                            key["id"], method, None, "denied", "method_forbidden", elapsed
                        )
                        return error(403, "不支持此方法")
                    if sid:
                        local_headers["mcp-session-id"] = sid
                    if is_notification:
                        elapsed = int((time.monotonic() - t0) * 1000)
                        store.log_audit(
                            key["id"], method, None, "ok", "protocol_query", elapsed
                        )
                        return Response(status_code=202, headers=local_headers)
                    if MCP_SERVER_DISCOVER_MODE == "enabled":
                        elapsed = int((time.monotonic() - t0) * 1000)
                        store.log_audit(
                            key["id"], method, None, "ok", "protocol_query", elapsed
                        )
                        return JSONResponse(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "resultType": "server",
                                    "supportedVersions": SUPPORTED_MCP_VERSIONS,
                                    "capabilities": {"tools": {}},
                                    "serverInfo": {
                                        "name": "Memory Hub",
                                        "version": APP_VERSION,
                                    },
                                },
                            },
                            headers=local_headers,
                        )
                    # Default compat mode: JSON-RPC -32601 so clients fall back cleanly to initialize
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"], method, None, "ok", "protocol_compat", elapsed
                    )
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32601, "message": "Method not found"},
                        },
                        headers=local_headers,
                    )

                if not MCP_EMPTY_RESOURCES:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"], method, None, "denied", "method_forbidden", elapsed
                    )
                    return error(403, "不支持此方法")
                if not sid:
                    return error(400, "缺少会话标识")
                local_headers["mcp-session-id"] = sid
                if params and "cursor" in params and params["cursor"] is not None:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"], method, None, "ok", "invalid_cursor", elapsed
                    )
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32602, "message": "Invalid cursor"},
                        },
                        headers=local_headers,
                    )
                if is_notification:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"], method, None, "ok", "protocol_query", elapsed
                    )
                    return Response(status_code=202, headers=local_headers)
                payload = (
                    {"resources": []}
                    if method == "resources/list"
                    else {"resourceTemplates": []}
                )
                elapsed = int((time.monotonic() - t0) * 1000)
                store.log_audit(
                    key["id"], method, None, "ok", "protocol_query", elapsed
                )
                return JSONResponse(
                    {"jsonrpc": "2.0", "id": req_id, "result": payload},
                    headers=local_headers,
                )

            if method == "tools/call":
                if not isinstance(params, dict) or not isinstance(
                    params.get("name"), str
                ):
                    raise ValueError
                tool_name = params["name"]
                projects = await active_projects(app.state.pool)
                try:
                    sanitized_args, audit_project = authorize_tool_call(
                        key, tool_name, params.get("arguments"), projects
                    )
                except AuthzError as err:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"],
                        str(tool_name),
                        None,
                        "denied",
                        err.code,
                        elapsed,
                    )
                    return error(err.status, err.message)

                if tool_name == "bm_project_list":
                    store.record_call(key["id"])
                    elapsed = int((time.monotonic() - t0) * 1000)
                    store.log_audit(
                        key["id"], tool_name, None, "ok", None, elapsed
                    )
                    resp_body = filter_project_list_response(
                        projects,
                        key,
                        sanitized_args.get("output_format"),
                        req_id,
                    )
                    resp_headers = {}
                    if sid:
                        resp_headers["mcp-session-id"] = sid
                    return JSONResponse(resp_body, headers=resp_headers)

                body["params"] = {**params, "arguments": sanitized_args}
                store.record_call(key["id"])
            elif method not in CONTROL:
                elapsed = int((time.monotonic() - t0) * 1000)
                store.log_audit(
                    key["id"], method, None, "denied", "method_forbidden", elapsed
                )
                return error(403, "不支持此方法")
        except (ValueError, TypeError, KeyError):
            return error(400, "无效的 MCP 请求")
    elif not sid:
        return error(400, "缺少会话标识")

    try:
        upstream_response = await app.state.http.request(
            r.method, upstream, json=body, headers=headers
        )
    except httpx.HTTPError:
        if method == "tools/call" and tool_name:
            elapsed = int((time.monotonic() - t0) * 1000)
            store.log_audit(
                key["id"],
                tool_name,
                audit_project,
                "upstream_error",
                "upstream_unreachable",
                elapsed,
            )
        return error(502, "上游服务暂不可用，请检查服务状态")

    result_headers = {
        h: upstream_response.headers[h]
        for h in ("mcp-session-id", "content-type", "mcp-protocol-version")
        if h in upstream_response.headers
    }
    if r.method == "DELETE":
        bindings.pop(sid, None)
    elif "mcp-session-id" in result_headers:
        for old, (_, until) in list(bindings.items()):
            if until < now():
                bindings.pop(old, None)
        bindings[result_headers["mcp-session-id"]] = (key["id"], now() + 28800)

    if method == "tools/call" and tool_name:
        elapsed = int((time.monotonic() - t0) * 1000)
        if upstream_response.is_success:
            store.log_audit(
                key["id"], tool_name, audit_project, "ok", None, elapsed
            )
        else:
            store.log_audit(
                key["id"],
                tool_name,
                audit_project,
                "upstream_error",
                f"upstream_{upstream_response.status_code}",
                elapsed,
            )

    content = upstream_response.content
    if method == "tools/list" and upstream_response.is_success:
        allowed = READ if key["scope"] == "read" else READ | WRITE
        content = filter_catalog(
            content, allowed, result_headers.get("content-type", "")
        )
    elif method == "initialize" and upstream_response.is_success:
        content = filter_initialize(content, result_headers.get("content-type", ""))
    return Response(
        content=content,
        status_code=upstream_response.status_code,
        headers=result_headers,
    )


def _rewrite_jsonrpc_body(content: bytes, mime: str, transform) -> bytes:
    def apply_one(data: bytes) -> bytes:
        packet = json.loads(data)
        transform(packet)
        return json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()

    if "text/event-stream" in mime:
        return b"".join(
            b"data: " + apply_one(line[5:]) + b"\n"
            if line.startswith(b"data:") and line[5:].strip()
            else line
            for line in content.splitlines(keepends=True)
        )
    return apply_one(content)


def filter_catalog(content, allowed, mime):
    """Match the advertised tools to the server-enforced permissions."""

    def prune(packet):
        result = packet.get("result") or {}
        if "tools" in result:
            result["tools"] = [t for t in result["tools"] if t["name"] in allowed]

    return _rewrite_jsonrpc_body(content, mime, prune)


def filter_initialize(content, mime):
    """Advertise only the capabilities Memory Hub actually implements."""

    def prune(packet):
        result = packet.get("result")
        if isinstance(result, dict):
            result["capabilities"] = {"tools": {}}

    return _rewrite_jsonrpc_body(content, mime, prune)


if Path("dist").is_dir():
    app.mount("/", StaticFiles(directory="dist", html=True), name="web")

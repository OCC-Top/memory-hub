"""Memory Hub: one administrator, Basic Memory MCP, read-only pgvector metrics."""

import hashlib
import ipaddress
import json
import os
import secrets
import sqlite3
import ssl
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import asyncpg
import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

os.umask(0o077)
config = Path(os.getenv("CONFIG", "/config"))
upstream = os.getenv("MCP_URL", "http://memory:8000/mcp")
networks = [
    ipaddress.ip_network(n) for n in os.getenv("ALLOW_NETS", "127.0.0.1/32").split(",")
]
hosts = set(os.environ["PUBLIC_HOSTS"].split(","))
admin = (config / "admin").read_text().strip()
if len(admin) < 20:
    raise RuntimeError(
        "Provide a random administrator password of at least 20 characters"
    )
db = sqlite3.connect(os.getenv("STATE_DB", "/state/hub.db"), isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS agents(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, prefix TEXT NOT NULL,
 digest TEXT UNIQUE NOT NULL, scope TEXT NOT NULL, created INTEGER NOT NULL,
 expires INTEGER NOT NULL, revoked INTEGER, used INTEGER, calls INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL);
DELETE FROM sessions;
""")
failures = defaultdict(deque)
bindings = {}


def now():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def one(sql, *args):
    return db.execute(sql, args).fetchone()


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


def error(status, msg):
    return JSONResponse({"detail": msg}, status)


@app.middleware("http")
async def access(r: Request, call_next):
    ip = ipaddress.ip_address(r.client.host)
    host = r.headers.get("host", "").lower()
    if host not in hosts or not any(ip in n for n in networks):
        return error(403, "入口不可用")
    path = r.url.path
    if r.headers.get("origin") not in (None, "https://" + host):
        return error(403, "来源不匹配")
    if r.method in ("POST", "PUT", "PATCH"):
        if not r.headers.get("content-type", "").lower().startswith("application/json"):
            return error(415, "需要 JSON")
        size = r.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 9 or int(size) > 4 * 1024 * 1024:
            return error(413, "请求过大或缺少长度")
    if path.startswith("/api/") and path != "/api/login":
        if not one(
            "SELECT 1 FROM sessions WHERE digest=? AND expires>?",
            digest(r.cookies.get("__Host-hub", "")),
            now(),
        ):
            return error(401, "请重新登录")
    response = await call_next(r)
    response.headers.update(
        {
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
            "Cache-Control": "no-store",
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
    if not secrets.compare_digest(data.password.encode(), admin.encode()):
        attempts.append(now())
        raise HTTPException(401, "管理密码不正确")
    attempts.clear()
    session = secrets.token_urlsafe(36)
    db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    db.execute("INSERT INTO sessions VALUES(?,?)", (digest(session), now() + 28800))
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
    db.execute(
        "DELETE FROM sessions WHERE digest=?", (digest(r.cookies["__Host-hub"]),)
    )
    response.delete_cookie("__Host-hub", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


async def bm(tool, **kwargs):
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


@app.get("/api/status")
async def status():
    pool = app.state.pool
    projects = await bm("project_list")
    rows = await pool.fetch("""SELECT p.name, count(e.id) AS notes, max(e.updated_at) AS updated
        FROM project p LEFT JOIN entity e ON p.id=e.project_id WHERE p.is_active GROUP BY p.name""")
    counts = {x["name"]: dict(x) for x in rows}
    metrics = await pool.fetchrow("""SELECT count(*) AS vectors, max(embedding_dims) AS dimensions,
        current_setting('server_version') AS pg, (SELECT extversion FROM pg_extension WHERE extname='vector') AS vector,
        pg_database_size(current_database()) AS bytes FROM search_vector_embeddings""")
    return {
        "projects": [
            {"name": p["name"], "default": p["is_default"], **counts.get(p["name"], {})}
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
        """SELECT e.file_path, e.title,e.updated_at,e.permalink
        FROM entity e JOIN project p ON e.project_id=p.id
        WHERE p.name=$1 AND lower(e.file_path) LIKE '%.md'
        ORDER BY e.updated_at DESC, e.id DESC LIMIT 51 OFFSET $2""",
        project,
        (page - 1) * 50,
    )
    return {"rows": [dict(x) for x in rows[:50]], "more": len(rows) > 50}


@app.get("/api/search")
async def search(
    project: str, q: str, mode: Literal["hybrid", "vector", "text"], page: int = 1
):
    result = await bm(
        "search", project=project, query=q, mode=mode, page=page, page_size=30
    )
    rows = result["results"]
    return {"rows": rows, "more": len(rows) >= 30}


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


@app.get("/api/keys")
async def keys():
    return [
        dict(row)
        for row in db.execute(
            "SELECT id,name,prefix,scope,created,expires,revoked,used,calls FROM agents ORDER BY id DESC"
        )
    ]


@app.post("/api/keys")
async def issue(item: Key):
    token = "mh_" + secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO agents(name,prefix,digest,scope,created,expires) VALUES(?,?,?,?,?,?)",
        (
            item.name,
            token[:10],
            digest(token),
            item.scope,
            now(),
            now() + 86400 * item.days,
        ),
    )
    return {"token": token}


@app.delete("/api/keys/{key}")
async def revoke(key: int):
    db.execute(
        "UPDATE agents SET revoked=? WHERE id=? AND revoked IS NULL", (now(), key)
    )
    return {"ok": True}


# Only forward explicitly supported JSON-RPC operations. Never send client credentials upstream.
READ = {
    "bm_read",
    "bm_search",
    "bm_list",
    "bm_find",
    "bm_recent",
    "bm_context",
    "bm_man",
    "bm_project_list",
}
WRITE = {"bm_edit", "bm_write", "bm_delete", "bm_move"}
CONTROL = {
    "initialize",
    "notifications/initialized",
    "ping",
    "tools/list",
    "notifications/cancelled",
}


@app.api_route("/mcp", methods=["POST", "DELETE"])
async def mcp(r: Request):
    auth = r.headers.get("authorization", "")
    key = one(
        "SELECT id,scope FROM agents WHERE digest=? AND revoked IS NULL AND expires>?",
        digest(auth[7:] if auth[:7].lower() == "bearer " else ""),
        now(),
    )
    if not key:
        return error(401, "令牌无效或已过期")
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
    if r.method == "POST":
        try:
            body = await r.json()
            method = body["method"]
            if not isinstance(method, str) or body.get("jsonrpc") != "2.0":
                raise ValueError
            if method == "tools/call":
                name = body["params"]["name"]
                if name not in READ and not (key["scope"] == "write" and name in WRITE):
                    return error(403, "无此工具权限")
                db.execute(
                    "UPDATE agents SET calls=calls+1,used=? WHERE id=?",
                    (now(), key["id"]),
                )
            elif method not in CONTROL:
                return error(403, "不支持此方法")
        except (ValueError, TypeError, KeyError):
            return error(400, "无效的 MCP 请求")
    elif not sid:
        return error(400, "缺少会话标识")
    upstream_response = await app.state.http.request(
        r.method, upstream, json=body, headers=headers
    )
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
    content = upstream_response.content
    if method == "tools/list" and upstream_response.is_success:
        allowed = READ if key["scope"] == "read" else READ | WRITE
        content = filter_catalog(
            content, allowed, result_headers.get("content-type", "")
        )
    return Response(
        content=content,
        status_code=upstream_response.status_code,
        headers=result_headers,
    )


def filter_catalog(content, allowed, mime):
    """Match the advertised tools to the server-enforced permissions."""

    def prune(data):
        packet = json.loads(data)
        result = packet.get("result") or {}
        if "tools" in result:
            result["tools"] = [t for t in result["tools"] if t["name"] in allowed]
        return json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()

    if "text/event-stream" in mime:
        return b"".join(
            b"data: " + prune(line[5:]) + b"\n"
            if line.startswith(b"data:") and line[5:].strip()
            else line
            for line in content.splitlines(keepends=True)
        )
    return prune(content)


app.mount("/", StaticFiles(directory="dist", html=True), name="web")

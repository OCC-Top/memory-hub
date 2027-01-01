"""Destructive test for an isolated, disposable stack only."""

import asyncio
import os
import secrets
import ssl
from pathlib import Path

import httpx
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

assert os.environ.get("DISPOSABLE_TEST") == "YES"
url = os.environ["TEST_URL"]
ctx = ssl.create_default_context(cafile=os.environ["TEST_CA"])
web = httpx.Client(base_url=url, verify=ctx, timeout=100, trust_env=False)
tag = "test-" + secrets.token_hex(4)


def post(endpoint, **args):
    r = web.post("/api/" + endpoint, json=args)
    assert r.status_code == 200, (endpoint, r.status_code)
    return r.json()


async def check():
    assert web.get("/api/status").status_code == 401
    assert web.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert (
        web.post(
            "/api/login", headers={"Origin": "https://example.org"}, json={}
        ).status_code
        == 403
    )
    post("login", password=Path(os.environ["TEST_PASSWORD_FILE"]).read_text().strip())
    assert web.get("/api/status").status_code == 200
    assert web.post("/api/projects", json={"name": "../invalid"}).status_code == 422
    post("projects", name=tag)
    assert any(p["name"] == tag for p in web.get("/api/status").json()["projects"])
    n = {"project": tag, "path": "forest.md"}
    note = post(
        "write",
        **n,
        title="雨后在山林里采蘑菇",
        content="下过雨以后，我们去山里的森林中采摘蘑菇。雨后采蘑菇是我们最喜欢的活动。",
    )
    first = web.get("/api/read", params=n).json()
    assert first["checksum"] == note["checksum"]
    assert (
        web.post(
            "/api/write", json={**n, "content": "overwrite", "title": "no"}
        ).status_code
        >= 400
    )
    second = post(
        "write",
        **n,
        content=first["content"] + "\n\nForest",
        checksum=first["checksum"],
    )
    for action in ["write", "delete"]:
        r = web.post(
            "/api/" + action,
            json={**n, "checksum": first["checksum"], "content": "stale"},
        )
        assert r.status_code in (400, 409), ("stale", action, r.status_code)
    assert web.get("/api/read", params=n).json()["checksum"] == second["checksum"]
    print(
        "PASS authentication, project creation, edit conflict & stale deletion",
        flush=True,
    )
    for mode, q in [
        ("vector", "Picking mushrooms in the forest after the rain"),
        ("hybrid", "Forest"),
        ("text", "Forest"),
    ]:
        for _ in range(10):
            rows = web.get(
                "/api/search", params=dict(project=tag, mode=mode, q=q)
            ).json()["rows"]
            if any(r.get("file_path") == "forest.md" for r in rows):
                break
            await asyncio.sleep(1)
        else:
            raise AssertionError(mode)
        print("PASS", mode, flush=True)
    assert web.post("/mcp", json={}).status_code == 401
    for scope in ["read", "write"]:
        key = post("keys", name=tag, scope=scope, days=1)["token"]
        keys = web.get("/api/keys").json()
        assert key not in str(keys)
        auth = {"Authorization": "Bearer " + key}
        if scope == "read":
            body = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "bm_delete",
                    "arguments": dict(project=tag, identifier="forest.md"),
                },
            }
            assert web.post("/mcp", headers=auth, json=body).status_code == 403
        async with Client(
            StreamableHttpTransport(url + "/mcp", headers=auth, verify=ctx), timeout=90
        ) as agent:
            tools = [t.name for t in await agent.list_tools()]
            assert (
                "bm_read" in tools
                and ("bm_write" in tools) == (scope == "write")
                and "bm_project_create" not in tools
            )
            result = await agent.call_tool(
                "bm_read", dict(project=tag, identifier="forest.md")
            )
            assert "Forest" in result.content[0].text
            if scope == "write":
                await agent.call_tool(
                    "bm_write",
                    dict(
                        project=tag,
                        identifier="another.md",
                        title="Another",
                        content="Demo",
                    ),
                )
                await agent.call_tool(
                    "bm_delete", dict(project=tag, identifier="another.md")
                )
        assert web.get("/api/keys").json()[0]["calls"] >= 1
        assert web.delete("/api/keys/" + str(keys[0]["id"])).status_code == 200
        assert web.post("/mcp", headers=auth, json={}).status_code == 401
        print("PASS MCP", scope, "and revocation", flush=True)
    post("delete", **n, checksum=second["checksum"])
    assert not web.get("/api/notes", params=dict(project=tag)).json()["rows"]
    post("logout")
    assert web.get("/api/keys").status_code == 401
    print("PASS cleanup and logout")


asyncio.run(check())

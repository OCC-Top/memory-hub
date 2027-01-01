"""Destructive test for an isolated, disposable stack only (V1.0 + V1.1)."""

import asyncio
import json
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
tag_a = "test-a-" + secrets.token_hex(4)
tag_b = "test-b-" + secrets.token_hex(4)


def post(endpoint, **args):
    r = web.post("/api/" + endpoint, json=args)
    assert r.status_code == 200, (endpoint, r.status_code, r.text)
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

    post("projects", name=tag_a)
    post("projects", name=tag_b)
    status = web.get("/api/status").json()
    proj_map = {p["name"]: p for p in status["projects"]}
    assert tag_a in proj_map and tag_b in proj_map

    n_a = {"project": tag_a, "path": "forest.md"}
    n_b = {"project": tag_b, "path": "secret.md"}
    note = post(
        "write",
        **n_a,
        title="雨后在山林里采蘑菇",
        content="下过雨以后，我们去山里的森林中采摘蘑菇。雨后采蘑菇是我们最喜欢的活动。\n\n- links_to [[MissingTarget]]",
    )
    note_b = post(
        "write",
        **n_b,
        title="Beta Secret",
        content="Private content in project B.",
    )
    first = web.get("/api/read", params=n_a).json()
    assert first["checksum"] == note["checksum"]
    assert (
        web.post(
            "/api/write", json={**n_a, "content": "overwrite", "title": "no"}
        ).status_code
        >= 400
    )
    second = post(
        "write",
        **n_a,
        content=first["content"] + "\n\nForest",
        checksum=first["checksum"],
    )
    for action in ["write", "delete"]:
        r = web.post(
            "/api/" + action,
            json={**n_a, "checksum": first["checksum"], "content": "stale"},
        )
        assert r.status_code in (400, 409), ("stale", action, r.status_code)
    assert web.get("/api/read", params=n_a).json()["checksum"] == second["checksum"]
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
                "/api/search", params=dict(project=tag_a, mode=mode, q=q)
            ).json()["rows"]
            if any(r.get("file_path") == "forest.md" for r in rows):
                break
            await asyncio.sleep(1)
        else:
            raise AssertionError(mode)
        print("PASS", mode, flush=True)

    # V1.1: Project-scoped MCP isolation & audit verification
    assert web.post("/mcp", json={}).status_code == 401
    ext_a = proj_map[tag_a]["external_id"]
    for scope in ["read", "write"]:
        issued = post(
            "keys",
            name=f"{tag_a}-{scope}",
            scope=scope,
            days=1,
            project_mode="scoped",
            allowed_projects=[ext_a],
        )
        key = issued["token"]
        key_id = issued["id"]
        keys = web.get("/api/keys").json()
        assert key not in str(keys)
        auth = {"Authorization": "Bearer " + key}

        # Unauthorized project B must be denied (403)
        denied_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "bm_read",
                "arguments": dict(project=tag_b, identifier="secret.md"),
            },
        }
        assert web.post("/mcp", headers=auth, json=denied_body).status_code == 403

        if scope == "write":
            cross_move = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "bm_move",
                    "arguments": dict(
                        project=tag_a,
                        identifier="forest.md",
                        destination="moved.md",
                        destination_project=tag_b,
                    ),
                },
            }
            assert web.post("/mcp", headers=auth, json=cross_move).status_code == 403

        async with Client(
            StreamableHttpTransport(url + "/mcp", headers=auth, verify=ctx), timeout=90
        ) as agent:
            tools = [t.name for t in await agent.list_tools()]
            assert (
                "bm_read" in tools
                and ("bm_write" in tools) == (scope == "write")
                and "bm_project_create" not in tools
            )
            plist = await agent.call_tool("bm_project_list", dict(output_format="json"))
            listed_names = [
                p["name"] for p in json.loads(plist.content[0].text)["projects"]
            ]
            assert listed_names == [tag_a]

            result = await agent.call_tool(
                "bm_read", dict(project=tag_a, identifier="forest.md")
            )
            assert "Forest" in result.content[0].text
            if scope == "write":
                await agent.call_tool(
                    "bm_write",
                    dict(
                        project=tag_a,
                        identifier="another.md",
                        title="Another",
                        content="Demo",
                    ),
                )
                await agent.call_tool(
                    "bm_delete", dict(project=tag_a, identifier="another.md")
                )

        # Verify audit records exist for both ok and denied without leaking secrets
        audit = web.get("/api/audit", params={"agent_id": key_id}).json()
        outcomes = {row["outcome"] for row in audit["rows"]}
        assert "ok" in outcomes and "denied" in outcomes
        assert key not in json.dumps(audit)
        csv_resp = web.get("/api/audit/export", params={"format": "csv", "agent_id": key_id})
        assert csv_resp.status_code == 200 and key not in csv_resp.text

        assert web.delete(f"/api/keys/{key_id}").status_code == 200
        assert web.post("/mcp", headers=auth, json={}).status_code == 401
        print("PASS MCP scoped", scope, "audit & revocation", flush=True)

    # V1.1: Graph and backup status endpoints
    g = web.get("/api/graph", params={"project": tag_a, "limit": 30})
    assert g.status_code in (200, 503), ("graph", g.status_code)
    b = web.get("/api/backup")
    assert b.status_code == 200 and "configured" in b.json()
    print("PASS graph & backup status endpoints", flush=True)

    post("delete", **n_a, checksum=second["checksum"])
    post("delete", **n_b, checksum=note_b["checksum"])
    assert not web.get("/api/notes", params=dict(project=tag_a)).json()["rows"]
    post("logout")
    assert web.get("/api/keys").status_code == 401
    print("PASS cleanup and logout")


asyncio.run(check())

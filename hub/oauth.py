"""OAuth 2.1 protocol helpers and CSP-safe consent page for Memory Hub MCP."""

from __future__ import annotations

import base64
import hashlib
import html
import re
import secrets
from urllib.parse import urlparse

_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """Verify RFC 7636 PKCE S256 challenge using constant-time comparison."""
    if not isinstance(code_verifier, str) or not isinstance(code_challenge, str):
        return False
    if not _VERIFIER_RE.match(code_verifier):
        return False
    computed = (
        base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return secrets.compare_digest(computed, code_challenge)


def validate_redirect_uri(uri: str) -> str:
    """Validate an OAuth 2.1 redirect URI (HTTPS or loopback HTTP only)."""
    if not isinstance(uri, str) or not uri or len(uri) > 512:
        raise ValueError("Invalid redirect_uri")
    if "*" in uri or "\r" in uri or "\n" in uri or " " in uri:
        raise ValueError("Invalid redirect_uri")
    parsed = urlparse(uri)
    if parsed.fragment:
        raise ValueError("redirect_uri must not contain a fragment")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("redirect_uri must not contain credentials")
    if not parsed.hostname:
        raise ValueError("redirect_uri must include a host")
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    if scheme == "https":
        return uri
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return uri
    raise ValueError("redirect_uri must use https or loopback http")


def validate_resource_uri(resource: str | None, origin: str) -> str:
    """Validate RFC 8707 resource parameter against this server's MCP endpoint."""
    canonical = origin.rstrip("/") + "/mcp"
    if not resource:
        return canonical
    cleaned = resource.strip().rstrip("/")
    if cleaned in (canonical, origin.rstrip("/")):
        return canonical
    raise ValueError("invalid_target")


def parse_requested_scope(scope: str | None) -> tuple[str, str]:
    """Return (oauth_scope, agent_scope). Defaults to least-privilege read."""
    if not scope:
        return ("mcp:read", "read")
    tokens = {t.strip().lower() for t in str(scope).split() if t.strip()}
    if "mcp:write" in tokens or "write" in tokens:
        return ("mcp:write", "write")
    return ("mcp:read", "read")


def protected_resource_metadata(origin: str) -> dict:
    """RFC 9728 OAuth 2.0 Protected Resource Metadata for /mcp."""
    base = origin.rstrip("/")
    return {
        "resource": base + "/mcp",
        "authorization_servers": [base],
        "scopes_supported": ["mcp:read", "mcp:write"],
        "bearer_methods_supported": ["header"],
    }


def authorization_server_metadata(origin: str, *, dcr_enabled: bool = True) -> dict:
    """RFC 8414 OAuth 2.0 Authorization Server Metadata."""
    base = origin.rstrip("/")
    meta = {
        "issuer": base,
        "authorization_endpoint": base + "/oauth/authorize",
        "token_endpoint": base + "/oauth/token",
        "revocation_endpoint": base + "/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "none",
            "client_secret_basic",
            "client_secret_post",
        ],
        "scopes_supported": ["mcp:read", "mcp:write"],
    }
    if dcr_enabled:
        meta["registration_endpoint"] = base + "/oauth/register"
    return meta


def render_authorize_page(
    *,
    client_name: str,
    redirect_uri: str,
    client_id: str,
    code_challenge: str,
    code_challenge_method: str,
    state: str,
    resource: str,
    requested_scope: str,
    projects: list[dict],
    csrf_token: str,
    logged_in: bool,
    error_message: str = "",
) -> str:
    """Render a self-contained, CSP-compliant (zero inline script) OAuth 2.1 consent page."""
    esc = html.escape
    redirect_host = urlparse(redirect_uri).netloc or redirect_uri
    read_checked = "checked" if requested_scope != "write" else ""
    write_checked = "checked" if requested_scope == "write" else ""

    project_items = []
    for i, p in enumerate(projects):
        ext_id = str(p.get("external_id") or "")
        pname = str(p.get("name") or ext_id)
        checked = "checked" if (i == 0 or p.get("is_default")) else ""
        project_items.append(
            f'<label class="check-item">'
            f'<input type="checkbox" name="allowed_projects" value="{esc(ext_id)}" {checked} />'
            f'<span>{esc(pname)}</span>'
            f'</label>'
        )
    projects_html = "\n".join(project_items) or '<p class="muted">暂无可用项目</p>'

    err_html = (
        f'<div class="err" role="alert">{esc(error_message)}</div>'
        if error_message
        else ""
    )

    pw_html = (
        ""
        if logged_in
        else (
            '<div class="field">'
            '<label for="mh-oauth-pw">管理密码</label>'
            '<input id="mh-oauth-pw" name="password" type="password" '
            'autocomplete="current-password" placeholder="输入管理密码以确认授权" required />'
            '</div>'
        )
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="color-scheme" content="light dark" />
  <title>授权访问 · Memory Hub</title>
  <style>
    :root {{
      --bg: #f5f6fa;
      --surface: #ffffff;
      --surface-2: #eef0f6;
      --line: rgba(17, 24, 39, 0.1);
      --line-strong: rgba(17, 24, 39, 0.18);
      --ink: #111827;
      --ink-2: #434d63;
      --dim: #667085;
      --accent: #3b4fe0;
      --accent-soft: rgba(59, 79, 224, 0.09);
      --accent-grad: linear-gradient(135deg, #1d4ed8 0%, #4f46e5 52%, #7c3aed 100%);
      --bad: #dc2626;
      --bad-bg: #feecec;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0b0d14;
        --surface: #11141c;
        --surface-2: #181c27;
        --line: rgba(238, 240, 245, 0.1);
        --line-strong: rgba(238, 240, 245, 0.18);
        --ink: #eef0f5;
        --ink-2: #a5aec2;
        --dim: #798399;
        --accent: #748ffc;
        --accent-soft: rgba(116, 143, 252, 0.13);
        --accent-grad: linear-gradient(135deg, #2563eb 0%, #5b50ec 55%, #8b5cf6 100%);
        --bad: #e5484d;
        --bad-bg: rgba(229, 72, 77, 0.15);
      }}
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0; padding: 0; min-height: 100vh;
      background: var(--bg); color: var(--ink);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans SC", sans-serif;
      font-size: 14px; line-height: 1.55;
      display: grid; place-items: center;
    }}
    main {{
      width: min(440px, calc(100vw - 32px));
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: 16px;
      padding: 28px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.08);
      margin: 24px 0;
    }}
    .brand {{
      font-size: 15px; font-weight: 600; color: var(--accent); margin-bottom: 16px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 20px; font-weight: 600; }}
    .sub {{ margin: 0 0 20px; color: var(--ink-2); font-size: 13px; }}
    .meta {{
      background: var(--surface-2); border: 1px solid var(--line);
      border-radius: 10px; padding: 12px; margin-bottom: 16px; font-size: 12.5px;
    }}
    .meta div {{ display: flex; justify-content: space-between; gap: 12px; }}
    .meta div + div {{ margin-top: 6px; padding-top: 6px; border-top: 1px solid var(--line); }}
    .meta span {{ color: var(--dim); }}
    .meta strong {{ font-weight: 500; overflow-wrap: anywhere; text-align: right; }}
    .field {{ margin-top: 16px; }}
    .field > label, fieldset legend {{
      display: block; font-size: 12.5px; font-weight: 500; color: var(--ink-2); margin-bottom: 6px;
    }}
    fieldset {{
      margin: 16px 0 0; padding: 12px; border: 1px solid var(--line-strong);
      border-radius: 10px; background: var(--surface-2);
    }}
    fieldset legend {{ padding: 0 4px; margin-bottom: 0; }}
    input[type="password"], select {{
      width: 100%; height: 38px; padding: 0 12px; border-radius: 8px;
      border: 1px solid var(--line-strong); background: var(--surface); color: var(--ink);
      font: inherit;
    }}
    .check-item {{
      display: flex; align-items: center; gap: 8px; margin-top: 8px;
      font-size: 13px; color: var(--ink); cursor: pointer;
    }}
    .check-item:first-of-type {{ margin-top: 4px; }}
    .err {{
      background: var(--bad-bg); color: var(--bad); border: 1px solid rgba(220,38,38,0.25);
      border-radius: 8px; padding: 10px 12px; margin-bottom: 16px; font-size: 13px;
    }}
    .actions {{ display: flex; gap: 8px; margin-top: 24px; }}
    button {{
      flex: 1; height: 38px; border-radius: 8px; font: inherit; font-weight: 500;
      cursor: pointer; border: 1px solid var(--line-strong); background: var(--surface); color: var(--ink-2);
    }}
    button.primary {{
      background: var(--accent-grad); color: #fff; border-color: transparent;
    }}
    .muted {{ color: var(--dim); font-size: 12.5px; margin: 4px 0 0; }}
  </style>
</head>
<body>
  <main>
    <div class="brand">Memory Hub</div>
    <h1>授权客户端访问</h1>
    <p class="sub"><strong>{esc(client_name)}</strong> 请求通过 OAuth 2.1 访问你的记忆库。</p>
    <div class="meta">
      <div><span>客户端</span><strong>{esc(client_name)}</strong></div>
      <div><span>回调地址</span><strong>{esc(redirect_host)}</strong></div>
      <div><span>目标资源</span><strong>{esc(resource)}</strong></div>
    </div>
    {err_html}
    <form method="post" action="/oauth/authorize">
      <input type="hidden" name="client_id" value="{esc(client_id)}" />
      <input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}" />
      <input type="hidden" name="code_challenge" value="{esc(code_challenge)}" />
      <input type="hidden" name="code_challenge_method" value="{esc(code_challenge_method)}" />
      <input type="hidden" name="state" value="{esc(state)}" />
      <input type="hidden" name="resource" value="{esc(resource)}" />
      <input type="hidden" name="csrf_token" value="{esc(csrf_token)}" />
      {pw_html}
      <fieldset>
        <legend>访问权限</legend>
        <label class="check-item">
          <input type="radio" name="scope" value="read" {read_checked} />
          <span>只读（搜索与读取授权项目）</span>
        </label>
        <label class="check-item">
          <input type="radio" name="scope" value="write" {write_checked} />
          <span>读写及删除（包含创建、修改与删除笔记）</span>
        </label>
      </fieldset>
      <fieldset>
        <legend>项目范围</legend>
        <label class="check-item">
          <input type="radio" name="project_mode" value="scoped" checked />
          <span>仅限下方勾选的项目（推荐）</span>
        </label>
        <label class="check-item">
          <input type="radio" name="project_mode" value="all" />
          <span>全部项目</span>
        </label>
        <div class="field" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--line);">
          {projects_html}
        </div>
      </fieldset>
      <div class="field">
        <label for="mh-oauth-ttl">授权有效期</label>
        <select id="mh-oauth-ttl" name="refresh_ttl_days">
          <option value="30" selected>30 天</option>
          <option value="90">90 天</option>
          <option value="365">365 天</option>
        </select>
      </div>
      <div class="actions">
        <button type="submit" name="action" value="deny">拒绝</button>
        <button type="submit" name="action" value="approve" class="primary">批准授权</button>
      </div>
    </form>
  </main>
</body>
</html>"""

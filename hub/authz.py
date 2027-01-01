"""Project-level authorization engine for Memory Hub MCP gateway."""

from __future__ import annotations

import json
from typing import Any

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
ALL_TOOLS = READ | WRITE
CONTROL = {
    "initialize",
    "notifications/initialized",
    "ping",
    "tools/list",
    "notifications/cancelled",
}


class AuthzError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _resolve_project(ref: Any, projects: list[dict]) -> dict | None:
    if not isinstance(ref, str):
        return None
    val = ref.strip()
    if not val or "\\" in val or "\0" in val:
        return None
    for p in projects:
        if val == p["external_id"] or val == p["name"]:
            return p
    if "/" in val:
        parts = val.split("/")
        if len(parts) == 2 and parts[0] and parts[1] and ".." not in parts:
            for p in projects:
                if parts[1] == p["name"]:
                    return p
    return None


def _is_authorized(key: dict, proj: dict) -> bool:
    if key.get("project_mode") == "all":
        return True
    allowed = set(key.get("allowed_projects") or [])
    return proj["external_id"] in allowed


def _authorized_projects(key: dict, projects: list[dict]) -> list[dict]:
    return [p for p in projects if _is_authorized(key, p)]


def _default_project(key: dict, projects: list[dict]) -> dict:
    auth_projs = _authorized_projects(key, projects)
    if len(auth_projs) == 1:
        return auth_projs[0]
    for p in auth_projs:
        if p.get("is_default"):
            return p
    raise AuthzError(403, "missing_project", "必须明确指定已授权的项目")


def _validate_path_value(
    val: Any,
    allowed_set: list[dict],
    all_projects: list[dict],
) -> None:
    if val is None:
        return
    if not isinstance(val, str):
        raise AuthzError(400, "invalid_arguments", "路径参数格式无效")
    if "\0" in val or "\\" in val:
        raise AuthzError(403, "cross_project_path", "路径包含非法字符")

    allowed_ids = {p["external_id"] for p in allowed_set}
    allowed_names = {p["name"] for p in allowed_set}
    known_ids = {p["external_id"] for p in all_projects}
    known_names = {p["name"] for p in all_projects}

    raw = val.strip()
    if raw.lower().startswith("memory://"):
        rest = raw[len("memory://") :].lstrip("/")
        segs = [s for s in rest.split("/") if s]
        if any(s == ".." for s in segs):
            raise AuthzError(403, "cross_project_path", "路径禁止上级目录跳转")
        if segs:
            first = segs[0]
            if (first in known_names or first in known_ids) and (
                first not in allowed_names and first not in allowed_ids
            ):
                raise AuthzError(403, "cross_project_path", "禁止跨项目访问")
        return

    segs = [s for s in raw.lstrip("/").split("/") if s]
    if any(s == ".." for s in segs):
        raise AuthzError(403, "cross_project_path", "路径禁止上级目录跳转")
    if segs:
        first = segs[0]
        if (first in known_names or first in known_ids) and (
            first not in allowed_names and first not in allowed_ids
        ):
            raise AuthzError(403, "cross_project_path", "禁止跨项目路径访问")


def authorize_tool_call(
    key: dict,
    tool_name: str,
    arguments: Any,
    projects: list[dict],
) -> tuple[dict, str | None]:
    """Validate and canonicalize an MCP tools/call request.

    Returns (sanitized_arguments, audit_project_label).
    Raises AuthzError on any permission or path violation.
    """
    if not isinstance(tool_name, str) or tool_name not in ALL_TOOLS:
        raise AuthzError(403, "unknown_tool", "无此工具权限")
    if tool_name in WRITE and key.get("scope") != "write":
        raise AuthzError(403, "scope_denied", "只读令牌无权执行写入操作")

    if arguments is None:
        args: dict = {}
    elif isinstance(arguments, dict):
        args = dict(arguments)
    else:
        raise AuthzError(400, "invalid_arguments", "工具参数格式无效")

    if tool_name in ("bm_man", "bm_project_list"):
        return args, None

    auth_projs = _authorized_projects(key, projects)

    if tool_name == "bm_search":
        all_flag = bool(args.get("all_projects"))
        proj_list = args.get("projects")
        single_proj = args.get("project")

        if all_flag:
            if key.get("project_mode") == "all":
                _validate_path_value(args.get("identifier"), projects, projects)
                _validate_path_value(args.get("path"), projects, projects)
                return args, "*"
            if not auth_projs:
                raise AuthzError(403, "unauthorized_project", "当前令牌没有已授权的项目")
            args["all_projects"] = False
            args["projects"] = [p["name"] for p in auth_projs]
            args.pop("project", None)
            _validate_path_value(args.get("identifier"), auth_projs, projects)
            _validate_path_value(args.get("path"), auth_projs, projects)
            return args, ",".join(p["name"] for p in auth_projs)

        if proj_list is not None:
            if not isinstance(proj_list, list) or not proj_list:
                raise AuthzError(400, "invalid_arguments", "projects 参数必须是非空列表")
            resolved_list = []
            for ref in proj_list:
                proj = _resolve_project(ref, projects)
                if not proj or not _is_authorized(key, proj):
                    raise AuthzError(403, "unauthorized_project", "包含未授权的项目")
                resolved_list.append(proj)
            args["projects"] = [p["name"] for p in resolved_list]
            _validate_path_value(args.get("identifier"), resolved_list, projects)
            _validate_path_value(args.get("path"), resolved_list, projects)
            return args, ",".join(p["name"] for p in resolved_list)

        if single_proj is not None:
            proj = _resolve_project(single_proj, projects)
            if not proj or not _is_authorized(key, proj):
                raise AuthzError(403, "unauthorized_project", "无权访问该项目")
        else:
            proj = _default_project(key, projects)

        args["project"] = proj["name"]
        _validate_path_value(args.get("identifier"), [proj], projects)
        _validate_path_value(args.get("path"), [proj], projects)
        return args, proj["name"]

    # All other project-scoped tools
    raw_proj = args.get("project")
    if raw_proj is not None:
        src_proj = _resolve_project(raw_proj, projects)
        if not src_proj or not _is_authorized(key, src_proj):
            raise AuthzError(403, "unauthorized_project", "无权访问该项目")
    else:
        src_proj = _default_project(key, projects)

    args["project"] = src_proj["name"]

    if tool_name == "bm_move":
        _validate_path_value(args.get("identifier"), [src_proj], projects)
        _validate_path_value(args.get("path"), [src_proj], projects)
        raw_dst = args.get("destination_project")
        if raw_dst is not None:
            dst_proj = _resolve_project(raw_dst, projects)
            if not dst_proj or not _is_authorized(key, dst_proj):
                raise AuthzError(403, "unauthorized_project", "无权移动到目标项目")
            args["destination_project"] = dst_proj["name"]
            _validate_path_value(args.get("destination"), [dst_proj], projects)
            label = (
                src_proj["name"]
                if dst_proj["external_id"] == src_proj["external_id"]
                else f"{src_proj['name']}->{dst_proj['name']}"
            )
            return args, label
        _validate_path_value(args.get("destination"), [src_proj], projects)
        return args, src_proj["name"]

    for field in ("identifier", "path", "directory"):
        _validate_path_value(args.get(field), [src_proj], projects)
    return args, src_proj["name"]


def filter_project_list_response(
    projects: list[dict],
    key: dict,
    output_format: str | None,
    req_id: Any,
) -> dict:
    """Build a JSON-RPC 2.0 response for bm_project_list containing only authorized projects."""
    visible = _authorized_projects(key, projects)
    if output_format == "json":
        payload = {
            "projects": [
                {
                    "name": p["name"],
                    "external_id": p["external_id"],
                    "is_default": bool(p.get("is_default")),
                }
                for p in visible
            ]
        }
        text = json.dumps(payload, ensure_ascii=False)
    else:
        lines = ["Available projects:"]
        for p in visible:
            lines.append(f"- {p['name']} [{p['external_id']}]")
        if not visible:
            lines.append("(none)")
        text = "\n".join(lines)
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "content": [{"type": "text", "text": text}],
            "structuredContent": {"result": text},
            "isError": False,
        },
    }

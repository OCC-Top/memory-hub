"""Unit tests for hub.authz: project isolation, cross-project paths, batch search, move."""

import json

import pytest

from hub.authz import AuthzError, authorize_tool_call, filter_project_list_response

PROJECTS = [
    {"id": 1, "name": "alpha", "external_id": "ext-alpha", "is_default": True},
    {"id": 2, "name": "beta", "external_id": "ext-beta", "is_default": False},
    {"id": 3, "name": "gamma", "external_id": "ext-gamma", "is_default": False},
]

KEY_ALPHA_READ = {
    "id": 1,
    "scope": "read",
    "project_mode": "scoped",
    "allowed_projects": ["ext-alpha"],
}
KEY_ALPHA_WRITE = {
    "id": 2,
    "scope": "write",
    "project_mode": "scoped",
    "allowed_projects": ["ext-alpha"],
}
KEY_BETA_GAMMA_READ = {
    "id": 3,
    "scope": "read",
    "project_mode": "scoped",
    "allowed_projects": ["ext-beta", "ext-gamma"],
}
KEY_ALL_WRITE = {
    "id": 4,
    "scope": "write",
    "project_mode": "all",
    "allowed_projects": [],
}


def test_scoped_read_allows_authorized_project_by_name_workspace_or_external_id():
    for ref in ("alpha", "local/alpha", "ext-alpha"):
        args, proj = authorize_tool_call(
            KEY_ALPHA_READ, "bm_read", {"project": ref, "identifier": "notes/a.md"}, PROJECTS
        )
        assert args["project"] == "alpha"
        assert proj == "alpha"


def test_scoped_read_denies_other_project_and_unknown_project():
    for ref in ("beta", "local/beta", "ext-beta", "nonexistent"):
        with pytest.raises(AuthzError) as exc:
            authorize_tool_call(
                KEY_ALPHA_READ, "bm_read", {"project": ref, "identifier": "notes/b.md"}, PROJECTS
            )
        assert exc.value.status == 403
        assert exc.value.code == "unauthorized_project"


def test_cross_project_path_smuggling_is_blocked():
    smuggled = [
        {"project": "alpha", "identifier": "beta/secret.md"},
        {"project": "alpha", "identifier": "ext-beta/secret.md"},
        {"project": "alpha", "identifier": "memory://beta/secret"},
        {"project": "alpha", "identifier": "../beta/secret.md"},
        {"project": "alpha", "path": "beta/folder"},
        {"project": "alpha", "directory": "beta"},
    ]
    for payload in smuggled:
        with pytest.raises(AuthzError) as exc:
            authorize_tool_call(KEY_ALPHA_WRITE, "bm_write", payload, PROJECTS)
        assert exc.value.status == 403
        assert exc.value.code == "cross_project_path"


def test_bm_search_global_and_batch_rules():
    # Scoped token with all_projects=True is rewritten to only authorized projects
    args, proj = authorize_tool_call(
        KEY_BETA_GAMMA_READ, "bm_search", {"query": "hello", "all_projects": True}, PROJECTS
    )
    assert args["all_projects"] is False
    assert args["projects"] == ["beta", "gamma"]
    assert proj == "beta,gamma"

    # Batch search containing unauthorized project is rejected
    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(
            KEY_BETA_GAMMA_READ, "bm_search", {"query": "hello", "projects": ["beta", "alpha"]}, PROJECTS
        )
    assert exc.value.code == "unauthorized_project"

    # Omitted project: single-project token auto-fills; multi-project without default is denied
    args_single, proj_single = authorize_tool_call(
        KEY_ALPHA_READ, "bm_search", {"query": "hello"}, PROJECTS
    )
    assert args_single["project"] == "alpha"
    assert proj_single == "alpha"

    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(KEY_BETA_GAMMA_READ, "bm_search", {"query": "hello"}, PROJECTS)
    assert exc.value.code == "missing_project"


def test_bm_move_checks_destination_project_and_destination_path():
    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(
            KEY_ALPHA_WRITE,
            "bm_move",
            {
                "project": "alpha",
                "identifier": "a.md",
                "destination": "b.md",
                "destination_project": "beta",
            },
            PROJECTS,
        )
    assert exc.value.code == "unauthorized_project"

    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(
            KEY_ALPHA_WRITE,
            "bm_move",
            {"project": "alpha", "identifier": "a.md", "destination": "beta/b.md"},
            PROJECTS,
        )
    assert exc.value.code == "cross_project_path"

    args, label = authorize_tool_call(
        KEY_ALL_WRITE,
        "bm_move",
        {
            "project": "alpha",
            "identifier": "a.md",
            "destination": "b.md",
            "destination_project": "ext-beta",
        },
        PROJECTS,
    )
    assert args["destination_project"] == "beta"
    assert label == "alpha->beta"


def test_unknown_tool_and_read_scope_write_attempt():
    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(KEY_ALL_WRITE, "bm_project_create", {"name": "x"}, PROJECTS)
    assert exc.value.code == "unknown_tool"

    with pytest.raises(AuthzError) as exc:
        authorize_tool_call(
            KEY_ALPHA_READ, "bm_delete", {"project": "alpha", "identifier": "a.md"}, PROJECTS
        )
    assert exc.value.code == "scope_denied"

    args, proj = authorize_tool_call(KEY_ALPHA_READ, "bm_man", {"page": "bm_search"}, PROJECTS)
    assert args == {"page": "bm_search"}
    assert proj is None


def test_filter_project_list_response_hides_unauthorized_projects():
    resp_json = filter_project_list_response(PROJECTS, KEY_ALPHA_READ, "json", 1)
    text_json = resp_json["result"]["content"][0]["text"]
    assert resp_json["result"]["structuredContent"] == {"result": text_json}
    data = json.loads(text_json)
    assert [p["name"] for p in data["projects"]] == ["alpha"]

    resp_text = filter_project_list_response(PROJECTS, KEY_BETA_GAMMA_READ, None, 2)
    text = resp_text["result"]["content"][0]["text"]
    assert resp_text["result"]["structuredContent"] == {"result": text}
    assert "beta" in text and "gamma" in text and "alpha" not in text

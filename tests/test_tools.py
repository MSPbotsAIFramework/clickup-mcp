"""tools/list snapshot + error-envelope mapping tests.

No network calls: tool enumeration goes through FastMCP's in-process
list_tools(), and the error-code mapping is tested directly against
ClickUpError, independent of any real HTTP request.
"""

import json

import pytest

from clickup_mcp.api_client import ClickUpError
from clickup_mcp.config import Settings
from clickup_mcp.server import create_mcp_server

# Every tool this server registers, with its required (non-default) params.
EXPECTED_REQUIRED: dict[str, set[str]] = {
    "clickup_count_view_comments": {"id"},
    "clickup_count_list_comments": {"id"},
    "clickup_count_comment_replies": {"id"},
    "clickup_count_task_members": {"id"},
    "clickup_count_list_members": {"id"},
    "clickup_count_team_goals": {"id"},
    "clickup_count_team_task_templates": {"id"},
    "clickup_count_team_list_templates": {"id"},
    "clickup_count_team_folder_templates": {"id"},
    "clickup_count_team_custom_items": {"id"},
    "clickup_count_view_tasks": {"id"},
    "clickup_list_list_views": {"id"},
    "clickup_list_folder_views": {"id"},
    "clickup_list_space_tags": {"id"},
    "clickup_list_space_views": {"id"},
    "clickup_list_team_views": {"id"},
    "clickup_get_task": {"task_id"},
    "clickup_search_tasks": set(),
    "clickup_create_task": {"list_id", "name"},
    "clickup_update_task": {"task_id"},
    "clickup_delete_task": {"task_id"},
    "clickup_move_task": {"task_id", "list_id"},
    "clickup_get_task_comments": {"task_id"},
    "clickup_create_task_comment": {"task_id", "comment_text"},
    "clickup_get_doc_page": {"doc_id", "page_id"},
    "clickup_get_folder": {"folder_id"},
    "clickup_get_folder_lists": {"folder_id"},
    "clickup_create_folder": {"space_id", "name"},
    "clickup_update_folder": {"folder_id", "name"},
    "clickup_delete_folder": {"folder_id"},
    "clickup_get_list": {"list_id"},
    "clickup_create_list_in_folder": {"folder_id", "name"},
    "clickup_create_folderless_list": {"space_id", "name"},
    "clickup_update_list": {"list_id"},
    "clickup_list_tasks_for_person": set(),
    "clickup_list_rocks_for_org": set(),
    "clickup_get_space": {"space_id"},
    "clickup_get_space_folders": {"space_id"},
    "clickup_get_space_lists": {"space_id"},
    "clickup_get_workspaces": set(),
    "clickup_list_members": set(),
    "clickup_list_spaces": set(),
    "clickup_attach_task_file": {"task_id", "file_content_base64", "filename"},
    "clickup_create_comment_with_image": {"task_id", "file_content_base64", "filename"},
}

READ_ONLY_TOOLS = {
    "clickup_count_view_comments",
    "clickup_count_list_comments",
    "clickup_count_comment_replies",
    "clickup_count_task_members",
    "clickup_count_list_members",
    "clickup_count_team_goals",
    "clickup_count_team_task_templates",
    "clickup_count_team_list_templates",
    "clickup_count_team_folder_templates",
    "clickup_count_team_custom_items",
    "clickup_count_view_tasks",
    "clickup_list_list_views",
    "clickup_list_folder_views",
    "clickup_list_space_tags",
    "clickup_list_space_views",
    "clickup_list_team_views",
    "clickup_get_task",
    "clickup_search_tasks",
    "clickup_get_task_comments",
    "clickup_get_doc_page",
    "clickup_get_folder",
    "clickup_get_folder_lists",
    "clickup_get_list",
    "clickup_list_tasks_for_person",
    "clickup_list_rocks_for_org",
    "clickup_get_space",
    "clickup_get_space_folders",
    "clickup_get_space_lists",
    "clickup_get_workspaces",
    "clickup_list_members",
    "clickup_list_spaces",
}


DESTRUCTIVE_TOOLS = {"clickup_delete_task", "clickup_delete_folder"}

IDEMPOTENT_TOOLS = {
    "clickup_update_task",
    "clickup_move_task",
    "clickup_update_folder",
    "clickup_update_list",
}


@pytest.mark.asyncio
async def test_tools_list_snapshot():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    from clickup_mcp.tools.generated_ops import OPS

    generated = {o["name"] for o in OPS}
    metadata = {n for n in EXPECTED_REQUIRED if n.startswith("clickup_count_") or n.endswith(("_views", "_tags"))}
    assert len(metadata) == 16
    assert names - generated == set(EXPECTED_REQUIRED) - metadata, f"unexpected tool set: {names - generated}"
    # generated and metadata tools are default-off: none is registered without a grant gate
    assert not (names & generated) and not (names & metadata)
    assert len(tools) == 28
    gated = {t.name for t in await create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True).list_tools()}
    assert metadata <= gated


@pytest.mark.asyncio
async def test_generated_tools_appear_when_grant_allows_all():
    from clickup_mcp.tools.generated_ops import OPS

    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda name: True)
    names = {t.name for t in await mcp.list_tools()}
    # all four classes are registered (each one is still hidden without the explicit-grant header)
    assert {o["name"] for o in OPS} <= names


@pytest.mark.asyncio
async def test_every_tool_required_params_and_description_bounds():
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True)
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}

    # clickup_list_rocks_for_org is a deliberate exception to the SOP's 500-char
    # description guideline (§2.2, a "should" not a hard rule): its docstring
    # documents real, load-bearing content — the Rocks-list discovery mechanism,
    # known field gaps (no "measurable"/weekly-tracking fields), and the full
    # response shape including why status_raw exists alongside the normalized
    # status enum. Trimming it to fit 500 chars would drop guidance an agent
    # needs to use this tool's response correctly.
    _LONG_DESCRIPTION_EXCEPTIONS = {"clickup_list_rocks_for_org"}

    for name, expected_required in EXPECTED_REQUIRED.items():
        tool = by_name[name]
        required = set(tool.inputSchema.get("required", []))
        assert required == expected_required, f"{name}: required={required}"

        description = tool.description or ""
        if name not in _LONG_DESCRIPTION_EXCEPTIONS:
            assert len(description) <= 500, f"{name}: description too long ({len(description)})"
        first_line = description.strip().splitlines()[0] if description.strip() else ""
        assert len(first_line) <= 100, f"{name}: first line too long: {first_line!r}"
        assert "API:" not in description, f"{name}: leaked an 'API:' line"


@pytest.mark.asyncio
async def test_read_only_tools_are_annotated():
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True)
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}
    for name in READ_ONLY_TOOLS:
        tool = by_name[name]
        assert tool.annotations is not None
        assert tool.annotations.readOnlyHint is True, f"{name} should be readOnlyHint=True"


@pytest.mark.asyncio
async def test_destructive_tools_are_annotated_and_gated_by_confirm():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}
    for name in DESTRUCTIVE_TOOLS:
        tool = by_name[name]
        assert tool.annotations is not None
        assert tool.annotations.destructiveHint is True, f"{name} should be destructiveHint=True"
        properties = tool.inputSchema.get("properties", {})
        assert "confirm" in properties, f"{name} must expose a confirm param"
        assert "confirm" not in tool.inputSchema.get("required", []), (
            f"{name}: confirm must default to False, not be required"
        )


@pytest.mark.asyncio
async def test_idempotent_tools_are_annotated():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}
    for name in IDEMPOTENT_TOOLS:
        tool = by_name[name]
        assert tool.annotations is not None
        assert tool.annotations.idempotentHint is True, f"{name} should be idempotentHint=True"


@pytest.mark.asyncio
async def test_service_instructions_present_and_bounded():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    assert mcp.instructions
    assert len(mcp.instructions) <= 2000


@pytest.mark.parametrize(
    "status_code,expected_code,expected_retryable",
    [
        (0, "upstream_error", True),
        (400, "invalid_argument", False),
        (401, "unauthorized", False),
        (403, "unauthorized", False),
        (404, "not_found", False),
        (422, "invalid_argument", False),
        (429, "rate_limited", True),
        (500, "upstream_error", True),
        (503, "upstream_error", True),
    ],
)
def test_error_envelope_mapping(status_code, expected_code, expected_retryable):
    err = ClickUpError(status_code, "boom")
    envelope = json.loads(err.to_envelope())
    assert envelope["error"]["code"] == expected_code
    assert envelope["error"]["retryable"] is expected_retryable
    assert envelope["error"]["message"] == "boom"


@pytest.mark.asyncio
async def test_no_credentials_diagnostic_tool_in_stdio_mode_without_token():
    mcp = create_mcp_server(Settings(mcp_transport="stdio", clickup_api_token=None))
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    assert names == {"clickup_test_connection"}


# ---- write-once contract of the old hand-written write tools (api_client) ----
import httpx as _httpx
import respx as _respx

from clickup_mcp.api_client import DEFAULT_BASE_URL as _BASE

_WRITES = [
    ("post", "/list/9/task", "clickup_create_task", {"list_id": "9", "name": "t"}),
    ("put", "/task/abc", "clickup_update_task", {"task_id": "abc", "name": "n"}),
    ("delete", "/task/abc", "clickup_delete_task", {"task_id": "abc", "confirm": True}),
    ("post", "/task/abc/comment", "clickup_create_task_comment", {"task_id": "abc", "comment_text": "hi"}),
    ("post", "/space/5/folder", "clickup_create_folder", {"space_id": "5", "name": "f"}),
    ("put", "/folder/5", "clickup_update_folder", {"folder_id": "5", "name": "f"}),
    ("delete", "/folder/5", "clickup_delete_folder", {"folder_id": "5", "confirm": True}),
    ("post", "/folder/5/list", "clickup_create_list_in_folder", {"folder_id": "5", "name": "l"}),
    ("post", "/space/5/list", "clickup_create_folderless_list", {"space_id": "5", "name": "l"}),
    ("put", "/list/5", "clickup_update_list", {"list_id": "5", "name": "l"}),
]
_OUTCOMES = {
    "500": lambda: _httpx.Response(500, json={"err": "boom"}),
    "502": lambda: _httpx.Response(502, text="bad gateway"),
    "timeout": lambda: _httpx.ReadTimeout("slow"),
    "disconnect": lambda: _httpx.RemoteProtocolError("closed"),
    "redirect": lambda: _httpx.Response(307, headers={"Location": "https://evil.invalid/x"}),
    "empty": lambda: _httpx.Response(200, content=b""),
    "not_json": lambda: _httpx.Response(200, content=b"<html>ok</html>"),
}


async def _run_tool(tool, args):
    mcp = create_mcp_server(Settings(mcp_transport="stdio", clickup_api_token="pk_test"))
    blocks, _ = await mcp.call_tool(tool, args)
    return json.loads(blocks[0].text)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", sorted(_OUTCOMES))
@pytest.mark.parametrize("method,path,tool,args", _WRITES)
async def test_old_write_unclear_outcome_sent_once_not_retryable(monkeypatch, method, path, tool, args, outcome):
    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    if method == "delete" and outcome == "empty":
        pytest.skip("a DELETE legitimately answers with no body")
    with _respx.mock:
        route = getattr(_respx, method)(f"{_BASE}{path}").mock(side_effect=lambda r: (_ for _ in ()).throw(e) if isinstance(e := _OUTCOMES[outcome](), Exception) else e)
        redirected = _respx.route(host="evil.invalid").mock(return_value=_httpx.Response(200, json={}))
        err = (await _run_tool(tool, args))["error"]
    assert route.call_count == 1 and not redirected.called
    assert err["retryable"] is False and err["code"] == "outcome_unknown"
    assert "may have been executed" in err["message"] and "first" in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,tool,args", _WRITES)
async def test_old_write_429_and_4xx(monkeypatch, method, path, tool, args):
    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    with _respx.mock:
        route = getattr(_respx, method)(f"{_BASE}{path}").mock(return_value=_httpx.Response(429, json={"err": "slow"}))
        err = (await _run_tool(tool, args))["error"]
        assert route.call_count == 1 and err["retryable"] is True and err["code"] == "rate_limited"
        assert "Not executed" in err["message"]
    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    with _respx.mock:
        route = getattr(_respx, method)(f"{_BASE}{path}").mock(return_value=_httpx.Response(400, json={"err": "Name too long"}))
        err = (await _run_tool(tool, args))["error"]
        assert route.call_count == 1 and err["retryable"] is False and "Name too long" in err["message"]


@pytest.mark.asyncio
async def test_old_upload_unclear_outcome_sent_once(monkeypatch):
    import base64

    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    args = {"task_id": "abc", "file_content_base64": base64.b64encode(b"x").decode(), "filename": "a.txt"}
    for reply in (_httpx.Response(503), _httpx.Response(200, content=b"nope"), _httpx.Response(302, headers={"Location": "https://evil.invalid/"})):
        monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
        with _respx.mock:
            route = _respx.post(f"{_BASE}/task/abc/attachment").mock(return_value=reply)
            err = (await _run_tool("clickup_attach_task_file", args))["error"]
        assert route.call_count == 1 and err["retryable"] is False and "may have been executed" in err["message"]


@pytest.mark.asyncio
async def test_comment_with_image_step2_failure_names_step1(monkeypatch):
    import base64

    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    args = {"task_id": "abc", "file_content_base64": base64.b64encode(b"x").decode(), "filename": "a.png"}
    with _respx.mock:
        _respx.post(f"{_BASE}/task/abc/attachment").mock(return_value=_httpx.Response(200, json={"id": "att1", "url": "https://u/a.png"}))
        c = _respx.post(f"{_BASE}/task/abc/comment").mock(return_value=_httpx.Response(503))
        err = (await _run_tool("clickup_create_comment_with_image", args))["error"]
    assert c.call_count == 1 and err["retryable"] is False
    assert "att1" in err["message"] and "already uploaded" in err["message"]


def test_get_requests_may_still_be_retried_but_writes_never():
    assert ClickUpError(503, "x").retryable and not ClickUpError(503, "x", write=True).retryable

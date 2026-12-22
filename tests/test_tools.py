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
    "clickup_rename_checklist": {"team_id", "task_id", "checklist_id", "expected_name", "new_name"},
    "clickup_rename_checklist_item": {"team_id", "task_id", "checklist_id", "item_id", "expected_name", "new_name"},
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
    "clickup_list_list_fields": {"id"},
    "clickup_list_folder_views": {"id"},
    "clickup_list_folder_fields": {"id"},
    "clickup_list_space_tags": {"id"},
    "clickup_list_space_views": {"id"},
    "clickup_list_space_fields": {"id"},
    "clickup_list_team_views": {"id"},
    "clickup_list_team_fields": {"id"},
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
    "clickup_list_list_fields",
    "clickup_list_folder_views",
    "clickup_list_folder_fields",
    "clickup_list_space_tags",
    "clickup_list_space_views",
    "clickup_list_space_fields",
    "clickup_list_team_views",
    "clickup_list_team_fields",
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

DESTRUCTIVE_TOOLS = {"clickup_rename_checklist","clickup_rename_checklist_item", "clickup_delete_task", "clickup_delete_folder"}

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
    assert names - generated == set(EXPECTED_REQUIRED), f"unexpected tool set: {names - generated}"
    # generated tools are default-off: none appear without a grant gate
    assert not (names & generated)
    assert len(tools) == 50


@pytest.mark.asyncio
async def test_generated_tools_appear_when_grant_allows_all():
    from clickup_mcp.tools.generated_ops import OPS

    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda name: True)
    names = {t.name for t in await mcp.list_tools()}
    # only the SERVED classes (plain reads) are registered; write / high_risk / restricted_read stay out
    assert {o["name"] for o in OPS if o["cls"] == "read"} <= names
    assert not {o["name"] for o in OPS if o["cls"] != "read"} & names


@pytest.mark.asyncio
async def test_every_tool_required_params_and_description_bounds():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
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
    mcp = create_mcp_server(Settings(mcp_transport="http"))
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

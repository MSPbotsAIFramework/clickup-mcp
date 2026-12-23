"""Regression check at tools/list. No vendor requests."""
import asyncio

from clickup_mcp.server import Settings, create_mcp_server


EXPECTED = {
    "clickup_attach_task_file": False,
    "clickup_create_comment_with_image": False,
    "clickup_create_folder": False,
    "clickup_create_folderless_list": False,
    "clickup_create_list_in_folder": False,
    "clickup_create_task": False,
    "clickup_create_task_comment": False,
    "clickup_delete_folder": False,
    "clickup_delete_task": False,
    "clickup_move_task": False,
    "clickup_update_folder": False,
    "clickup_update_list": False,
    "clickup_update_task": False,
}


def test_read_only_contract():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    for name, expected in EXPECTED.items():
        assert tools[name].annotations.readOnlyHint is expected, name

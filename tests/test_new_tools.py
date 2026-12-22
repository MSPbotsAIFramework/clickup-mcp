"""New tools (T-725): marked, listed and answered only with the X-MSPbots-New-Tools header.

existing_tools.json is tools/list as it was before the first new tool, in full. It is a frozen
list, not a snapshot to refresh: a tool added later must carry the mark, never join the file.
"""

import json
from pathlib import Path

import httpx
import pytest
import respx
from starlette.testclient import TestClient

from clickup_mcp.__main__ import _build_http_app
from clickup_mcp.config import Settings
from clickup_mcp.new_tools import new_tools_var
from clickup_mcp.server import create_mcp_server

EXISTING = json.loads((Path(__file__).parent / "existing_tools.json").read_text())
# The existing tools without readOnlyHint=true. They must not be taken for new ones.
UNMARKED = {
    "clickup_create_folder",
    "clickup_update_folder",
    "clickup_delete_folder",
    "clickup_create_list_in_folder",
    "clickup_create_folderless_list",
    "clickup_update_list",
    "clickup_create_task",
    "clickup_update_task",
    "clickup_delete_task",
    "clickup_move_task",
    "clickup_create_task_comment",
    "clickup_attach_task_file",
    "clickup_create_comment_with_image",
}
NEW = {
    "clickup_get_list_custom_fields": ({"list_id": "9"}, "/list/9/field"),
    "clickup_get_space_tags": ({"space_id": "9"}, "/space/9/tag"),
    "clickup_get_comment_replies": ({"comment_id": "9"}, "/comment/9/reply"),
}
BASE = "https://api.clickup.com/api/v2"


@pytest.fixture
def client():
    settings = Settings(mcp_transport="http")
    with TestClient(_build_http_app(create_mcp_server(settings), settings)) as c:
        yield c


def rpc(client, method, params=None, **headers):
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={
            "Accept": "application/json, text/event-stream",
            "X-Clickup-Token": "pk_test",
            **headers,
        },
    )
    assert resp.status_code == 200
    return resp.json()["result"]


MARK = {"X-MSPbots-New-Tools": "1"}


def test_without_the_header_the_list_is_the_old_one_word_for_word(client):
    assert rpc(client, "tools/list")["tools"] == EXISTING
    assert rpc(client, "tools/list", **{"X-MSPbots-New-Tools": "0"})["tools"] == EXISTING


def test_with_the_header_new_tools_are_added_and_marked(client):
    tools = rpc(client, "tools/list", **MARK)["tools"]
    assert [t for t in tools if t["name"] not in NEW] == EXISTING
    added = {t["name"]: t for t in tools if t["name"] in NEW}
    assert set(added) == set(NEW)
    for tool in added.values():
        assert tool["_meta"] == {"requiresExplicitGrant": True}
        assert tool["annotations"]["readOnlyHint"] is True
    assert rpc(client, "tools/list")["tools"] == EXISTING  # nothing left over for the next request


def test_unmarked_existing_tools_stay_and_are_not_new():
    by_name = {t["name"]: t for t in EXISTING}
    assert len(EXISTING) == 28
    assert {
        n for n, t in by_name.items() if not (t.get("annotations") or {}).get("readOnlyHint")
    } == UNMARKED
    assert not [n for n, t in by_name.items() if "requiresExplicitGrant" in (t.get("_meta") or {})]


async def unmarked_additions(mcp) -> set[str]:
    """Tools beside the frozen list that do not carry the mark: this must be empty."""
    token = new_tools_var.set(True)
    try:
        tools = await mcp.list_tools()
    finally:
        new_tools_var.reset(token)
    known = {t["name"] for t in EXISTING}
    return {
        t.name
        for t in tools
        if t.name not in known and (t.meta or {}).get("requiresExplicitGrant") is not True
    }


@pytest.mark.asyncio
async def test_every_added_tool_is_marked():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    missing = await unmarked_additions(mcp)
    assert not missing, f"new tools need meta=NEW_TOOL (new_tools.py): {missing}"

    @mcp.tool()
    async def clickup_forgot_the_mark() -> str:
        """A tool added without the mark."""
        return ""

    assert await unmarked_additions(mcp) == {"clickup_forgot_the_mark"}  # the check does catch it


@respx.mock
@pytest.mark.parametrize("name", NEW)
def test_new_tool_answers_only_with_the_header(client, name):
    arguments, path = NEW[name]
    route = respx.get(BASE + path).mock(return_value=httpx.Response(200, json={"ok": 1}))
    params = {"name": name, "arguments": arguments}

    refused = rpc(client, "tools/call", params)
    unknown = rpc(client, "tools/call", {"name": "clickup_nope", "arguments": {}})
    assert refused["isError"] is True and not route.called
    assert refused["content"][0]["text"] == unknown["content"][0]["text"].replace(
        "clickup_nope", name
    )

    # The header is no permission: whoever sends it gets the call, with the token sent along.
    answered = rpc(client, "tools/call", params, **MARK)
    assert not answered.get("isError") and json.loads(answered["content"][0]["text"]) == {"ok": 1}
    assert route.calls.last.request.headers["Authorization"] == "pk_test"


@respx.mock
def test_new_tool_reports_clickup_errors(client):
    respx.get(BASE + "/list/9/field").mock(
        return_value=httpx.Response(404, json={"err": "List not found"})
    )
    out = rpc(
        client,
        "tools/call",
        {"name": "clickup_get_list_custom_fields", "arguments": {"list_id": "9"}},
        **MARK,
    )
    assert json.loads(out["content"][0]["text"])["error"]["code"] == "not_found"


def test_header_does_not_replace_the_token(client):
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Accept": "application/json, text/event-stream", **MARK},
    )
    assert resp.status_code == 401

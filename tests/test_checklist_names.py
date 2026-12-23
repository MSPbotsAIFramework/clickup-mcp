import asyncio
from dataclasses import replace, asdict
from unittest.mock import AsyncMock
import httpx
import pytest
import respx
import json
from mcp.server.fastmcp import FastMCP
from clickup_mcp.api_client import ClickUpClient
from clickup_mcp.tools.checklist_names import Rename, Approval, register

CHECK = Rename("clickup_rename_checklist", "7", "abc", "list-1", None, "Alpha", "Beta")
ITEM = replace(CHECK, tool="clickup_rename_checklist_item", item_id="item-1")
TASK = "https://api.clickup.com/api/v2/task/abc"
URL = "https://api.clickup.com/api/v2/checklist/list-1"


def row(r, name):
    check = {
        "id": "list-1",
        "task_id": "abc",
        "name": name if not r.item_id else "private",
        "items": [{"id": "item-1", "name": name if r.item_id else "private"}],
    }
    return {"id": "abc", "team_id": "7", "description": "private", "checklists": [check]}


def server(change, payload=None):
    lease = Approval("tenant", "conn", "actor", change, ClickUpClient("synthetic"))
    consumer = AsyncMock(return_value=lease if payload is None else payload)
    mcp = FastMCP()
    register(mcp, consume=consumer)
    return mcp, consumer


async def call(mcp, change, confirm=True):
    args = asdict(change)
    args.pop("tool")
    if change.item_id is None:
        args.pop("item_id")
    result = await mcp.call_tool(change.tool, {**args, "confirm": confirm})
    return json.loads(result[0][0].text)


@pytest.mark.asyncio
@pytest.mark.parametrize("r", [CHECK, ITEM])
@pytest.mark.parametrize("reverse", [False, True])
@respx.mock
async def test_update(r, reverse):
    if reverse:
        r = replace(r, expected_name="Beta", new_name="Alpha")
    mcp, _ = server(r)
    tool = next(t for t in await mcp.list_tools() if t.name == r.tool)
    assert tool.meta["requiresExplicitGrant"] is True and tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True and tool.annotations.idempotentHint is False
    assert tool.meta["operationId"] == ("EditChecklistItem" if r.item_id else "EditChecklist")
    old = row(r, r.expected_name)
    new = row(r, r.new_name)
    respx.get(TASK).mock(side_effect=[httpx.Response(200, json=old), httpx.Response(200, json=new)])
    route = respx.put(URL + ("/checklist_item/item-1" if r.item_id else "")).respond(
        200, json={"checklist": new["checklists"][0]} if r.item_id else {}
    )
    assert await call(mcp, r) == {
        "task_id": "abc",
        "checklist_id": "list-1",
        "item_id": r.item_id,
        "renamed": True,
    }
    assert json.loads(route.calls[0].request.content) == {"name": r.new_name}
    assert [c.request.method for c in respx.calls] == ["GET", "PUT", "GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize("r", [CHECK, ITEM])
@pytest.mark.parametrize("grant", [True, False, "true", 1, {"allowed": True}])
@respx.mock
async def test_denied(r, grant):
    disabled = FastMCP()
    register(disabled)
    assert "error" in await call(disabled, r)
    mcp, _ = server(r, grant)
    assert "error" in await call(mcp, r)
    assert not respx.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [None, "true", 1, False])
@respx.mock
async def test_strict(flag):
    mcp, provider = server(CHECK)
    try:
        assert "error" in await call(mcp, CHECK, flag)
    except Exception as e:
        assert "confirm" in str(e)
    provider.assert_not_awaited()
    assert not respx.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        dict(team_id="9"),
        dict(task_id="../abc"),
        dict(checklist_id="other"),
        dict(item_id="item-2"),
        dict(expected_name="Other"),
        dict(new_name="Other"),
        dict(new_name="x" * 101),
        dict(new_name="x\ry"),
    ],
)
@respx.mock
async def test_scope(bad):
    mcp, _ = server(ITEM)
    assert "error" in await call(mcp, replace(ITEM, **bad))
    assert "error" in await call(mcp, CHECK)
    assert not respx.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", ["team_id", "id", "checklist", "item", "stale", "task", "ambiguous"]
)
@respx.mock
async def test_preflight(failure):
    mcp, _ = server(ITEM)
    obj = row(ITEM, "Alpha")
    checklist = obj["checklists"][0]
    if failure in ["id", "team_id"]:
        obj[failure] = "other"
    elif failure == "checklist":
        obj["checklists"].append(checklist)
    elif failure == "item":
        checklist["items"] = []
    elif failure == "stale":
        checklist["items"][0]["name"] = "private"
    elif failure == "task":
        checklist["task_id"] = "other"
    else:
        checklist["items"] *= 2
    respx.get(TASK).respond(200, json=obj)
    result = await call(mcp, ITEM)
    assert "error" in result and "private" not in str(result)
    assert len(respx.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("r", [CHECK, ITEM])
@pytest.mark.parametrize(
    "code", [307, 403, 429, 500, 503, "stale", "read_failure", "read_timeout", "write_timeout"]
)
@respx.mock
async def test_replay(r, code):
    mcp, _ = server(r)
    old = row(r, "Alpha")
    second = (
        httpx.Response(200, json=old)
        if code == "stale"
        else httpx.ReadTimeout("private")
        if code == "read_timeout"
        else httpx.Response(503)
    )
    respx.get(TASK).mock(side_effect=[httpx.Response(200, json=old), second])
    route = respx.put(URL + ("/checklist_item/item-1" if r.item_id else ""))
    if code == "write_timeout":
        route.mock(side_effect=httpx.ReadTimeout("private"))
    elif type(code) is int:
        route.respond(code, json=old, headers={"Location": "https://fixture.invalid"})
    else:
        route.respond(200, json={"checklist": row(r, "Beta")["checklists"][0]})
    results = await asyncio.gather(call(mcp, r), call(mcp, r))
    assert {v["error"]["code"] for v in results} == {"upstream_error", "unauthorized"}
    assert not any(v["error"]["retryable"] for v in results)
    assert "private" not in str(results) and route.call_count == 1
    assert len(respx.calls) == (3 if code in ["read_failure", "read_timeout", "stale"] else 2)

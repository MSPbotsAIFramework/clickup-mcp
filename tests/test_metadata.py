import json
import pytest
from unittest.mock import AsyncMock
from mcp.server.fastmcp import FastMCP
from clickup_mcp.tools.metadata import register, PAIRS, COUNTS
from mcp.server.fastmcp.exceptions import ToolError


@pytest.mark.asyncio
@pytest.mark.parametrize("scope,resource", PAIRS)
async def test_metadata(scope, resource):
    key = resource + "s"
    name = f"clickup_list_{scope}_{key}"
    client = AsyncMock()
    client.get.return_value = {key: [{"name": "test", "values": "hidden", "settings": "hidden"}]}
    for checker in (None, lambda _: False, lambda n: n == name):
        app = FastMCP("test")
        register(app, lambda: client, check_grant=checker)

        async def run(id):
            blocks, _ = await app.call_tool(name, {"id": id})
            return json.loads(blocks[0].text)

        if not checker:  # no grant gate: nothing is registered
            with pytest.raises(ToolError, match="Unknown tool"):
                await run("1")
            continue
        if not checker(name):
            assert (await run("1"))["error"]["code"] == "unauthorized"
            client.get.assert_not_called()
            continue
        assert (await run("../1"))["error"]["code"] == "invalid_argument"
        assert await run("1") == {key: [{"name": "test"}]}
        client.get.assert_awaited_once_with(f"/{scope}/1/{resource}")


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix,scope,resource,key,op", COUNTS)
async def test_counts(suffix, scope, resource, key, op):
    name = f"clickup_count_{suffix}"
    client = AsyncMock()
    client.get.return_value = {key: [{"email": "secret"}]}
    paged = resource in ("taskTemplate", "task")
    for grant in (None, False, 1, True):
        app = FastMCP("test")
        register(
            app,
            lambda: client,
            check_grant=None if grant is None else lambda n: n == name and grant,
        )

        async def run(**args):
            blocks, _ = await app.call_tool(name, args)
            return json.loads(blocks[0].text)

        if grant is None:
            with pytest.raises(ToolError, match="Unknown tool"):
                await run(id="2")
            continue
        if grant is not True:
            assert (await run(id="2"))["error"]["code"] == "unauthorized"
            client.get.assert_not_called()
            continue
        assert (await run(id="../2"))["error"]["code"] == "invalid_argument"
        if paged:
            for page in (True, -1, 2147483648):
                with pytest.raises(ToolError):
                    await run(id="2", page=page)
        params = {"page": 3} if paged else {}
        assert await run(id="2", **params) == {"page_count": 1, **params}
        client.get.assert_awaited_once_with(f"/{scope}/2/{resource}", params=params or None)
        client.get.return_value = {key: "secret"}
        assert (await run(id="2"))["error"]["code"] == "upstream_error"

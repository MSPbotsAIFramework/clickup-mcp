import json
import pytest
from unittest.mock import AsyncMock
from mcp.server.fastmcp import FastMCP
from clickup_mcp.tools.metadata import register, PAIRS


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

        if not checker or not checker(name):
            assert (await run("1"))["error"]["code"] == "unauthorized"
            client.get.assert_not_called()
            continue
        assert (await run("../1"))["error"]["code"] == "invalid_argument"
        assert await run("1") == {key: [{"name": "test"}]}
        client.get.assert_awaited_once_with(f"/{scope}/1/{resource}")

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest, httpx
from clickup_mcp.generated_ops import BASE, TOOLS, PREFIX
from clickup_mcp.generated_runtime import register
from clickup_mcp.server import create_mcp_server
from clickup_mcp.config import Settings
from mcp.server.fastmcp import FastMCP
from jsonschema import Draft202012Validator, FormatChecker


def fixture(s):
    if "const" in s:
        return s["const"]
    if "enum" in s:
        return s["enum"][0]
    if s["type"] == "object":
        keys = s["required"] or list(s["properties"])[: s.get("minProperties", 0)]
        return {k: fixture(s["properties"][k]) for k in keys}
    if s["type"] == "array":
        return [fixture(s["items"]) for _ in range(max(1, s.get("minItems", 0)))]
    if s["type"] == "boolean":
        return False
    if s["type"] == "string":
        return {
            "date": "2026-01-01",
            "date-time": "2026-01-01T12:00:00Z",
            "uuid": "11111111-1111-4111-8111-111111111111",
        }.get(s.get("format"), "1" * max(1, s.get("minLength", 0)))
    return min(s["maximum"], max(1, s["minimum"]))


@pytest.mark.asyncio
async def test_all_generated(monkeypatch):
    active = create_mcp_server(Settings(mcp_transport="http"), enable_generated=True)
    old = create_mcp_server(Settings(mcp_transport="http"))
    assert {x.name for x in await active.list_tools()} == set(TOOLS) | {
        x.name for x in await old.list_tools()
    }
    mcp = FastMCP("test")
    client = SimpleNamespace(_base_url=BASE, _headers={"Authorization": "synthetic"})
    grants = []

    def consume(*args):
        return args == grants.pop()

    register(mcp, lambda: client, consume)
    send = AsyncMock(
        return_value=httpx.Response(
            200, json={"data": [{"id": "1", "secret": "hidden"}]}
        )
    )
    monkeypatch.setattr(httpx.AsyncClient, "request", send)

    async def call(service, name, args):
        out = await service.call_tool(name, args)
        if isinstance(out, tuple):
            out = out[0]
        return json.loads(out[0].text)

    for t in await mcp.list_tools():
        s = t.inputSchema
        a = fixture(s)
        Draft202012Validator(s, format_checker=FormatChecker()).validate(a)
        assert t.meta["requiresExplicitGrant"] is True
        method = t.meta["method"]
        assert t.annotations.readOnlyHint == (method == "GET")
        route = t.meta["path"].format(**a.get("path", {}))
        assert "error" in await call(active, t.name, a)
        if method != "GET":
            assert "error" in await call(mcp, t.name, a | {"confirm": False})
        grants.append(False)
        assert "error" in await call(mcp, t.name, a)
        send.assert_not_called()
        approved = (
            client,
            t.name,
            method,
            route,
            json.dumps(a, sort_keys=True, separators=(",", ":")),
        )
        grants.append(approved)
        out = await call(mcp, t.name, a)
        assert out.get("status") == 200 and "hidden" not in str(out), (t.name, out)
        send.assert_awaited_once()
        assert send.call_args.args == (method, BASE + route[len(PREFIX) :])
        assert send.call_args.kwargs["json"] == a.get("body")
        assert send.call_args.kwargs["params"] == a.get("query")
        send.reset_mock()
        if method != "GET":
            send.side_effect = httpx.ReadTimeout("hidden")
            grants.append(approved)
            out = await call(mcp, t.name, a)
            assert out["error"] == {"code": "outcome_unknown", "retryable": False}
            send.assert_awaited_once()
            send.side_effect = None
            send.reset_mock()
        assert not grants

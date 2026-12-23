# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Tools shipped switched off, over HTTP as a gateway or the Context Engine calls this server. Transport is mocked."""
import httpx
import pytest
from starlette.testclient import TestClient

from clickup_mcp.__main__ import _build_http_app
from clickup_mcp.config import Settings
from clickup_mcp.server import create_mcp_server
from clickup_mcp.tools import explicit, metadata
from clickup_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
SETTINGS = Settings(mcp_transport="http")
METADATA = {f"clickup_list_{s}_{r}s" for s, r in metadata.PAIRS} | {f"clickup_count_{c[0]}" for c in metadata.COUNTS}
GENERATED_READ = {op["name"] for op in OPS if op["cls"] in ("read", "restricted_read", "write", "high_risk")}
NEW = GENERATED_READ | METADATA


def _simple_read():
    for op in OPS:
        if op["cls"] == "read" and not op["body"] and all(p["req"] and p["loc"] == "path" for p in op["params"]):
            return op
    raise AssertionError("no simple read op")


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        return httpx.Response(200, json={"ok": True}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    app = _build_http_app(create_mcp_server(SETTINGS, check_grant=explicit.opened), SETTINGS)
    with TestClient(app) as client:

        def call(method, params=None, headers=None):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                headers={"Accept": "application/json, text/event-stream", "X-Clickup-Token": "pk_test", **(headers or {})},
            )
            assert r.status_code == 200, r.text
            return r.json()["result"]

        call.sent = sent
        yield call


def tools(result):
    return {t["name"]: t for t in result["tools"]}


@pytest.mark.asyncio
async def test_list_without_the_header_is_what_it_was_before(rpc):
    # before this change production passed no check_grant: none of the generated tools existed, and the metadata
    # tools (new in this branch) were not gated yet. Everything else is unchanged.
    plain = create_mcp_server(SETTINGS)
    before = {t.name: t for t in await plain.list_tools()}
    listed = tools(rpc("tools/list"))
    assert set(listed) == set(before) - METADATA
    assert not (set(listed) & NEW)
    for name, t in listed.items():
        assert t["description"] == before[name].description


def test_listed_only_with_the_header(rpc):
    before = tools(rpc("tools/list"))
    after = tools(rpc("tools/list", headers=OPEN))
    new = set(after) - set(before)
    assert new == NEW
    assert all(after[n]["_meta"][explicit.MARK] is True for n in new)
    assert {n: after[n] for n in before} == before  # the tools in use are listed exactly as before
    assert set(tools(rpc("tools/list"))) == set(before)


def test_a_new_tool_is_refused_without_the_header_and_runs_with_it(rpc):
    op = _simple_read()
    call = {"name": op["name"], "arguments": {p["py"]: "1" for p in op["params"]}}
    refused = rpc("tools/call", call)
    assert refused["isError"] and "Unknown tool" in refused["content"][0]["text"]
    assert not rpc.sent
    assert not rpc("tools/call", call, OPEN).get("isError")
    assert len(rpc.sent) == 1


@pytest.mark.parametrize("name", sorted(METADATA)[:3] + sorted(METADATA)[-2:])
def test_metadata_tools_are_refused_without_the_header(rpc, name):
    assert rpc("tools/call", {"name": name, "arguments": {"id": "1"}})["isError"]
    assert not rpc.sent


@pytest.mark.parametrize("cls", ["write", "high_risk", "restricted_read"])
def test_the_header_is_the_only_switch_for_writes_and_restricted_reads(rpc, cls):
    names = [op["name"] for op in OPS if op["cls"] == cls]
    assert names
    # without the header: not listed, and a call looks like a call to a tool that does not exist
    assert not (set(names) & set(tools(rpc("tools/list"))))
    for name in names[:5]:
        res = rpc("tools/call", {"name": name, "arguments": {}})
        assert res["isError"] and "Unknown tool" in res["content"][0]["text"]
    assert not rpc.sent
    # with it: listed, marked, and no second switch (no confirm parameter) on any of them
    listed = tools(rpc("tools/list", headers=OPEN))
    assert set(names) <= set(listed)
    for name in names:
        assert listed[name]["_meta"][explicit.MARK] is True
        assert "confirm" not in listed[name]["inputSchema"].get("properties", {})

"""Round-2 review fixes: drop pattern, demotions, paging, empty-body writes, old tool contract."""
import asyncio
import json
import re

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from clickup_mcp.api_client import ClickUpClient, ClickUpError
from clickup_mcp.server import Settings, create_mcp_server
from clickup_mcp.tools import generated as G
from clickup_mcp.tools import generated_shape as S
from clickup_mcp.tools.generated_ops import OPS
from clickup_mcp.tools.metadata import PAIRS

BY = {o["name"]: o for o in OPS}
DROPPED = [
    "username", "userName", "budget", "monthly_budget", "margin", "Revenue",
    "request_body", "requestBody",
    "connection_string", "connectionString", "secure_value", "secureValue", "webhook", "webhook_url", "partnerUrl",
    "api_key", "apiKey", "password", "email", "phone", "hourly_rate", "price", "custom_fields", "customFields",
    "link", "uri", "pin", "otp", "authorization", "certificate",
]
# Free-form text (comments, chat, doc pages, descriptions, logs) is not withheld: the tools that return it are
# restricted reads, which say so in their description and are hidden without the explicit-grant header.
FREE_TEXT = ['description', 'content', 'text_content', 'textContent', 'comment_text', 'commentText', 'notes', 'note', 'body', 'messageBody', 'bio', 'topic', 'command', 'commandLine', 'script', 'output', 'stdout', 'trace', 'log', 'logs', 'message', 'text', 'html', 'bodyHtml', 'markdown', 'comment', 'comments', 'commentHtml', 'plainText', 'messageText']
KEPT = ["id", "name", "status", "cost_centre", "costCentre", "exchange_rate", "currency", "tax_rate", "taxRates",
        "date_created", "descriptor", "pinned", "catalog", "scripture", "team_id", "limit", "next_cursor"]


@pytest.mark.parametrize("key", DROPPED)
def test_dropped_at_every_depth(key):
    data = {"id": 1, key: "x", "nested": {"k": [{"id": 2, key: "y"}]}}
    out = G.slim(data)
    assert key not in out and key not in out["nested"]["k"][0] and out["nested"]["k"][0]["id"] == 2


@pytest.mark.parametrize("key", FREE_TEXT)
def test_free_text_is_kept_nested(key):
    data = {"id": 1, key: "x", "nested": {"k": [{"id": 2, key: "y"}]}}
    out = G.slim(data)
    assert out == data


def test_restricted_reads_say_they_return_sensitive_content():
    app = FastMCP("t")
    G.register(app, lambda: None, check_grant=lambda n: True)
    tools = {t.name: t for t in asyncio.run(app.list_tools())}
    restricted = [o["name"] for o in OPS if o["cls"] == "restricted_read"]
    assert restricted
    for n in restricted:
        assert "sensitive" in tools[n].description.lower(), n


def test_secrets_come_back_only_from_the_secret_tools():
    from clickup_mcp.tools.generated_ops import SECRET_TOOLS
    assert len(SECRET_TOOLS) == 4
    data = {"id": 1, "webhooks": [{"id": "w", "secret": "s3cr3t", "token": "tok", "password": "pw"}]}
    for name in SECRET_TOOLS:
        o = BY[name]
        assert G._summary(o).startswith("Returns a password / secret in plain text")
        assert "s3cr3t" in S.shape(o, {}, data)
        long = "t" * 2000
        assert long in S.shape(o, {}, {"id": 1, "webhooks": [{"id": "w", "secret": long}]})
    for o in OPS:
        if o["name"] in SECRET_TOOLS:
            continue
        text = S.shape(o, {}, data) or G.render(data, frozenset(p["py"] for p in o["params"]))
        assert "s3cr3t" not in text and "tok" not in text and '"pw"' not in text, o["name"]


@pytest.mark.parametrize("key", KEPT)
def test_kept(key):
    assert G.slim({key: "v"}) == {key: "v"}


def test_name_value_pair_hidden():
    out = G.slim({"fields": [{"name": "Budget", "value": "9"}, {"name": "Region", "value": "EU"}]})
    assert out == {"fields": [{"name": "Budget"}, {"name": "Region", "value": "EU"}]}


def test_demoted_reads():
    for n in ("clickup_v3_get_chat_channels", "clickup_v3_get_chat_channel", "clickup_v3_search_docs_public",
              "clickup_v3_get_doc_public"):
        assert BY[n]["cls"] == "restricted_read"
    app = FastMCP("t")
    G.register(app, lambda: None, check_grant=lambda n: True)
    names = {t.name for t in asyncio.run(app.list_tools())}
    assert set(BY) <= names  # registered (still hidden without the header), not dropped


def test_metadata_fields_demoted_and_marked():
    assert not [p for p in PAIRS if p[1] == "field"]
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True)
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    assert not [n for n in tools if n.endswith("_fields") and n not in BY]  # no metadata tool; the generated ones are fine
    meta = [t for n, t in tools.items() if n.startswith(("clickup_count_", "clickup_list_")) and n != "clickup_list_members"
            and n not in ("clickup_list_spaces", "clickup_list_tasks_for_person", "clickup_list_rocks_for_org")]
    assert len(meta) == 11 + 5
    assert all("[not yet tested with a live account]" in t.description for t in meta)


def test_checklist_renames_not_registered():
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not {n for n in names if "rename" in n}


def test_old_tool_contract_matches_trunk():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    c = tools["clickup_get_task_comments"]
    assert set(c.inputSchema["properties"]) == {"task_id", "start_id"}
    s = tools["clickup_search_tasks"]
    assert "Returns { tasks: [...], truncated: bool }" in s.description
    for k in ("page_offset", "custom_items", "date_done_gt", "date_done_lt", "parent"):
        assert k not in s.inputSchema["properties"]
    for n in ("clickup_create_task", "clickup_create_folder", "clickup_create_list_in_folder", "clickup_attach_task_file",
              "clickup_create_task_comment", "clickup_create_comment_with_image", "clickup_update_list",
              "clickup_create_folderless_list", "clickup_move_task"):
        ann = tools[n].annotations
        assert ann is None or ann.readOnlyHint is None


def test_cut_by_chars_tells_how_to_continue():
    huge = {"items": [{"id": i, "v": "y" * 600} for i in range(49)]}
    assert G.render(huge).startswith('{"truncated": true')
    op = BY["clickup_get_task_templates"]
    out = json.loads(S.shape(op, {"page": 1}, huge))
    assert out["_how_to_continue"] and "skip rows" in out["_how_to_continue"] and "page=2" not in out["_how_to_continue"]
    long = {"items": [{"id": i} for i in range(80)]}
    assert "_how_to_continue" in json.loads(S.shape(op, {"page": 0}, long))
    assert S.shape(op, {}, {"a": 1}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["clickup_get_task_templates"])
async def test_negative_page_rejected(name):
    op = BY[name]
    assert json.loads(await S.guard(op, {"page": -1}, None))["error"]["code"] == "invalid_argument"
    assert await S.guard(op, {"page": 0}, None) is None


@pytest.mark.asyncio
async def test_empty_200_on_create_or_update_may_have_executed(monkeypatch):
    def handler(request):
        return httpx.Response(200 if request.method != "DELETE" else 204)

    real = httpx.AsyncClient

    class C(real):
        def __init__(self, *a, **k):
            k["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **k)

    monkeypatch.setattr("clickup_mcp.api_client.httpx.AsyncClient", C)
    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    monkeypatch.setattr("clickup_mcp.api_client._http_client", None)
    client = ClickUpClient("tok")
    for m in ("POST", "PUT", "PATCH"):
        with pytest.raises(ClickUpError) as e:
            await client.request(m, "/v2/task/1", json_body={"a": 1})
        env = json.loads(e.value.to_envelope())["error"]
        assert env["retryable"] is False and "may have been executed" in env["message"]
        assert "Could not confirm" not in env["message"]
    assert await client.request("DELETE", "/v2/task/1") is None


# ---- round 3 ----
NEW_DROPPED = ["key", "private_key", "privateKey", "signing_key", "signingKey", "apikey", "passcode", "passCode", "jwt",
               "cookie", "cookies", "headers", "BillRate", "billRate", "salary", "amount", "Amount", "billing",
               "billingAddress"]
NEW_KEPT = ["comment_count", "commentType", "message_id", "keyword", "monkey_id", "tally",
            "context", "status_keyed_id"]


@pytest.mark.parametrize("key", NEW_DROPPED)
def test_new_leaks_dropped_nested(key):
    out = G.slim({"id": 1, "x": [{key: "v", "keep": 1, "inner": {key: "v", "ok": 2}}]})
    assert out == {"id": 1, "x": [{"keep": 1, "inner": {"ok": 2}}]}


@pytest.mark.parametrize("key", NEW_KEPT)
def test_new_keep_list(key):
    assert G.slim({key: "v"}) == {key: "v"}


def test_new_pair_values_hidden():
    out = G.slim({"fields": [{"name": "Private Key", "value": "x"}, {"name": "Region", "value": "EU"}]})
    assert out == {"fields": [{"name": "Private Key"}, {"name": "Region", "value": "EU"}]}


def _mock(monkeypatch, handler):
    real = httpx.AsyncClient

    class C(real):
        def __init__(self, *a, **k):
            k["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **k)

    monkeypatch.setattr("clickup_mcp.api_client.httpx.AsyncClient", C)
    monkeypatch.setattr("clickup_mcp.api_client._write_client", None)
    monkeypatch.setattr("clickup_mcp.api_client._http_client", None)


async def _call(name, args, grant=None):
    from clickup_mcp.server import _gateway_token_var
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=grant)
    tok = _gateway_token_var.set("tok")
    try:
        res = await mcp.call_tool(name, args)
    finally:
        _gateway_token_var.reset(tok)
    content = res[0] if isinstance(res, tuple) else res
    return content[0].text


OLD_WRITES = [
    ("clickup_create_task", {"list_id": "1", "name": "n"}),
    ("clickup_update_task", {"task_id": "1", "name": "n"}),
    ("clickup_move_task", {"task_id": "1", "list_id": "2"}),
    ("clickup_create_task_comment", {"task_id": "1", "comment_text": "c"}),
    ("clickup_create_folder", {"space_id": "1", "name": "n"}),
    ("clickup_update_folder", {"folder_id": "1", "name": "n"}),
    ("clickup_create_list_in_folder", {"folder_id": "1", "name": "n"}),
    ("clickup_create_folderless_list", {"space_id": "1", "name": "n"}),
    ("clickup_update_list", {"list_id": "1", "name": "n"}),
    ("clickup_attach_task_file", {"task_id": "1", "file_content_base64": "YQ==", "filename": "a.txt"}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,args", OLD_WRITES)
async def test_old_writes_empty_200_is_outcome_unknown(monkeypatch, name, args):
    _mock(monkeypatch, lambda r: httpx.Response(200))
    out = await _call(name, args)
    assert out != "null"
    err = json.loads(out)["error"]
    assert err["code"] == "outcome_unknown" and err["retryable"] is False and "may have been executed" in err["message"]


@pytest.mark.asyncio
async def test_old_delete_204_still_succeeds(monkeypatch):
    _mock(monkeypatch, lambda r: httpx.Response(204))
    out = json.loads(await _call("clickup_delete_folder", {"folder_id": "1", "confirm": True}))
    assert out == {"deleted": True, "folder_id": "1"}


@pytest.mark.asyncio
async def test_old_delete_empty_200_is_outcome_unknown(monkeypatch):
    _mock(monkeypatch, lambda r: httpx.Response(200))
    for name, args in (("clickup_delete_folder", {"folder_id": "1", "confirm": True}),
                       ("clickup_delete_task", {"task_id": "1", "confirm": True})):
        err = json.loads(await _call(name, args))["error"]
        assert err["code"] == "outcome_unknown" and err["retryable"] is False
        assert "may have been executed" in err["message"] and "check" in err["message"].lower()


@pytest.mark.asyncio
async def test_generated_delete_empty_200_is_unknown(monkeypatch):
    _mock(monkeypatch, lambda r: httpx.Response(200))
    err = json.loads(await _call("clickup_delete_task_link", {"task_id": "1", "links_to": "2"}, grant=lambda n: True))["error"]
    assert err["code"] == "outcome_unknown" and err["retryable"] is False


@pytest.mark.asyncio
async def test_generated_delete_204_is_success(monkeypatch):
    _mock(monkeypatch, lambda r: httpx.Response(204))
    out = json.loads(await _call("clickup_delete_task_link", {"task_id": "1", "links_to": "2"}, grant=lambda n: True))
    assert "error" not in out


def test_people_field_value_tools_not_registered():
    mcp = create_mcp_server(Settings(mcp_transport="http"), check_grant=lambda n: True)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not names & {"clickup_v3_public_list_people_field_values", "clickup_v3_public_search_people_field_values"}


@pytest.mark.asyncio
async def test_comment_with_image_empty_upload_says_may_have_uploaded(monkeypatch):
    _mock(monkeypatch, lambda r: httpx.Response(200))
    out = json.loads(await _call("clickup_create_comment_with_image",
                                 {"task_id": "1", "file_content_base64": "YQ==", "filename": "a.png"}))
    assert "may have been uploaded" in out["error"]["message"] and out["error"]["retryable"] is False
    assert out["error"]["message"].count("no clear answer") == 1


@pytest.mark.asyncio
async def test_comment_with_image_empty_comment_keeps_ids(monkeypatch):
    def h(r):
        if r.url.path.endswith("/attachment"):
            return httpx.Response(200, json={"id": "att1", "url": "https://x/y.png"})
        return httpx.Response(200)

    _mock(monkeypatch, h)
    out = json.loads(await _call("clickup_create_comment_with_image",
                                 {"task_id": "1", "file_content_base64": "YQ==", "filename": "a.png"}))
    assert out["error"]["attachment_id"] == "att1" and "may or may not" in out["error"]["message"]


@pytest.mark.asyncio
async def test_default_limit_sent_upstream(monkeypatch):
    seen = {}

    def h(r):
        seen["q"] = dict(r.url.params)
        return httpx.Response(200, json={"data": [{"id": i} for i in range(5)]})

    _mock(monkeypatch, h)
    name = "clickup_v3_get_task_tags_public"
    args = {"workspace_id": "1", "task_id": "t"}
    await _call(name, args, grant=lambda n: True)
    assert seen["q"]["limit"] == "50"
    await _call(name, {**args, "limit": 7}, grant=lambda n: True)
    assert seen["q"]["limit"] == "7"


def test_cursor_hint_and_char_cut_hint():
    op = BY["clickup_v3_get_task_tags_public"]
    long = {"items": [{"id": i} for i in range(80)]}
    assert "cursor" in json.loads(S.shape(op, {}, long))["_how_to_continue"]
    huge = {"items": [{"id": i, "v": "y" * 600} for i in range(49)]}
    assert "smaller limit" in json.loads(S.shape(op, {}, huge))["_how_to_continue"]


def test_metadata_tools_not_registered_without_grant():
    mcp = create_mcp_server(Settings(mcp_transport="http"))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not {n for n in names if n.startswith(("clickup_count_", "clickup_list_view", "clickup_list_team_view",
                                                    "clickup_list_space_tag"))}
    assert "clickup_list_team_views" not in names and "clickup_get_task" in names
    from mcp.server.fastmcp.exceptions import ToolError
    with pytest.raises(ToolError, match="Unknown tool"):
        asyncio.run(_call("clickup_count_list_comments", {"id": "1"}))

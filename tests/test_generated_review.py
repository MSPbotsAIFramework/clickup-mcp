"""Review of the generated reads (what is registered, what is withheld, paging) and the write-once contract of the
old write tools. Transport is mocked; no network, no credentials."""
import base64
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from clickup_mcp.__main__ import _build_http_app
from clickup_mcp.api_client import ClickUpClient, ClickUpError
from clickup_mcp.config import Settings
from clickup_mcp.server import create_mcp_server
from clickup_mcp.tools import explicit, generated as G, generated_ops as OPSMOD, generated_shape
from clickup_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
SETTINGS = Settings(mcp_transport="http")
READS = [o for o in OPS if o["cls"] == "read"]


@pytest.fixture(autouse=True)
def _token():
    from clickup_mcp import server as srv
    t = srv._gateway_token_var.set("pk_test")
    yield
    srv._gateway_token_var.reset(t)


def _server(grant=True):
    return create_mcp_server(SETTINGS, check_grant=(lambda n: grant))


@pytest.fixture
def upstream(monkeypatch):
    """Fake ClickUp: `plan` is a list of httpx.Response/Exception handed out in order; `seen` records every request."""
    seen, plan = [], []

    async def send(client, request, **kw):
        await request.aread()
        seen.append(request)
        item = plan.pop(0) if plan else httpx.Response(200, json={"ok": True})
        if isinstance(item, Exception):
            raise item
        return httpx.Response(item.status_code, content=item.content, headers=item.headers, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    async def nosleep(_):
        return None

    monkeypatch.setattr("asyncio.sleep", nosleep)
    return type("U", (), {"seen": seen, "plan": plan})


@pytest.fixture
def rpc(upstream):
    app = _build_http_app(create_mcp_server(SETTINGS, check_grant=explicit.opened), SETTINGS)
    with TestClient(app) as client:
        def call(method, params=None, headers=None):
            r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                            headers={"Accept": "application/json, text/event-stream", "X-Clickup-Token": "pk_test", **(headers or {})})
            assert r.status_code == 200, r.text
            return r.json()["result"]
        call.upstream = upstream
        yield call


# ---- what is registered -------------------------------------------------------------------------------------

def test_free_text_custom_field_and_personal_reads_are_not_plain_reads():
    held = {
        "clickup_get_accessible_custom_fields", "clickup_get_team_available_fields", "clickup_gettimeentrieswithinadaterange",
        "clickup_v3_get_chat_messages", "clickup_v3_get_page_public", "clickup_v3_list_skills", "clickup_v3_get_oidc_userinfo",
        "clickup_v3_get_ai_credit_usage_public", "clickup_get_webhooks",
    }
    by = {o["name"]: o for o in OPS}
    assert all(by[n]["cls"] == "restricted_read" for n in held)
    assert not held & {o["name"] for o in READS}


def test_all_four_classes_are_registered_and_marked(rpc):
    listed = {t["name"]: t for t in rpc("tools/list", headers=OPEN)["tools"]}
    generated = {o["name"] for o in OPS}
    assert set(listed) & generated == generated
    assert len(OPS) == 207
    counts = {c: sum(o["cls"] == c for o in OPS) for c in ("read", "restricted_read", "write", "high_risk")}
    assert counts == {"read": 44, "restricted_read": 45, "write": 71, "high_risk": 47}
    assert all(listed[n]["_meta"]["requiresExplicitGrant"] is True for n in generated)
    plain = {t["name"] for t in rpc("tools/list")["tools"]}
    assert not plain & generated  # hidden without the header


def test_the_header_lists_new_tools_and_marks_every_one_off_by_default(rpc):
    plain = {t["name"] for t in rpc("tools/list")["tools"]}
    opened = {t["name"]: t for t in rpc("tools/list", headers=OPEN)["tools"]}
    for o in READS:
        assert o["name"] not in plain
        assert opened[o["name"]]["_meta"]["requiresExplicitGrant"] is True
        assert opened[o["name"]]["annotations"]["readOnlyHint"] is True
        assert "[not yet tested with a live account]" in opened[o["name"]]["description"]


def test_without_the_header_a_new_tool_looks_like_a_tool_that_does_not_exist(rpc):
    name = next(o["name"] for o in READS if not o["params"])
    ghost = rpc("tools/call", {"name": "clickup_no_such_tool_x", "arguments": {}})
    real = rpc("tools/call", {"name": name, "arguments": {}})
    assert real["isError"] and ghost["isError"]
    assert real["content"][0]["text"].replace(name, "X") == ghost["content"][0]["text"].replace("clickup_no_such_tool_x", "X")
    assert not rpc.upstream.seen
    for v in ("0", "true", ""):  # only the exact value 1 opens
        assert rpc("tools/call", {"name": name, "arguments": {}}, {explicit.HEADER: v})["isError"]
    assert not rpc.upstream.seen


def test_no_back_door_tool_runs_a_generated_operation_by_name(rpc):
    tools = {t["name"] for t in rpc("tools/list", headers=OPEN)["tools"]}
    assert not {n for n in tools if "execute" in n or "invoke" in n or "run_op" in n}
    # every generated operation is its own tool: the schema of one tool never takes an operation name or id to run
    for t in rpc("tools/list", headers=OPEN)["tools"]:
        if t["name"] in {o["name"] for o in OPS}:
            assert not {"operation", "operation_id", "op", "tool_name"} & set(t["inputSchema"].get("properties", {}))


def test_sdk_runtime_is_not_wired_into_the_default_server():
    mcp = create_mcp_server(SETTINGS, check_grant=explicit.opened)
    assert not any(t.name in OPSMOD.TOOLS for t in mcp._tool_manager.list_tools()) if hasattr(OPSMOD, "TOOLS") else True


def test_the_full_headed_list_is_far_below_1mb(rpc):
    body = json.dumps(rpc("tools/list", headers=OPEN))
    assert len(body.encode()) < 1_000_000


def test_no_registered_read_offers_a_parameter_that_selects_by_a_withheld_value():
    bad = ("custom_field", "email", "phone", "token", "secret", "password", "cost", "rate", "price", "include_applied")
    for o in READS:
        for p in o["params"]:
            assert not any(b in p["py"].lower() for b in bad), (o["name"], p["py"])


# ---- withheld fields ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["email", "Email", "emailAddress", "phone", "mobile_number", "api_token", "client_secret",
                                  "password", "custom_fields", "customFields", "url", "invite_url", "profilePicture",
                                  "thumbnail_small", "permalink", "cost", "unit_price", "hourly_rate", "avatar"])
def test_a_withheld_key_is_dropped_at_any_depth(key):
    out = G.slim({"id": 1, "a": [{"b": {key: "x", "keep": 1}}]})
    assert out == {"id": 1, "a": [{"b": {"keep": 1}}]}


@pytest.mark.parametrize("key", ["id", "name", "status", "date_created", "assignees", "member", "role", "type",
                                  "generated", "during", "operating_hours"])
def test_ordinary_keys_stay(key):
    assert G.slim({key: "x"}) == {key: "x"}


def test_a_name_value_pair_for_a_withheld_field_loses_its_value():
    out = G.slim({"fields": [{"name": "Hourly Rate", "value": 99}, {"name": "Region", "value": "EU"}]})
    assert out == {"fields": [{"name": "Hourly Rate"}, {"name": "Region", "value": "EU"}]}


@pytest.mark.asyncio
async def test_a_member_list_never_returns_contact_details(upstream):
    upstream.plan.append(httpx.Response(200, json={"members": [{"id": 1, "username": "Ann", "email": "a@x.io", "phone": "1",
                                                                "profilePicture": "https://s/x?sig=1", "custom_fields": [{"v": 1}]}]}))
    app = _server()
    res = await app.call_tool("clickup_get_list_members", {"list_id": 5})
    text = res[0][0].text
    assert json.loads(text) == {"members": [{"id": 1}]}


# ---- paging ---------------------------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_page_larger_than_what_is_returned_is_refused_before_any_call(upstream):
    app = _server()
    for limit in (51, 0, -1):
        res = await app.call_tool("clickup_v3_get_chat_channel_members", {"workspace_id": 1, "channel_id": "c", "limit": limit})
        assert json.loads(res[0][0].text)["error"]["code"] == "invalid_argument"
    assert not upstream.seen
    res = await app.call_tool("clickup_v3_get_chat_channel_members", {"workspace_id": 1, "channel_id": "c", "limit": 50})
    assert len(upstream.seen) == 1 and upstream.seen[0].url.params["limit"] == "50"


@pytest.mark.asyncio
async def test_a_cut_answer_says_how_to_get_the_next_page(upstream):
    upstream.plan.append(httpx.Response(200, json={"data": [{"id": i} for i in range(80)], "next_cursor": "abc"}))
    res = await _server().call_tool("clickup_v3_get_chat_channel_members", {"workspace_id": 1, "channel_id": "c"})
    out = json.loads(res[0][0].text)
    assert out["next_cursor"] == "abc"
    assert "cursor" in out["_how_to_continue"] and "limit<=50" in out["_how_to_continue"]


@pytest.mark.asyncio
async def test_an_uncut_answer_is_unchanged(upstream):
    upstream.plan.append(httpx.Response(200, json={"data": [{"id": 1}]}))
    res = await _server().call_tool("clickup_v3_get_chat_channel_members", {"workspace_id": 1, "channel_id": "c"})
    assert json.loads(res[0][0].text) == {"data": [{"id": 1}]}


def test_shape_note_for_page_numbers_and_unpaged_endpoints():
    big = {"templates": [{"id": i} for i in range(80)]}
    paged = next(o for o in OPS if o["name"] == "clickup_get_task_templates")
    assert "skip rows" in json.loads(generated_shape.shape(paged, {"page": 2}, big))["_how_to_continue"]
    unpaged = next(o for o in OPS if o["name"] == "clickup_get_team_available_fields")
    assert "no paging" in json.loads(generated_shape.shape(unpaged, {}, big))["_how_to_continue"]


# ---- old write tools: sent once, no redirect, honest errors -----------------------------------------------

def _env(res):
    return json.loads(res[0][0].text)["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_a_write_hit_by_a_server_error_is_sent_once_and_says_it_may_have_run(upstream, status):
    upstream.plan.append(httpx.Response(status, json={"err": "down"}))
    err = _env(await _server().call_tool("clickup_create_folder", {"space_id": "1", "name": "n"}))
    assert len(upstream.seen) == 1
    assert "may have been executed" in err["message"] and "Check" in err["message"]
    assert err["retryable"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectError("c"), httpx.RemoteProtocolError("p")])
async def test_a_write_that_times_out_or_drops_is_sent_once_and_is_unknown(upstream, exc):
    upstream.plan.append(exc)
    err = _env(await _server().call_tool("clickup_create_folder", {"space_id": "1", "name": "n"}))
    assert len(upstream.seen) == 1
    assert "may have been executed" in err["message"] and err["retryable"] is False


@pytest.mark.asyncio
async def test_a_write_rate_limited_is_not_executed_and_may_be_sent_again_later(upstream):
    upstream.plan.append(httpx.Response(429, json={"err": "slow", "ECODE": "APP_002"}, headers={"Retry-After": "1"}))
    err = _env(await _server().call_tool("clickup_create_folder", {"space_id": "1", "name": "n"}))
    assert len(upstream.seen) == 1
    assert err["code"] == "rate_limited" and err["retryable"] is True
    assert "Not executed" in err["message"] and "retry" in err["message"].lower()


@pytest.mark.asyncio
async def test_a_write_refused_with_4xx_shows_the_vendor_reason(upstream):
    upstream.plan.append(httpx.Response(400, json={"err": "Name already taken", "ECODE": "X"}))
    err = _env(await _server().call_tool("clickup_create_folder", {"space_id": "1", "name": "n"}))
    assert err["message"] == "Name already taken" and err["retryable"] is False and err["code"] == "invalid_argument"
    assert len(upstream.seen) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_a_write_never_follows_a_redirect(upstream, status):
    upstream.plan.append(httpx.Response(status, headers={"Location": "https://elsewhere.example/x"}))
    err = _env(await _server().call_tool("clickup_create_folder", {"space_id": "1", "name": "n"}))
    assert len(upstream.seen) == 1 and "elsewhere" not in upstream.seen[0].url.host
    assert "may have been executed" in err["message"]


@pytest.mark.asyncio
async def test_a_delete_and_an_update_are_sent_once_too(upstream):
    for _ in range(2):
        upstream.plan.append(httpx.Response(503, text="x"))
    app = _server()
    await app.call_tool("clickup_delete_folder", {"folder_id": "1", "confirm": True})
    await app.call_tool("clickup_update_folder", {"folder_id": "1", "name": "n"})
    assert [r.method for r in upstream.seen] == ["DELETE", "PUT"]


@pytest.mark.asyncio
async def test_a_failing_read_is_still_retried_and_keeps_its_wording(upstream):
    upstream.plan += [httpx.Response(503, text="x"), httpx.Response(200, json={"teams": []})]
    await _server().call_tool("clickup_get_workspaces", {})
    assert len(upstream.seen) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status,retry", [(503, False), (429, True), (500, False)])
async def test_an_upload_is_sent_once(upstream, status, retry):
    upstream.plan.append(httpx.Response(status, json={"err": "x"}))
    data = base64.b64encode(b"hello").decode()
    err = _env(await _server().call_tool("clickup_attach_task_file", {"task_id": "t1", "file_content_base64": data, "filename": "a.txt"}))
    assert len(upstream.seen) == 1 and err["retryable"] is retry


@pytest.mark.asyncio
async def test_an_upload_does_not_follow_a_redirect(upstream):
    upstream.plan.append(httpx.Response(302, headers={"Location": "https://elsewhere.example/up"}))
    data = base64.b64encode(b"hello").decode()
    err = _env(await _server().call_tool("clickup_attach_task_file", {"task_id": "t1", "file_content_base64": data, "filename": "a.txt"}))
    assert len(upstream.seen) == 1 and "may have been executed" in err["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("second,expect_unknown", [(httpx.Response(503, text="x"), True), (httpx.Response(429, json={"err": "s"}), False),
                                                   (httpx.Response(400, json={"err": "bad text"}), False), (httpx.ReadTimeout("t"), True)])
async def test_comment_with_image_names_the_uploaded_file_when_the_comment_fails(upstream, second, expect_unknown):
    upstream.plan += [httpx.Response(200, json={"id": "att9", "url": "https://files.example/a.png"}), second]
    data = base64.b64encode(b"img").decode()
    err = _env(await _server().call_tool("clickup_create_comment_with_image", {"task_id": "t1", "file_content_base64": data, "filename": "a.png"}))
    assert len(upstream.seen) == 2  # one upload, one comment, nothing repeated
    assert "att9" in err["message"] and err["attachment_id"] == "att9" and "already uploaded" in err["message"]
    assert "Do not upload it again" in err["message"]
    assert err["retryable"] is False
    assert ("may or may not have been posted" in err["message"]) is expect_unknown


def test_error_classes_for_writes_and_reads():
    assert ClickUpError(429, "x", write=True).retryable and not ClickUpError(500, "x", write=True).retryable
    assert ClickUpError(500, "x").retryable and ClickUpError(0, "x").retryable
    assert ClickUpError(404, "gone", write=True).message == "gone"
    assert json.loads(ClickUpError(500, "x", write=True).to_envelope())["error"]["code"] == "outcome_unknown"
    assert json.loads(ClickUpError(404, "x").to_envelope())["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_client_request_accepts_what_the_generated_tools_pass(upstream):
    c = ClickUpClient("tok")
    assert await c.request("GET", "/v2/user", params=None, headers={"X-A": "1"}, scopes=["s"], side_effect=True) == {"ok": True}
    assert upstream.seen[0].headers["x-a"] == "1" and upstream.seen[0].headers["authorization"] == "tok"

"""Opt-in SDK tools. Transport and grants never come from tool arguments."""

import json
import re
import httpx
from pydantic import StrictBool
from jsonschema import Draft202012Validator, FormatChecker
from mcp.types import ToolAnnotations
from .generated_ops import BASE, PREFIX, TOOLS


def error(code):
    return json.dumps({"error": {"code": code, "retryable": False}})


def project(row):
    if not isinstance(row, dict):
        return {}
    out = {}
    for k in (
        "id",
        "gid",
        "name",
        "title",
        "completed",
        "archived",
        "created_at",
        "modified_at",
        "due_on",
        "resource_type",
        "type",
    ):
        x = row.get(k)
        if (
            type(x) is bool
            or (type(x) is int and abs(x) < 2**53)
            or (
                type(x) is str
                and 0 < len(x) <= 160
                and not re.search(r"https?://|[<>@]|[\x00-\x1f]", x, re.I)
            )
        ):
            out[k] = x
    return out


def summarize(payload):
    if isinstance(payload, dict):
        for k in (
            "data",
            "items",
            "tasks",
            "lists",
            "tags",
            "folders",
            "boards",
            "spaces",
            "teams",
            "comments",
            "checklists",
        ):
            if k in payload and isinstance(payload[k], (list, dict)):
                payload = payload[k]
                break
    if isinstance(payload, list):
        return {
            "items": [project(x) for x in payload[:20]],
            "returned_count": len(payload),
            "truncated": len(payload) > 20,
        }
    return {"item": project(payload)}


def register(mcp, client_factory, consume=None):
    """consume(client,name,method,path,canonical_args) atomically checks tenant, object and exact one-use grant."""

    def attach(name, t):
        meta = t["_meta"]
        method = meta["method"]
        read = method == "GET"
        validator = Draft202012Validator(
            t["inputSchema"], format_checker=FormatChecker()
        )

        async def operation(
            path: dict | None = None,
            query: dict | None = None,
            body: dict | None = None,
            confirm: StrictBool | None = None,
        ) -> str:
            if consume is None:
                return error("permission_denied")
            args = {
                k: v
                for k, v in dict(
                    path=path, query=query, body=body, confirm=confirm
                ).items()
                if v is not None
            }
            try:
                wire = json.dumps(
                    args, sort_keys=True, allow_nan=False, separators=(",", ":")
                )
                if (
                    len(wire) > 24000
                    or not validator.is_valid(args)
                    or (not read and confirm is not True)
                ):
                    return error("invalid_argument")
                route = meta["path"]
                for key, value in (path or {}).items():
                    if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", str(value)):
                        return error("invalid_argument")
                    route = route.replace("{" + key + "}", str(value))
                if (
                    not route.startswith(PREFIX + "/")
                    or not re.fullmatch("/[a-zA-Z0-9._/-]+", route)
                    or set(route.split("/")[1:]) & {"", ".", ".."}
                ):
                    return error("invalid_argument")
                client = client_factory()
                if (
                    client is None
                    or client._base_url != BASE
                    or consume(client, name, method, route, wire) is not True
                ):
                    return error("permission_denied")
                headers = (
                    client._headers() if callable(client._headers) else client._headers
                )
                auth = headers["Authorization"]
                if not auth:
                    return error("not_configured")
            except Exception:
                return error("permission_denied")
            try:
                async with httpx.AsyncClient(
                    follow_redirects=False, trust_env=False, timeout=15
                ) as http:
                    res = await http.request(
                        method,
                        BASE + route[len(PREFIX) :],
                        headers={"Authorization": auth, "Accept": "application/json"},
                        params=query,
                        json=body,
                    )
                if not res.is_success:
                    return error(
                        "upstream_error"
                        if read or res.status_code < 500
                        else "outcome_unknown"
                    )
                out = {"status": res.status_code}
                if read:
                    out.update(summarize(res.json()))
                return json.dumps(out, ensure_ascii=False)
            except Exception:
                return error("upstream_error" if read else "outcome_unknown")

        mcp.tool(
            name=name,
            description=t["description"],
            annotations=ToolAnnotations(
                readOnlyHint=read, destructiveHint=not read, idempotentHint=read
            ),
            meta=meta,
        )(operation)
        registered = mcp._tool_manager.get_tool(name)
        model = registered.fn_metadata.arg_model
        model.model_config["extra"] = "forbid"
        model.model_rebuild(force=True)
        registered.parameters = t["inputSchema"]

    for name, t in TOOLS.items():
        if mcp._tool_manager.get_tool(name):
            raise RuntimeError("tool name collision")
        attach(name, t)

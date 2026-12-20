"""Read field, view and tag labels without custom values or view settings."""

import re
from mcp.types import ToolAnnotations
from .._json import dump_json_capped, error_envelope
from ..api_client import ClickUpError
from ._common import NO_TOKEN

PAIRS = [
    (scope, resource)
    for scope in ("team", "space", "folder", "list")
    for resource in ("field", "view")
] + [("space", "tag")]


def register(mcp, client_factory, *, check_grant=None):
    def add(scope, resource):
        name = f"clickup_list_{scope}_{resource}s"

        @mcp.tool(
            name=name,
            description=f"List {scope} {resource} labels by decimal {scope} ID. Excludes values and settings.",
            annotations=ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, idempotentHint=True
            ),
            meta={
                "category": "metadata",
                "tags": ["clickup", scope, resource],
                "requiresExplicitGrant": True,
            },
        )
        async def lookup(id: str) -> str:
            if check_grant is None or check_grant(name) is not True:
                return error_envelope("unauthorized", "Explicit grant required", False)
            if not re.fullmatch(r"[1-9][0-9]{0,19}", id):
                return error_envelope("invalid_argument", f"Invalid {scope} ID", False)
            client = client_factory()
            if client is None:
                return NO_TOKEN
            try:
                body = await client.get(f"/{scope}/{id}/{resource}")
            except ClickUpError as exc:
                return ClickUpError(exc.status_code, "Metadata lookup failed").to_envelope()
            key = resource + "s"
            rows = body.get(key) if isinstance(body, dict) else None
            if not isinstance(rows, list) or not all(
                isinstance(r, dict) and isinstance(r.get("name"), str) for r in rows
            ):
                return error_envelope("upstream_error", "Unexpected metadata", False)
            fields = ("name",) if resource == "tag" else ("id", "name", "type")
            return dump_json_capped(
                {key: [{k: r[k] for k in fields if isinstance(r.get(k), str)} for r in rows]}
            )

    for scope, resource in PAIRS:
        add(scope, resource)

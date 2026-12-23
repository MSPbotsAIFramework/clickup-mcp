"""Read field, view and tag labels without custom values or view settings."""

import re
from typing import Annotated
from pydantic import Field
from mcp.types import ToolAnnotations
from .._json import dump_json_capped, error_envelope
from ..api_client import ClickUpError
from ._common import NO_TOKEN
from . import explicit

# Field lists return custom-field names, so they are restricted reads and not registered here.
PAIRS = [(scope, "view") for scope in ("team", "space", "folder", "list")] + [("space", "tag")]
UNTESTED_NOTE = "\n\n[not yet tested with a live account]"


def register(mcp, client_factory, *, check_grant=None):
    if check_grant is None:
        return  # shipped switched off: without the grant gate none of these is registered

    def add(scope, resource):
        name = f"clickup_list_{scope}_{resource}s"

        @mcp.tool(
            name=name,
            description=f"List {scope} {resource} labels by decimal {scope} ID. Excludes values and settings.{UNTESTED_NOTE}",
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

    for item in COUNTS:
        _register_count(mcp, client_factory, check_grant, *item)

    if check_grant is not None:  # shipped switched off: listed and run only for requests that ask for them (explicit.py)
        explicit.install(
            mcp,
            [f"clickup_list_{scope}_{resource}s" for scope, resource in PAIRS]
            + [f"clickup_count_{item[0]}" for item in COUNTS],
        )


# Counts cover the returned page only. Never return comments, users or task contents.
COUNTS = (
    ("view_comments", "view", "comment", "comments", "GetChatViewComments"),
    ("list_comments", "list", "comment", "comments", "GetListComments"),
    ("comment_replies", "comment", "reply", "comments", "GetThreadedComments"),
    ("task_members", "task", "member", "members", "GetTaskMembers"),
    ("list_members", "list", "member", "members", "GetListMembers"),
    ("team_goals", "team", "goal", "goals", "GetGoals"),
    ("team_task_templates", "team", "taskTemplate", "templates", "GetTaskTemplates"),
    ("team_list_templates", "team", "list_template", "templates", "GetListTemplates"),
    ("team_folder_templates", "team", "folder_template", "templates", "GetFolderTemplates"),
    ("team_custom_items", "team", "custom_item", "custom_items", "GetCustomItems"),
    ("view_tasks", "view", "task", "tasks", "GetViewTasks"),
)


def _register_count(mcp, client_factory, check_grant, suffix, scope, resource, key, operation):
    name = f"clickup_count_{suffix}"
    paged = operation in {"GetTaskTemplates", "GetViewTasks"}
    pattern = (
        r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}" if scope in {"task", "view"} else r"[1-9][0-9]{0,19}"
    )

    async def lookup(id: str, page: int = 0) -> str:
        if check_grant is None or check_grant(name) is not True:
            return error_envelope("unauthorized", "Explicit grant required", False)
        if not re.fullmatch(pattern, id):
            return error_envelope("invalid_argument", f"Invalid {scope} ID", False)
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            body = await client.get(
                f"/{scope}/{id}/{resource}", params={"page": page} if paged else None
            )
        except ClickUpError as exc:
            return ClickUpError(exc.status_code, "Page lookup failed").to_envelope()
        rows = body.get(key) if isinstance(body, dict) else None
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            return error_envelope("upstream_error", "Unexpected page", False)
        return dump_json_capped({"page_count": len(rows), **({"page": page} if paged else {})})

    async def selected_page(
        id: str, page: Annotated[int, Field(strict=True, ge=0, le=2147483647)] = 0
    ) -> str:
        return await lookup(id, page)

    async def default_page(id: str) -> str:
        return await lookup(id)

    mcp.tool(
        name=name,
        description=f"Count {suffix.replace('_', ' ')} by {scope} ID on the {'specified zero-based' if paged else 'default'} page only. Not a total.{UNTESTED_NOTE}",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True),
        meta={
            "requiresExplicitGrant": True,
            "category": "metadata",
            "tags": ["clickup", scope, resource],
            "operationId": operation,
        },
    )(selected_page if paged else default_page)

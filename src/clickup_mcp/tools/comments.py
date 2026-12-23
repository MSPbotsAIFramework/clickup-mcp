import re
from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from .._json import dump_json_capped, error_envelope
from ..api_client import ClickUpClient, ClickUpError
from ._common import NO_TOKEN
from ._teams import resolve_team_scope


def register(mcp: FastMCP, client_factory: Callable[[], ClickUpClient | None]) -> None:
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def clickup_get_task_comments(
        task_id: Annotated[str, Field(description="The task ID.")],
        start_id: Annotated[
            str | None,
            Field(
                description="An earlier comment's id; paginates further back in history from there."
            ),
        ] = None,
        start: Annotated[
            Annotated[int, Field(strict=True, ge=1, le=9007199254740991)] | None,
            Field(description="Unix milliseconds of the last comment. Pair with start_id."),
        ] = None,
        custom_task_ids: Annotated[
            StrictBool | None, Field(description="Use a custom task ID and an explicit team_id.")
        ] = None,
        team_id: Annotated[str | None, Field(pattern=r"^[1-9][0-9]{0,19}$")] = None,
        summary_only: Annotated[
            StrictBool | None,
            Field(description="Return comment metadata and pagination without text or identities."),
        ] = None,
    ) -> str:
        """Get comments for a ClickUp task, newest first.

        Set summary_only for dates, resolution and reply counts. Continue
        with next.start and next.start_id together. Providing start or
        custom_task_ids selects this same metadata view.
        """
        summary = bool(summary_only or custom_task_ids or team_id is not None or start is not None)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", task_id):
            return error_envelope("invalid_argument", "Invalid task ID", False)
        if bool(custom_task_ids) != (team_id is not None):
            return error_envelope(
                "invalid_argument", "Use custom_task_ids=true and team_id together", False
            )
        if summary and (
            (start is None) != (start_id is None)
            or (start_id is not None and not re.fullmatch("[0-9]{1,32}", start_id))
            or (start is not None and not 0 < start <= 9007199254740991)
        ):
            return error_envelope("invalid_argument", "Use start and start_id together", False)
        client = client_factory()
        if client is None:
            return NO_TOKEN
        params = {}
        if start_id is not None:
            params["start_id"] = start_id
        if start is not None:
            params["start"] = start
        if custom_task_ids:
            scope = await resolve_team_scope(client, team_id)
            if scope.error or scope.corrected_from or scope.team_ids != [team_id]:
                return error_envelope("unauthorized", "Workspace unavailable", False)
            params.update(custom_task_ids=True, team_id=team_id)
        try:
            result = await client.get(f"/task/{task_id}/comment", params or None)
            if not summary:
                return dump_json_capped(result)
            rows = result.get("comments") if isinstance(result, dict) else None
            if not isinstance(rows, list):
                raise ValueError
            projected = []
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError
                identifier = row.get("id")
                date = row.get("date")
                if (
                    not isinstance(identifier, str)
                    or not re.fullmatch("[0-9]{1,32}", identifier)
                    or not isinstance(date, str)
                    or not re.fullmatch("[0-9]{1,16}", date)
                    or not 0 < int(date) <= 9007199254740991
                ):
                    raise ValueError
                item = {"id": identifier, "date": date}
                if type(row.get("resolved")) is bool:
                    item["resolved"] = row["resolved"]
                count = row.get("reply_count")
                if type(count) in (str, int) and re.fullmatch("[0-9]{1,10}", str(count)):
                    item["reply_count"] = int(count)
                projected.append(item)
            page = {"comments": projected}
            if projected:
                last = projected[-1]
                if last["id"] == start_id:
                    raise ValueError
                if len(projected) >= 25:
                    page["next"] = {"start": int(last["date"]), "start_id": last["id"]}
            return dump_json_capped(page)
        except ClickUpError as exc:
            return ClickUpError(exc.status_code, "Comment lookup failed").to_envelope()
        except ValueError:
            return error_envelope("upstream_error", "Invalid or repeated comment page", False)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False))
    async def clickup_create_task_comment(
        task_id: Annotated[str, Field(description="The task ID to comment on.")],
        comment_text: Annotated[str, Field(description="The comment text (markdown supported).")],
        notify_all: Annotated[
            bool, Field(description="Notify all task assignees of the new comment (default: no notification).")
        ] = False,
        assignee: Annotated[
            int | None, Field(description="User ID to assign the task to when posting this comment.")
        ] = None,
    ) -> str:
        """Post a new comment on a ClickUp task. Creates only — cannot edit
        or delete an existing comment; say so rather than posting a new
        one as a workaround for an edit/delete request.

        Returns the created comment object (id, comment, comment_text,
        date, user). notify_all defaults to False; `assignee` also
        assigns the task as part of this same call.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        body: dict = {
            "comment_text": comment_text,
            "notify_all": notify_all,
        }
        if assignee is not None:
            body["assignee"] = assignee
        try:
            result = await client.post(f"/task/{task_id}/comment", body)
            return dump_json_capped(result)
        except ClickUpError as e:
            return e.to_envelope()

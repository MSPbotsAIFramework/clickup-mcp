from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .._json import dump_json_capped, error_envelope
from ..api_client import ClickUpClient, ClickUpError
from ._common import NO_TOKEN
from ._teams import ambiguous_write_envelope, annotate, resolve_team_scope


def register(mcp: FastMCP, client_factory: Callable[[], ClickUpClient | None]) -> None:
    @mcp.tool()
    async def clickup_attach_task_file(
        task_id: Annotated[
            str, Field(description="The task ID, or the custom ID when custom_task_ids is True.")
        ],
        file_content_base64: Annotated[
            str, Field(description="Required. The file's raw bytes, base64-encoded.")
        ],
        filename: Annotated[
            str,
            Field(description='Required. The file name to send with the upload (e.g. "screenshot.png").'),
        ],
        custom_task_ids: Annotated[
            bool,
            Field(description='Set True to look up the task by its custom ID (e.g. "ABC-123").'),
        ] = False,
        team_id: Annotated[
            str | None,
            Field(
                description=(
                    "Workspace/team ID. Optional — resolved from the API token when that "
                    "token reaches exactly one workspace."
                )
            ),
        ] = None,
    ) -> str:
        """Upload a file (e.g. an image) as an attachment on a ClickUp task.

        Note: this uploads the file's raw bytes directly — ClickUp's API does
        not accept a remote URL for this endpoint.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        params: dict = {}
        scope = None
        if custom_task_ids:
            # A custom ID is only unique within its workspace. This is a write, so
            # resolve it but never probe several workspaces looking for a match —
            # guessing wrong here would attach the file to the wrong task.
            scope = await resolve_team_scope(client, team_id)
            if scope.error:
                return scope.error
            if len(scope.team_ids) != 1:
                return ambiguous_write_envelope(scope.teams)
            params["custom_task_ids"] = "true"
            params["team_id"] = scope.team_ids[0]
        try:
            result = await client.post_multipart(
                f"/task/{task_id}/attachment",
                field_name="attachment",
                file_content_base64=file_content_base64,
                filename=filename,
                params=params,
            )
            return dump_json_capped(annotate(result, scope) if scope else result)
        except ClickUpError as e:
            return e.to_envelope()

    @mcp.tool()
    async def clickup_create_comment_with_image(
        task_id: Annotated[str, Field(description="The task ID to attach the file to and comment on.")],
        file_content_base64: Annotated[
            str, Field(description="Required. The file's raw bytes, base64-encoded.")
        ],
        filename: Annotated[str, Field(description='Required. The file name (e.g. "screenshot.png").')],
        comment_text: Annotated[
            str | None, Field(description="Optional. Extra text to show above the image in the comment.")
        ] = None,
        notify_all: Annotated[bool, Field(description="Notify all task assignees.")] = False,
        assignee: Annotated[
            int | None, Field(description="User ID to assign the task to when posting this comment.")
        ] = None,
    ) -> str:
        """Upload an image (or any file) and post it inline inside a new
        task comment, in one call.

        ClickUp's comment API has no attachment field of its own — this tool
        uploads the file to the task first, then creates a comment whose text
        embeds the uploaded file's URL using Markdown image syntax
        (`![filename](url)`), which ClickUp's comment renderer displays as
        an inline image rather than a plain link.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            attachment = await client.post_multipart(
                f"/task/{task_id}/attachment",
                field_name="attachment",
                file_content_base64=file_content_base64,
                filename=filename,
            )
        except ClickUpError as e:
            if e.refused or e.status_code == 429:
                return e.to_envelope()
            if e.status_code == 200:
                why = "empty response" if "empty" in e.message else "response was not JSON"
            else:
                why = f"HTTP {e.status_code}" if e.status_code else "network error or timeout"
            return error_envelope(
                "outcome_unknown",
                f"The file may have been uploaded (no clear answer from ClickUp: {why}). The comment was not posted. "
                "Check the task's attachments first; do not repeat blindly.",
                False,
            )
        url = attachment.get("url") if isinstance(attachment, dict) else None
        if not url:
            return error_envelope(
                "upstream_error", f"upload succeeded but no url was returned: {attachment}", False
            )
        markdown_image = f"![{filename}]({url})"
        full_text = f"{comment_text}\n\n{markdown_image}" if comment_text else markdown_image
        body: dict = {"comment_text": full_text, "notify_all": notify_all}
        if assignee is not None:
            body["assignee"] = assignee
        try:
            comment_result = await client.post(f"/task/{task_id}/comment", body)
        except ClickUpError as e:
            att_id = attachment.get("id") if isinstance(attachment, dict) else None
            state = (
                "the comment was not posted"
                if e.refused or e.status_code == 429
                else "the comment may or may not have been posted; check the task's comments first"
            )
            return error_envelope(
                "upstream_error",
                f"Step 1 done: the file is already uploaded (attachment id={att_id}, url={url}); {state}. "
                f"Do not upload it again; post only the comment if needed. ClickUp said: {e.message}",
                False,
                attachment_id=att_id,
                attachment_url=url,
                http_status=e.status_code,
            )
        return dump_json_capped({"attachment": attachment, "comment": comment_result})

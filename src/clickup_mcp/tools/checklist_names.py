"""Single-use checklist and item rename approvals. No credential-header fallback."""

from dataclasses import dataclass
import re
import unicodedata
from typing import Awaitable, Callable

from pydantic import StrictBool
from ..api_client import ClickUpClient
from .._json import dump_json_capped, error_envelope


@dataclass(frozen=True)
class Rename:
    tool: str
    team_id: str
    task_id: str
    checklist_id: str
    item_id: str | None
    expected_name: str
    new_name: str


class Approval:
    """Issuer must consume the corresponding approval durably before handing off this lease."""

    def __init__(
        self, tenant: str, connection: str, actor: str, change: Rename, client: ClickUpClient
    ):
        self._scope = (tenant, connection, actor)
        self._change = change
        self._client = client

    def take(self, request: Rename) -> ClickUpClient | None:
        if not all(type(v) is str and v.strip() for v in self._scope) or request != self._change:
            return None
        client, self._client = self._client, None
        return client


Consumer = Callable[[Rename], Awaitable[Approval | None]]


def _valid(change):
    ids = [change.task_id, change.checklist_id]
    if change.item_id is not None:
        ids.append(change.item_id)
    return (
        re.fullmatch("[1-9][0-9]{0,31}", change.team_id)
        and all(re.fullmatch("[A-Za-z0-9_-]{1,96}", v) for v in ids)
        and change.new_name != change.expected_name
        and all(
            0 < len(v) <= 100
            and v.strip() == v
            and all(unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029" for c in v)
            for v in (change.new_name, change.expected_name)
        )
    )


def _one(rows, key):
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and type(r.get("id")) is str for r in rows
    ):
        return None
    found = [r for r in rows if r["id"] == key]
    return found[0] if len(found) == 1 else None


def _matches(checklist, r, name):
    if (
        not isinstance(checklist, dict)
        or checklist.get("id") != r.checklist_id
        or checklist.get("task_id") != r.task_id
    ):
        return False
    if r.item_id is None:
        return checklist.get("name") == name
    item = _one(checklist.get("items"), r.item_id)
    return item is not None and item.get("name") == name


async def _verify(session, r, name):
    response = await session.get(f"task/{r.task_id}")
    if response.status_code != 200:
        return False
    data = response.json()
    return (
        isinstance(data, dict)
        and data.get("id") == r.task_id
        and data.get("team_id") == r.team_id
        and _matches(_one(data.get("checklists"), r.checklist_id), r, name)
    )


def register(mcp, *, consume: Consumer | None = None):
    async def run(change, confirm):
        denied = error_envelope(
            "unauthorized", "One-use host approval and confirmation required.", False
        )
        if consume is None or confirm is not True:
            return denied
        if not _valid(change):
            return error_envelope("invalid_argument", "Invalid identifiers or names.", False)
        try:
            approval = await consume(change)
            client = approval.take(change) if type(approval) is Approval else None
        except Exception:
            return denied
        if client is None:
            return denied
        path = f"checklist/{change.checklist_id}"
        if change.item_id is not None:
            path += f"/checklist_item/{change.item_id}"
        attempted = False
        unknown = error_envelope(
            "upstream_error", "Outcome unknown. Reconcile before any new approval.", False
        )
        try:
            async with client.rename_session() as session:
                if not await _verify(session, change, change.expected_name):
                    return denied
                attempted = True
                response = await session.put(path, json={"name": change.new_name})
                if response.status_code != 200:
                    return unknown
                if change.item_id is not None and not _matches(
                    response.json().get("checklist"), change, change.new_name
                ):
                    return unknown
                if await _verify(session, change, change.new_name):
                    return dump_json_capped(
                        {
                            "task_id": change.task_id,
                            "checklist_id": change.checklist_id,
                            "item_id": change.item_id,
                            "renamed": True,
                        }
                    )
        except Exception:
            if not attempted:
                return error_envelope("upstream_error", "Cannot verify target.", False)
        return unknown

    def meta(op):
        return {
            "category": "checklists",
            "tags": ["clickup", "checklist", "rename"],
            "operationId": op,
            "requiresExplicitGrant": True,
        }

    hints = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False}

    @mcp.tool(meta=meta("EditChecklist"), annotations=hints)
    async def clickup_rename_checklist(
        team_id: str,
        task_id: str,
        checklist_id: str,
        expected_name: str,
        new_name: str,
        confirm: StrictBool = False,
    ) -> str:
        """Rename one checklist with an exact one-use approval. Verify any uncertain outcome before retry."""
        return await run(
            Rename(
                "clickup_rename_checklist",
                team_id,
                task_id,
                checklist_id,
                None,
                expected_name,
                new_name,
            ),
            confirm,
        )

    @mcp.tool(meta=meta("EditChecklistItem"), annotations=hints)
    async def clickup_rename_checklist_item(
        team_id: str,
        task_id: str,
        checklist_id: str,
        item_id: str,
        expected_name: str,
        new_name: str,
        confirm: StrictBool = False,
    ) -> str:
        """Rename one checklist item with a one-use approval. Verify any uncertain outcome before retry."""
        return await run(
            Rename(
                "clickup_rename_checklist_item",
                team_id,
                task_id,
                checklist_id,
                item_id,
                expected_name,
                new_name,
            ),
            confirm,
        )

"""New tools are off by default (T-725).

A tool added after the list frozen in tests/existing_tools.json carries NEW_TOOL as its
`_meta`. MSPbots Connector then keeps it off until an administrator turns it on for a role
or for everyone. Clients that do not know the mark would show it to every user at once, so
this server lists and answers a marked tool only for a request that carries the
X-MSPbots-New-Tools header; for any other request the tool does not exist.

The header is NOT a permission, only "the caller reads the mark". Whoever can reach this
server can send it and call a new tool: with their own ClickUp token, or, through
mcp-gateway, with the organization's stored one. Who may use a new tool is decided in
MSPbots Connector, not here. Add only read-only tools until the gateway and the vendor proxy
strip the header from outside callers.
"""

import contextvars
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

NEW_TOOLS_HEADER = "x-mspbots-new-tools"
NEW_TOOL: dict[str, Any] = {"requiresExplicitGrant": True}

# Set per request by GatewayTokenMiddleware, like the token.
new_tools_var: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "clickup_new_tools", default=False
)


def is_new(meta: dict[str, Any] | None) -> bool:
    return (meta or {}).get("requiresExplicitGrant") is True


class NewToolsFastMCP(FastMCP):
    """FastMCP that hides marked tools from a request without the header."""

    async def list_tools(self):
        tools = await super().list_tools()
        return tools if new_tools_var.get() else [t for t in tools if not is_new(t.meta)]

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        tool = self._tool_manager.get_tool(name)
        if tool is not None and is_new(tool.meta) and not new_tools_var.get():
            raise ToolError(
                f"Unknown tool: {name}"
            )  # the SDK's own answer for a name it does not have
        return await super().call_tool(name, arguments)

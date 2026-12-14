"""MCP server exposing the four Veredicto tools to Claude Desktop, Claude Code or any MCP client.

Run it with:  .venv/bin/python mcp_server.py   (stdio transport; an MCP client starts it itself)

The tool logic lives in veredicto/tools; this file only adapts it to MCP.
"""

import functools
import inspect
from collections.abc import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from veredicto.tools import check_fraud_signals, draft_response, get_claim_history, get_policy

INSTRUCTIONS = (
    "Auto insurance claims data and triage tools. They only read data and save draft replies; "
    "none of them approves or rejects a claim. A human analyst makes every final decision."
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
SAVES_DRAFT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

mcp = MCPServer("veredicto", instructions=INSTRUCTIONS)


def for_mcp(function: Callable) -> Callable:
    """Adapt a tool for MCP: hide `conn`, and show the model the reason for expected failures."""
    signature = inspect.signature(function)
    visible = [p for name, p in signature.parameters.items() if name != "conn"]

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    wrapper.__signature__ = signature.replace(parameters=visible)
    return wrapper


TOOLS = [
    (get_policy, READ_ONLY),
    (get_claim_history, READ_ONLY),
    (check_fraud_signals, READ_ONLY),
    (draft_response, SAVES_DRAFT),
]

for tool, annotations in TOOLS:
    mcp.add_tool(
        for_mcp(tool),
        name=tool.__name__,
        description=inspect.getdoc(tool),
        annotations=annotations,
    )


if __name__ == "__main__":
    mcp.run()

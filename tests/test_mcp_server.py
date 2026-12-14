import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import mcp_server
from tests.helpers import MISSING_ID

TOOL_NAMES = ["get_policy", "get_claim_history", "check_fraud_signals", "draft_response"]


def list_tools():
    return asyncio.run(mcp_server.mcp.list_tools())


def test_exposes_the_four_tools():
    assert [tool.name for tool in list_tools()] == TOOL_NAMES


def test_internal_conn_parameter_is_hidden():
    for tool in list_tools():
        assert "conn" not in tool.input_schema["properties"]
        assert tool.description


def test_only_draft_response_writes():
    writes = {tool.name for tool in list_tools() if not tool.annotations.read_only_hint}
    assert writes == {"draft_response"}


def test_no_tool_can_change_claim_status():
    assert not {"approve_claim", "reject_claim", "update_claim"} & set(TOOL_NAMES)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_policy", {"customer_id": MISSING_ID}),
        ("check_fraud_signals", {"claim_id": MISSING_ID}),
    ],
)
def test_expected_failures_reach_the_model_with_their_reason(db_conn, tool, arguments):
    with pytest.raises(ToolError, match="does not exist"):
        asyncio.run(mcp_server.mcp.call_tool(tool, arguments))

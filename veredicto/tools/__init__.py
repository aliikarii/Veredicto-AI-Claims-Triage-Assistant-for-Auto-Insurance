"""The agent's tools. Plain Python functions, reused by the agent loop and the MCP server."""

from veredicto.tools.fraud import check_fraud_signals
from veredicto.tools.history import get_claim_history
from veredicto.tools.policy import get_policy
from veredicto.tools.response import draft_response

__all__ = ["check_fraud_signals", "draft_response", "get_claim_history", "get_policy"]

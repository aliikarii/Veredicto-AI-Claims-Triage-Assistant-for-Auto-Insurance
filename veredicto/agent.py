"""The triage agent: a hand-written tool-calling loop over the Anthropic Messages API."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import anthropic
import psycopg
from pydantic import ValidationError

from veredicto import config
from veredicto.claims import get_open_claim
from veredicto.prompts import SYSTEM_PROMPT, claim_message
from veredicto.schemas import TriageResult
from veredicto.tools import check_fraud_signals, draft_response, get_claim_history, get_policy
from veredicto.usage_log import Usage, log_usage

TOOL_FUNCTIONS: dict[str, Callable[..., dict]] = {
    "get_policy": get_policy,
    "get_claim_history": get_claim_history,
    "check_fraud_signals": check_fraud_signals,
    "draft_response": draft_response,
}

TOOL_DEFINITIONS = [
    {
        "name": "get_policy",
        "description": (
            "Get the customer's current policy: number, start and end dates, status "
            "(active, expired or cancelled), coverages (collision, theft, third_party), "
            "deductible, coverage limit and insured vehicle. Read-only."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": {"type": "integer"}},
            "required": ["customer_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_claim_history",
        "description": (
            "Get the customer's claims, most recent first, including the one being "
            "triaged. Read-only."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": {"type": "integer"}},
            "required": ["customer_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_fraud_signals",
        "description": (
            "Run the deterministic fraud rules (NEW_POLICY, LATE_REPORT, HIGH_AMOUNT, "
            "FREQUENT_CLAIMS, POLICY_INACTIVE) on a claim and return the signals that "
            "fired, each with an explanation. Read-only."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"claim_id": {"type": "integer"}},
            "required": ["claim_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "draft_response",
        "description": (
            "Save a draft reply to the customer for the analyst to review. `reasoning` is "
            "a short, polite explanation addressed to the customer; it must not mention "
            "fraud or suspicion. Does not change the claim's status."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "claim_id": {"type": "integer"},
                "recommendation": {
                    "type": "string",
                    "enum": ["fast_track", "needs_review", "possible_fraud"],
                },
                "reasoning": {"type": "string"},
            },
            "required": ["claim_id", "recommendation", "reasoning"],
            "additionalProperties": False,
        },
    },
]

OUTPUT_FORMAT = {"type": "json_schema", "schema": anthropic.transform_schema(TriageResult)}

FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
}


class AgentError(Exception):
    """The agent could not produce a valid recommendation for this claim."""


@dataclass
class TriageRun:
    """One triage run: the validated result plus what it cost."""

    claim_id: int
    model: str
    result: TriageResult
    fraud_check: dict
    draft_id: int
    guardrail_notes: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    latency_ms: int = 0
    cost_usd: Decimal | None = None


def apply_guardrails(
    result: TriageResult, signal_codes: list[str]
) -> tuple[TriageResult, list[str]]:
    """Enforce the business rules in code, whatever the model answered."""
    notes = []
    if sorted(result.fraud_signals) != sorted(signal_codes):
        notes.append(
            f"The model reported fraud signals {result.fraud_signals}; replaced with the "
            f"rule engine's {signal_codes}."
        )
        result = result.model_copy(update={"fraud_signals": signal_codes})
    if result.recommendation == "fast_track" and signal_codes:
        notes.append("fast_track is not allowed when fraud signals fired; set to needs_review.")
        result = result.model_copy(update={"recommendation": "needs_review"})
    if result.recommendation == "fast_track" and not result.covered:
        notes.append("fast_track is not allowed for an uncovered incident; set to needs_review.")
        result = result.model_copy(update={"recommendation": "needs_review"})
    return result, notes


def call_model(client: Any, messages: list) -> Any:
    model = config.ANTHROPIC_MODEL
    fallback = (
        {"betas": [FALLBACK_BETA], "fallbacks": "default"} if model in FALLBACK_MODELS else {}
    )
    return client.beta.messages.create(
        model=model,
        max_tokens=config.MAX_TOKENS,
        system=SYSTEM_PROMPT,
        tools=TOOL_DEFINITIONS,
        messages=messages,
        output_config={"effort": config.ANTHROPIC_EFFORT, "format": OUTPUT_FORMAT},
        cache_control={"type": "ephemeral"},
        **fallback,
    )


def run_tool(block: Any, conn: psycopg.Connection | None) -> tuple[dict, dict | None]:
    """Execute one tool_use block. Returns the tool_result and, if it succeeded, the output."""
    function = TOOL_FUNCTIONS.get(block.name)
    if function is None:
        output, error = None, f"Unknown tool: {block.name}"
    else:
        try:
            output, error = function(**block.input, conn=conn), None
        except (ValueError, TypeError) as exc:
            output, error = None, str(exc)

    tool_result = {
        "type": "tool_result",
        "tool_use_id": block.id,
        "content": error if error else json.dumps(output),
    }
    if error:
        tool_result["is_error"] = True
    return tool_result, output


def triage_claim(
    claim_id: int,
    *,
    client: Any = None,
    conn: psycopg.Connection | None = None,
) -> TriageRun:
    """Run the agent on one open claim and return a validated, guardrailed recommendation.

    Every run is logged in llm_usage, including the ones that fail after calling the model.
    """
    client = client or anthropic.Anthropic()
    claim = get_open_claim(claim_id, conn=conn)
    usage = Usage()
    started = time.perf_counter()
    succeeded = False
    try:
        run = run_agent(claim, client, conn, usage)
        succeeded = True
    finally:
        latency_ms = round((time.perf_counter() - started) * 1000)
        cost = None
        if usage.model_calls:
            cost = log_usage(
                claim_id, config.ANTHROPIC_MODEL, usage, latency_ms, succeeded, conn=conn
            )
    return replace(run, latency_ms=latency_ms, cost_usd=cost)


def run_agent(claim: dict, client: Any, conn: psycopg.Connection | None, usage: Usage) -> TriageRun:
    """The tool-calling loop. Adds the tokens of every model call to `usage`."""
    claim_id = claim["id"]
    messages: list = [{"role": "user", "content": claim_message(claim)}]
    last_draft: tuple[dict, dict] | None = None

    for _ in range(config.MAX_AGENT_TURNS):
        response = call_model(client, messages)
        usage.add_response(response.usage)

        if response.stop_reason == "refusal":
            raise AgentError(f"The model declined to triage claim {claim_id}.")
        if response.stop_reason == "max_tokens":
            raise AgentError("The model ran out of output tokens before finishing.")

        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            break

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            usage.tool_calls += 1
            tool_result, output = run_tool(block, conn)
            results.append(tool_result)
            if block.name == "draft_response" and output is not None:
                last_draft = (block.input, output)
        messages.append({"role": "user", "content": results})
    else:
        raise AgentError(f"The agent did not finish within {config.MAX_AGENT_TURNS} turns.")

    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        result = TriageResult.model_validate_json(text)
    except ValidationError as exc:
        raise AgentError(f"The model's answer did not match the schema: {exc}") from exc

    fraud_check = check_fraud_signals(claim_id, conn=conn)
    signal_codes = [s["code"] for s in fraud_check["signals"]]
    result, notes = apply_guardrails(result, signal_codes)

    if last_draft is None:
        raise AgentError("The agent did not save a draft response.")
    draft_input, draft = last_draft
    if draft_input["recommendation"] != result.recommendation:
        draft = draft_response(claim_id, result.recommendation, draft_input["reasoning"], conn=conn)
        notes.append("The draft was rewritten to match the corrected recommendation.")
    result = result.model_copy(update={"draft_response": draft["draft_text"]})

    return TriageRun(
        claim_id=claim_id,
        model=config.ANTHROPIC_MODEL,
        result=result,
        fraud_check=fraud_check,
        draft_id=draft["id"],
        guardrail_notes=notes,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_creation_tokens=usage.cache_creation_tokens,
        model_calls=usage.model_calls,
        tool_calls=usage.tool_calls,
    )

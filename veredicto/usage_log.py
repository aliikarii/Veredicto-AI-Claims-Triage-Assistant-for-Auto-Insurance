"""Token, cost and latency accounting for every agent run."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg

from veredicto import config
from veredicto.db import use_connection

PER_MILLION = Decimal(1_000_000)


@dataclass
class Usage:
    """Totals across all the model calls of one run. input_tokens includes the cached ones."""

    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0

    def add_response(self, api_usage: Any) -> None:
        """Add the usage of one API response. The API reports cached tokens separately."""
        cache_read = api_usage.cache_read_input_tokens or 0
        cache_creation = api_usage.cache_creation_input_tokens or 0
        self.input_tokens += api_usage.input_tokens + cache_read + cache_creation
        self.cache_read_tokens += cache_read
        self.cache_creation_tokens += cache_creation
        self.output_tokens += api_usage.output_tokens
        self.model_calls += 1


def estimate_cost(model: str, usage: Usage) -> Decimal | None:
    """Estimated cost in USD, or None if the model has no price configured."""
    prices = config.PRICES_PER_MILLION.get(model)
    if prices is None:
        return None
    uncached = usage.input_tokens - usage.cache_read_tokens - usage.cache_creation_tokens
    total = (
        uncached * Decimal(prices["input"])
        + usage.cache_read_tokens * Decimal(prices["cache_read"])
        + usage.cache_creation_tokens * Decimal(prices["cache_write"])
        + usage.output_tokens * Decimal(prices["output"])
    )
    return (total / PER_MILLION).quantize(Decimal("0.000001"))


def log_usage(
    claim_id: int,
    model: str,
    usage: Usage,
    latency_ms: int,
    succeeded: bool,
    *,
    conn: psycopg.Connection | None = None,
) -> Decimal | None:
    """Save one run in llm_usage and return its estimated cost."""
    cost = estimate_cost(model, usage)
    with use_connection(conn) as c:
        c.execute(
            """
            INSERT INTO llm_usage (claim_id, model, input_tokens, cache_read_tokens,
                                   cache_creation_tokens, output_tokens, model_calls,
                                   tool_calls, latency_ms, cost_usd, succeeded)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                claim_id,
                model,
                usage.input_tokens,
                usage.cache_read_tokens,
                usage.cache_creation_tokens,
                usage.output_tokens,
                usage.model_calls,
                usage.tool_calls,
                latency_ms,
                cost,
                succeeded,
            ),
        )
    return cost


def usage_stats(*, conn: psycopg.Connection | None = None) -> list[dict]:
    """Per-model summary of every logged run."""
    with use_connection(conn) as c:
        return c.execute(
            """
            SELECT model,
                   count(*)                                        AS runs,
                   count(*) FILTER (WHERE NOT succeeded)           AS failed_runs,
                   count(DISTINCT claim_id)                        AS claims,
                   count(*) FILTER (WHERE cost_usd IS NULL)        AS unpriced_runs,
                   avg(cost_usd)                                   AS avg_cost_per_run,
                   sum(cost_usd) / NULLIF(count(DISTINCT claim_id), 0) AS cost_per_claim,
                   sum(cost_usd)                                   AS total_cost,
                   avg(latency_ms)                                 AS avg_latency_ms,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms,
                   avg(input_tokens)                               AS avg_input_tokens,
                   avg(output_tokens)                              AS avg_output_tokens,
                   avg(tool_calls)                                 AS avg_tool_calls,
                   sum(cache_read_tokens)::float / NULLIF(sum(input_tokens), 0) AS cache_hit_ratio
            FROM llm_usage
            GROUP BY model
            ORDER BY model
            """
        ).fetchall()

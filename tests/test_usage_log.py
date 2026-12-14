from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tests.helpers import TODAY, insert_claim, insert_customer, insert_policy
from veredicto.usage_log import Usage, estimate_cost, log_usage, usage_stats

TEST_MODEL = "test-model-for-usage-stats"


def api_usage(input_tokens=0, output_tokens=0, cache_read=0, cache_creation=0):
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_creation,
    )


def test_input_tokens_include_cached_ones():
    usage = Usage()
    usage.add_response(
        api_usage(input_tokens=8, output_tokens=100, cache_read=900, cache_creation=92)
    )
    usage.add_response(
        api_usage(input_tokens=50, output_tokens=20, cache_read=None, cache_creation=None)
    )
    assert usage.input_tokens == 8 + 900 + 92 + 50
    assert usage.cache_read_tokens == 900
    assert usage.cache_creation_tokens == 92
    assert usage.output_tokens == 120
    assert usage.model_calls == 2


class TestEstimateCost:
    def test_prices_each_kind_of_token_separately(self, monkeypatch):
        prices = {"input": "2.00", "output": "10.00", "cache_read": "0.10", "cache_write": "2.50"}
        monkeypatch.setattr("veredicto.config.PRICES_PER_MILLION", {"m": prices})
        usage = Usage(
            input_tokens=1_000_000,
            cache_read_tokens=600_000,
            cache_creation_tokens=100_000,
            output_tokens=50_000,
        )
        # 300k uncached * 2 + 600k read * 0.10 + 100k write * 2.50 + 50k output * 10
        assert estimate_cost("m", usage) == Decimal("0.600000") + Decimal("0.060000") + Decimal(
            "0.250000"
        ) + Decimal("0.500000")

    def test_unknown_model_has_no_cost(self):
        assert estimate_cost("not-a-real-model", Usage(input_tokens=10)) is None

    def test_real_models_are_priced(self):
        usage = Usage(input_tokens=15_000, output_tokens=2_000)
        for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"):
            assert estimate_cost(model, usage) > 0


@pytest.fixture
def claim_id(db_conn):
    customer_id = insert_customer(db_conn)
    policy_id = insert_policy(
        db_conn, customer_id, "TEST-USAGE", TODAY - timedelta(days=200), TODAY + timedelta(days=165)
    )
    return insert_claim(
        db_conn, customer_id, policy_id, TODAY - timedelta(days=3), TODAY - timedelta(days=2)
    )


def test_log_and_aggregate(db_conn, claim_id, monkeypatch):
    monkeypatch.setattr(
        "veredicto.config.PRICES_PER_MILLION",
        {TEST_MODEL: {"input": "1", "output": "1", "cache_read": "1", "cache_write": "1"}},
    )
    usage = Usage(
        input_tokens=1000, cache_read_tokens=500, output_tokens=200, model_calls=2, tool_calls=3
    )
    cost = log_usage(claim_id, TEST_MODEL, usage, 4000, True, conn=db_conn)
    log_usage(claim_id, TEST_MODEL, usage, 2000, False, conn=db_conn)
    assert cost == Decimal("0.001200")

    row = next(r for r in usage_stats(conn=db_conn) if r["model"] == TEST_MODEL)
    assert row["runs"] == 2
    assert row["failed_runs"] == 1
    assert row["claims"] == 1
    assert row["avg_cost_per_run"] == Decimal("0.0012")
    assert row["cost_per_claim"] == Decimal("0.0024")
    assert row["avg_latency_ms"] == 3000
    assert row["cache_hit_ratio"] == 0.5


def test_unpriced_model_is_logged_with_null_cost(db_conn, claim_id):
    assert log_usage(claim_id, TEST_MODEL, Usage(input_tokens=5), 10, True, conn=db_conn) is None
    row = next(r for r in usage_stats(conn=db_conn) if r["model"] == TEST_MODEL)
    assert row["unpriced_runs"] == 1
    assert row["total_cost"] is None

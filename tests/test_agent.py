import copy
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tests.helpers import TODAY, insert_claim, insert_customer, insert_policy
from veredicto.agent import AgentError, apply_guardrails, triage_claim
from veredicto.schemas import TriageResult


def text(value: str):
    return SimpleNamespace(type="text", text=value)


def tool_use(block_id: str, name: str, **arguments):
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=arguments)


def response(*content, stop_reason: str = "tool_use"):
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=200,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(content=list(content), stop_reason=stop_reason, usage=usage)


class FakeClient:
    """Stands in for anthropic.Anthropic(): replays scripted responses, records requests."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append(copy.copy(kwargs["messages"]))
        return self.responses.pop(0)


def answer(claim_id: int, **changes) -> str:
    result = {
        "recommendation": "fast_track",
        "incident_type": "collision",
        "damages": "Rear bumper.",
        "injuries": "no",
        "covered": True,
        "fraud_signals": [],
        "missing_information": [],
        "reasoning": "Covered collision, no signals.",
        "draft_response": "placeholder",
    }
    return json.dumps(result | changes)


def happy_path(claim_id: int, customer_id: int, recommendation: str = "fast_track", **changes):
    return [
        response(
            tool_use("t1", "get_policy", customer_id=customer_id),
            tool_use("t2", "check_fraud_signals", claim_id=claim_id),
        ),
        response(
            tool_use(
                "t3",
                "draft_response",
                claim_id=claim_id,
                recommendation=recommendation,
                reasoning="We received your report.",
            ),
        ),
        response(
            text(answer(claim_id, recommendation=recommendation, **changes)), stop_reason="end_turn"
        ),
    ]


@pytest.fixture
def clean_claim(db_conn):
    customer_id = insert_customer(db_conn)
    policy_id = insert_policy(
        db_conn, customer_id, "TEST-AGENT", TODAY - timedelta(days=200), TODAY + timedelta(days=165)
    )
    claim_id = insert_claim(
        db_conn, customer_id, policy_id, TODAY - timedelta(days=3), TODAY - timedelta(days=2)
    )
    return {"claim_id": claim_id, "customer_id": customer_id, "policy_id": policy_id}


class TestTriageClaim:
    def test_runs_tools_and_returns_validated_result(self, db_conn, clean_claim):
        claim_id, customer_id = clean_claim["claim_id"], clean_claim["customer_id"]
        client = FakeClient(happy_path(claim_id, customer_id))

        run = triage_claim(claim_id, client=client, conn=db_conn)

        assert run.result.recommendation == "fast_track"
        assert run.result.draft_response.startswith("Dear Test Customer")
        assert run.guardrail_notes == []
        assert run.tool_calls == 3
        assert (run.input_tokens, run.output_tokens) == (3000, 600)
        tool_results = client.requests[1][-1]["content"]
        assert [r["tool_use_id"] for r in tool_results] == ["t1", "t2"]
        assert "TEST-AGENT" in tool_results[0]["content"]

    def test_logs_the_run_with_cost(self, db_conn, clean_claim, monkeypatch):
        monkeypatch.setattr("veredicto.config.ANTHROPIC_MODEL", "claude-sonnet-5-5")
        claim_id, customer_id = clean_claim["claim_id"], clean_claim["customer_id"]

        run = triage_claim(
            claim_id, client=FakeClient(happy_path(claim_id, customer_id)), conn=db_conn
        )

        row = db_conn.execute("SELECT * FROM llm_usage WHERE claim_id = %s", (claim_id,)).fetchone()
        assert (row["input_tokens"], row["output_tokens"]) == (3000, 600)
        assert (row["model_calls"], row["tool_calls"], row["succeeded"]) == (3, 3, True)
        assert row["latency_ms"] == run.latency_ms
        assert run.cost_usd == row["cost_usd"] == Decimal("0.012000")

    def test_failed_runs_are_logged_too(self, db_conn, clean_claim):
        client = FakeClient([response(stop_reason="refusal")])
        with pytest.raises(AgentError):
            triage_claim(clean_claim["claim_id"], client=client, conn=db_conn)

        row = db_conn.execute(
            "SELECT * FROM llm_usage WHERE claim_id = %s", (clean_claim["claim_id"],)
        ).fetchone()
        assert (row["model_calls"], row["succeeded"]) == (1, False)

    def test_no_model_call_means_nothing_to_log(self, db_conn, clean_claim):
        claim_id = clean_claim["claim_id"]
        db_conn.execute("UPDATE claims SET status = 'approved' WHERE id = %s", (claim_id,))
        with pytest.raises(ValueError):
            triage_claim(claim_id, client=FakeClient([]), conn=db_conn)
        count = db_conn.execute(
            "SELECT count(*) AS n FROM llm_usage WHERE claim_id = %s", (claim_id,)
        ).fetchone()["n"]
        assert count == 0

    def test_never_changes_claim_status(self, db_conn, clean_claim):
        claim_id = clean_claim["claim_id"]
        triage_claim(
            claim_id,
            client=FakeClient(happy_path(claim_id, clean_claim["customer_id"])),
            conn=db_conn,
        )
        status = db_conn.execute("SELECT status FROM claims WHERE id = %s", (claim_id,)).fetchone()[
            "status"
        ]
        assert status == "pending"

    def test_tool_errors_go_back_to_the_model(self, db_conn, clean_claim):
        claim_id, customer_id = clean_claim["claim_id"], clean_claim["customer_id"]
        script = happy_path(claim_id, customer_id)
        script.insert(0, response(tool_use("t0", "get_policy", customer_id=999_999_999)))
        client = FakeClient(script)

        triage_claim(claim_id, client=client, conn=db_conn)

        error = client.requests[1][-1]["content"][0]
        assert error["is_error"] is True
        assert "does not exist" in error["content"]

    def test_guardrail_overrides_fast_track_with_fraud_signals(self, db_conn):
        customer_id = insert_customer(db_conn, "New Customer")
        policy_id = insert_policy(
            db_conn,
            customer_id,
            "TEST-FRESH",
            TODAY - timedelta(days=5),
            TODAY + timedelta(days=360),
        )
        claim_id = insert_claim(
            db_conn, customer_id, policy_id, TODAY - timedelta(days=2), TODAY - timedelta(days=1)
        )

        run = triage_claim(
            claim_id, client=FakeClient(happy_path(claim_id, customer_id)), conn=db_conn
        )

        assert run.result.recommendation == "needs_review"
        assert run.result.fraud_signals == ["NEW_POLICY"]
        assert len(run.guardrail_notes) == 3
        drafts = db_conn.execute(
            "SELECT count(*) AS n FROM claim_drafts WHERE claim_id = %s", (claim_id,)
        ).fetchone()["n"]
        assert drafts == 2

    def test_refusal_raises(self, db_conn, clean_claim):
        client = FakeClient([response(stop_reason="refusal")])
        with pytest.raises(AgentError, match="declined"):
            triage_claim(clean_claim["claim_id"], client=client, conn=db_conn)

    def test_invalid_json_raises(self, db_conn, clean_claim):
        client = FakeClient(
            [response(text('{"recommendation": "approve"}'), stop_reason="end_turn")]
        )
        with pytest.raises(AgentError, match="schema"):
            triage_claim(clean_claim["claim_id"], client=client, conn=db_conn)

    def test_missing_draft_raises(self, db_conn, clean_claim):
        claim_id = clean_claim["claim_id"]
        client = FakeClient([response(text(answer(claim_id)), stop_reason="end_turn")])
        with pytest.raises(AgentError, match="draft"):
            triage_claim(claim_id, client=client, conn=db_conn)

    def test_stops_after_max_turns(self, db_conn, clean_claim, monkeypatch):
        monkeypatch.setattr("veredicto.config.MAX_AGENT_TURNS", 2)
        customer_id = clean_claim["customer_id"]
        client = FakeClient(
            [response(tool_use(f"t{i}", "get_policy", customer_id=customer_id)) for i in range(2)]
        )
        with pytest.raises(AgentError, match="2 turns"):
            triage_claim(clean_claim["claim_id"], client=client, conn=db_conn)

    def test_closed_claim_is_rejected_before_calling_the_model(self, db_conn, clean_claim):
        db_conn.execute(
            "UPDATE claims SET status = 'approved' WHERE id = %s", (clean_claim["claim_id"],)
        )
        client = FakeClient([])
        with pytest.raises(ValueError, match="already approved"):
            triage_claim(clean_claim["claim_id"], client=client, conn=db_conn)
        assert client.requests == []


def result(**changes) -> TriageResult:
    return TriageResult.model_validate_json(answer(1, **changes))


class TestGuardrails:
    def test_clean_result_passes_unchanged(self):
        original = result()
        guarded, notes = apply_guardrails(original, [])
        assert guarded == original
        assert notes == []

    def test_signals_come_from_the_rule_engine(self):
        guarded, _ = apply_guardrails(
            result(recommendation="needs_review", fraud_signals=["HIGH_AMOUNT"]), ["LATE_REPORT"]
        )
        assert guarded.fraud_signals == ["LATE_REPORT"]

    def test_fast_track_with_signals_becomes_needs_review(self):
        guarded, notes = apply_guardrails(result(fraud_signals=["LATE_REPORT"]), ["LATE_REPORT"])
        assert guarded.recommendation == "needs_review"
        assert len(notes) == 1

    def test_fast_track_when_not_covered_becomes_needs_review(self):
        guarded, _ = apply_guardrails(result(covered=False), [])
        assert guarded.recommendation == "needs_review"

    def test_possible_fraud_is_never_softened(self):
        guarded, _ = apply_guardrails(
            result(recommendation="possible_fraud", fraud_signals=["HIGH_AMOUNT"]), ["HIGH_AMOUNT"]
        )
        assert guarded.recommendation == "possible_fraud"

from datetime import timedelta

import pytest

from tests.helpers import TODAY, insert_claim, insert_customer, insert_policy
from veredicto.claims import get_open_claim, list_open_claims, record_decision
from veredicto.tools import draft_response


@pytest.fixture
def claim_id(db_conn):
    customer_id = insert_customer(db_conn)
    policy_id = insert_policy(
        db_conn,
        customer_id,
        "TEST-DECIDE",
        TODAY - timedelta(days=200),
        TODAY + timedelta(days=165),
    )
    return insert_claim(
        db_conn, customer_id, policy_id, TODAY - timedelta(days=3), TODAY - timedelta(days=2)
    )


def claim_row(conn, claim_id: int) -> dict:
    return conn.execute("SELECT * FROM claims WHERE id = %s", (claim_id,)).fetchone()


@pytest.mark.parametrize(
    ("decision", "status"),
    [("approve", "approved"), ("reject", "rejected"), ("review", "in_review")],
)
def test_records_decision_with_analyst_and_ai_recommendation(db_conn, claim_id, decision, status):
    assert (
        record_decision(claim_id, decision, "analyst-test", "needs_review", "Why.", conn=db_conn)
        == status
    )
    row = claim_row(db_conn, claim_id)
    assert row["status"] == status
    assert row["reviewed_by"] == "analyst-test"
    assert row["reviewed_at"] is not None
    assert row["ai_recommendation"] == "needs_review"


def test_approves_the_draft_only_when_asked(db_conn, claim_id):
    draft = draft_response(claim_id, "fast_track", "We have your report.", conn=db_conn)
    record_decision(
        claim_id,
        "approve",
        "analyst-test",
        "fast_track",
        "Why.",
        approved_draft_id=draft["id"],
        conn=db_conn,
    )
    approved = db_conn.execute(
        "SELECT approved_by_human FROM claim_drafts WHERE id = %s", (draft["id"],)
    ).fetchone()["approved_by_human"]
    assert approved is True


def test_closed_claims_cannot_be_decided_twice(db_conn, claim_id):
    record_decision(claim_id, "reject", "analyst-test", "possible_fraud", "Why.", conn=db_conn)
    with pytest.raises(ValueError, match="already closed"):
        record_decision(claim_id, "approve", "analyst-test", "possible_fraud", "Why.", conn=db_conn)


def test_in_review_claims_can_still_be_decided(db_conn, claim_id):
    record_decision(claim_id, "review", "analyst-1", "needs_review", "Why.", conn=db_conn)
    assert (
        record_decision(claim_id, "approve", "analyst-2", "needs_review", "Why.", conn=db_conn)
        == "approved"
    )


@pytest.mark.parametrize(("decision", "analyst"), [("approved", "analyst-test"), ("approve", " ")])
def test_rejects_invalid_input(db_conn, claim_id, decision, analyst):
    with pytest.raises(ValueError):
        record_decision(claim_id, decision, analyst, "needs_review", "Why.", conn=db_conn)
    assert claim_row(db_conn, claim_id)["status"] == "pending"


def test_queue_lists_only_open_claims(db_conn, claim_id):
    open_ids = {c["id"] for c in list_open_claims(conn=db_conn)}
    assert claim_id in open_ids
    record_decision(claim_id, "approve", "analyst-test", "fast_track", "Why.", conn=db_conn)
    assert claim_id not in {c["id"] for c in list_open_claims(conn=db_conn)}
    with pytest.raises(ValueError, match="already approved"):
        get_open_claim(claim_id, conn=db_conn)

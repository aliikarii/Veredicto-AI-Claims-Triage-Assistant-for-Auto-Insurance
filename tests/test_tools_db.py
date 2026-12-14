from datetime import timedelta

import pytest

from tests.helpers import MISSING_ID, TODAY, insert_claim, insert_customer, insert_policy
from veredicto.tools import check_fraud_signals, draft_response, get_claim_history, get_policy


@pytest.fixture
def renewed_customer(db_conn):
    """A customer whose active policy renewed an expired one 10 days ago."""
    customer_id = insert_customer(db_conn)
    renewal_day = TODAY - timedelta(days=10)
    old_id = insert_policy(
        db_conn,
        customer_id,
        "TEST-OLD",
        renewal_day - timedelta(days=365),
        renewal_day,
        status="expired",
    )
    new_id = insert_policy(
        db_conn,
        customer_id,
        "TEST-NEW",
        renewal_day,
        renewal_day + timedelta(days=365),
        theft=False,
    )
    return {"customer_id": customer_id, "old_policy_id": old_id, "new_policy_id": new_id}


class TestGetPolicy:
    def test_returns_latest_policy_with_vehicle(self, db_conn, renewed_customer):
        result = get_policy(renewed_customer["customer_id"], conn=db_conn)
        policy = result["policy"]
        assert policy["policy_number"] == "TEST-NEW"
        assert policy["status"] == "active"
        assert policy["coverage_theft"] is False
        assert policy["deductible"] == 500.0
        assert policy["vehicle_make"] == "Toyota"
        assert result["customer_name"] == "Test Customer"

    def test_customer_without_policy_gets_none(self, db_conn):
        customer_id = insert_customer(db_conn, "No Policy")
        assert get_policy(customer_id, conn=db_conn)["policy"] is None

    def test_unknown_customer_raises(self, db_conn):
        with pytest.raises(ValueError, match="does not exist"):
            get_policy(MISSING_ID, conn=db_conn)


class TestGetClaimHistory:
    def test_returns_claims_most_recent_first(self, db_conn, renewed_customer):
        c = renewed_customer
        older = insert_claim(
            db_conn,
            c["customer_id"],
            c["old_policy_id"],
            TODAY - timedelta(days=200),
            TODAY - timedelta(days=199),
            status="approved",
        )
        newer = insert_claim(
            db_conn,
            c["customer_id"],
            c["new_policy_id"],
            TODAY - timedelta(days=2),
            TODAY - timedelta(days=1),
        )
        result = get_claim_history(c["customer_id"], conn=db_conn)
        assert result["claim_count"] == 2
        assert [claim["id"] for claim in result["claims"]] == [newer, older]
        assert isinstance(result["claims"][0]["incident_date"], str)

    def test_unknown_customer_raises(self, db_conn):
        with pytest.raises(ValueError, match="does not exist"):
            get_claim_history(MISSING_ID, conn=db_conn)


class TestCheckFraudSignals:
    def test_renewal_does_not_fire_new_policy(self, db_conn, renewed_customer):
        c = renewed_customer
        claim_id = insert_claim(
            db_conn,
            c["customer_id"],
            c["new_policy_id"],
            TODAY - timedelta(days=5),
            TODAY - timedelta(days=4),
        )
        result = check_fraud_signals(claim_id, conn=db_conn)
        assert result["signals"] == []
        assert result["policy_number"] == "TEST-NEW"

    def test_first_policy_fires_new_policy(self, db_conn):
        customer_id = insert_customer(db_conn, "Brand New")
        policy_id = insert_policy(
            db_conn,
            customer_id,
            "TEST-FIRST",
            TODAY - timedelta(days=10),
            TODAY + timedelta(days=355),
        )
        claim_id = insert_claim(
            db_conn, customer_id, policy_id, TODAY - timedelta(days=5), TODAY - timedelta(days=4)
        )
        codes = [s["code"] for s in check_fraud_signals(claim_id, conn=db_conn)["signals"]]
        assert codes == ["NEW_POLICY"]

    def test_counts_only_other_claims_in_the_last_year(self, db_conn, renewed_customer):
        c = renewed_customer
        for days_ago in (30, 100, 300, 500):
            insert_claim(
                db_conn,
                c["customer_id"],
                c["old_policy_id"],
                TODAY - timedelta(days=days_ago),
                TODAY - timedelta(days=days_ago),
                status="approved",
            )
        claim_id = insert_claim(
            db_conn,
            c["customer_id"],
            c["new_policy_id"],
            TODAY - timedelta(days=2),
            TODAY - timedelta(days=1),
        )
        signals = check_fraud_signals(claim_id, conn=db_conn)["signals"]
        assert [s["code"] for s in signals] == ["FREQUENT_CLAIMS"]
        assert "3 other claims" in signals[0]["explanation"]

    def test_unknown_claim_raises(self, db_conn):
        with pytest.raises(ValueError, match="does not exist"):
            check_fraud_signals(MISSING_ID, conn=db_conn)


class TestDraftResponse:
    def test_saves_unapproved_draft_and_leaves_claim_pending(self, db_conn, renewed_customer):
        c = renewed_customer
        claim_id = insert_claim(
            db_conn,
            c["customer_id"],
            c["new_policy_id"],
            TODAY - timedelta(days=2),
            TODAY - timedelta(days=1),
        )
        draft = draft_response(claim_id, "fast_track", "We have your report.", conn=db_conn)

        assert draft["approved_by_human"] is False
        assert "Dear Test Customer" in draft["draft_text"]
        status = db_conn.execute("SELECT status FROM claims WHERE id = %s", (claim_id,)).fetchone()[
            "status"
        ]
        assert status == "pending"

    def test_refuses_closed_claims(self, db_conn, renewed_customer):
        c = renewed_customer
        claim_id = insert_claim(
            db_conn,
            c["customer_id"],
            c["new_policy_id"],
            TODAY - timedelta(days=2),
            TODAY - timedelta(days=1),
            status="approved",
        )
        with pytest.raises(ValueError, match="already approved"):
            draft_response(claim_id, "fast_track", "We have your report.", conn=db_conn)

    def test_unknown_claim_raises(self, db_conn):
        with pytest.raises(ValueError, match="does not exist"):
            draft_response(MISSING_ID, "needs_review", "We have your report.", conn=db_conn)

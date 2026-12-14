from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from veredicto.tools.fraud import (
    ClaimFacts,
    evaluate,
    frequent_claims,
    high_amount,
    late_report,
    new_policy,
    policy_inactive,
)

POLICY_START = date(2026, 1, 1)

CLEAN = ClaimFacts(
    incident_date=POLICY_START + timedelta(days=100),
    reported_date=POLICY_START + timedelta(days=102),
    estimated_amount=Decimal("2000"),
    policy_start=POLICY_START,
    policy_end=POLICY_START + timedelta(days=365),
    coverage_limit=Decimal("10000"),
    is_renewal=False,
    previous_claims_last_year=0,
)


def facts(**changes) -> ClaimFacts:
    return replace(CLEAN, **changes)


def test_clean_claim_fires_no_rule():
    assert evaluate(CLEAN) == []


class TestNewPolicy:
    @pytest.mark.parametrize("days", [0, 1, 29])
    def test_fires_within_30_days_of_start(self, days):
        signal = new_policy(facts(incident_date=POLICY_START + timedelta(days=days)))
        assert signal is not None
        assert signal.code == "NEW_POLICY"
        assert f"{days} days" in signal.explanation

    def test_does_not_fire_on_day_30(self):
        assert new_policy(facts(incident_date=POLICY_START + timedelta(days=30))) is None

    def test_ignores_renewals(self):
        renewal = facts(incident_date=POLICY_START + timedelta(days=5), is_renewal=True)
        assert new_policy(renewal) is None

    def test_incident_before_start_is_left_to_policy_inactive(self):
        day = POLICY_START - timedelta(days=1)
        early = facts(incident_date=day, reported_date=day)
        assert new_policy(early) is None
        assert [s.code for s in evaluate(early)] == ["POLICY_INACTIVE"]


class TestLateReport:
    def test_fires_after_30_days(self):
        signal = late_report(facts(reported_date=CLEAN.incident_date + timedelta(days=31)))
        assert signal is not None
        assert signal.code == "LATE_REPORT"

    @pytest.mark.parametrize("days", [0, 30])
    def test_does_not_fire_up_to_30_days(self, days):
        assert late_report(facts(reported_date=CLEAN.incident_date + timedelta(days=days))) is None


class TestHighAmount:
    def test_fires_above_80_percent_of_limit(self):
        signal = high_amount(facts(estimated_amount=Decimal("8000.01")))
        assert signal is not None
        assert signal.code == "HIGH_AMOUNT"

    def test_does_not_fire_at_exactly_80_percent(self):
        assert high_amount(facts(estimated_amount=Decimal("8000"))) is None

    def test_fires_above_the_limit(self):
        assert high_amount(facts(estimated_amount=Decimal("15000"))) is not None


class TestFrequentClaims:
    @pytest.mark.parametrize("count", [3, 7])
    def test_fires_from_3_previous_claims(self, count):
        signal = frequent_claims(facts(previous_claims_last_year=count))
        assert signal is not None
        assert signal.code == "FREQUENT_CLAIMS"

    def test_does_not_fire_with_2_previous_claims(self):
        assert frequent_claims(facts(previous_claims_last_year=2)) is None


class TestPolicyInactive:
    def test_fires_after_policy_end(self):
        signal = policy_inactive(facts(incident_date=CLEAN.policy_end + timedelta(days=1)))
        assert signal is not None
        assert signal.code == "POLICY_INACTIVE"

    def test_fires_before_policy_start(self):
        assert policy_inactive(facts(incident_date=POLICY_START - timedelta(days=1))) is not None

    @pytest.mark.parametrize("day", [POLICY_START, POLICY_START + timedelta(days=365)])
    def test_start_and_end_dates_are_inclusive(self, day):
        assert policy_inactive(facts(incident_date=day, reported_date=day)) is None


def test_evaluate_can_fire_every_rule_in_order():
    incident = POLICY_START + timedelta(days=400)
    worst = facts(
        policy_start=incident - timedelta(days=10),
        policy_end=incident - timedelta(days=1),
        incident_date=incident,
        reported_date=incident + timedelta(days=45),
        estimated_amount=Decimal("9500"),
        previous_claims_last_year=4,
    )
    assert [s.code for s in evaluate(worst)] == [
        "NEW_POLICY",
        "LATE_REPORT",
        "HIGH_AMOUNT",
        "FREQUENT_CLAIMS",
        "POLICY_INACTIVE",
    ]

"""Tool: check_fraud_signals. Deterministic rules only, no LLM. Read-only.

Each rule is a pure function of ClaimFacts, so it can be unit-tested without a database.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

import psycopg

from veredicto.db import use_connection

NEW_POLICY_DAYS = 30
LATE_REPORT_DAYS = 30
HIGH_AMOUNT_RATIO = Decimal("0.8")
FREQUENT_CLAIMS_COUNT = 3
FREQUENT_CLAIMS_LOOKBACK_DAYS = 365


@dataclass(frozen=True)
class ClaimFacts:
    """Everything the rules need about one claim and the policy it was filed under."""

    incident_date: date
    reported_date: date
    estimated_amount: Decimal
    policy_start: date
    policy_end: date
    coverage_limit: Decimal
    is_renewal: bool
    previous_claims_last_year: int


@dataclass(frozen=True)
class FraudSignal:
    code: str
    explanation: str


def new_policy(facts: ClaimFacts) -> FraudSignal | None:
    """Incident less than 30 days after the policy started. Renewals don't count."""
    days = (facts.incident_date - facts.policy_start).days
    if facts.is_renewal or not 0 <= days < NEW_POLICY_DAYS:
        return None
    return FraudSignal(
        "NEW_POLICY",
        f"The incident happened {days} days after the policy started "
        f"(threshold: {NEW_POLICY_DAYS} days).",
    )


def late_report(facts: ClaimFacts) -> FraudSignal | None:
    """Claim reported more than 30 days after the incident."""
    days = (facts.reported_date - facts.incident_date).days
    if days <= LATE_REPORT_DAYS:
        return None
    return FraudSignal(
        "LATE_REPORT",
        f"The claim was reported {days} days after the incident "
        f"(threshold: {LATE_REPORT_DAYS} days).",
    )


def high_amount(facts: ClaimFacts) -> FraudSignal | None:
    """Estimated amount above 80% of the coverage limit."""
    ratio = facts.estimated_amount / facts.coverage_limit
    if ratio <= HIGH_AMOUNT_RATIO:
        return None
    return FraudSignal(
        "HIGH_AMOUNT",
        f"The estimated amount ({facts.estimated_amount:,.2f}) is {ratio:.0%} of the coverage "
        f"limit ({facts.coverage_limit:,.2f}); threshold: {HIGH_AMOUNT_RATIO:.0%}.",
    )


def frequent_claims(facts: ClaimFacts) -> FraudSignal | None:
    """Customer filed 3 or more other claims in the 12 months before the incident."""
    if facts.previous_claims_last_year < FREQUENT_CLAIMS_COUNT:
        return None
    return FraudSignal(
        "FREQUENT_CLAIMS",
        f"The customer filed {facts.previous_claims_last_year} other claims in the 12 months "
        f"before this incident (threshold: {FREQUENT_CLAIMS_COUNT}).",
    )


def policy_inactive(facts: ClaimFacts) -> FraudSignal | None:
    """Incident outside the policy period. Both dates are inclusive."""
    if facts.policy_start <= facts.incident_date <= facts.policy_end:
        return None
    return FraudSignal(
        "POLICY_INACTIVE",
        f"The incident date ({facts.incident_date}) is outside the policy period "
        f"({facts.policy_start} to {facts.policy_end}).",
    )


RULES: list[Callable[[ClaimFacts], FraudSignal | None]] = [
    new_policy,
    late_report,
    high_amount,
    frequent_claims,
    policy_inactive,
]


def evaluate(facts: ClaimFacts) -> list[FraudSignal]:
    """Run every rule and return the signals that fired, in rule order."""
    return [signal for rule in RULES if (signal := rule(facts)) is not None]


def load_facts(claim_id: int, conn: psycopg.Connection) -> tuple[ClaimFacts, str]:
    """Read the facts for one claim; also returns the policy number it was filed under."""
    row = conn.execute(
        """
        SELECT c.incident_date, c.reported_date, c.estimated_amount,
               p.policy_number, p.start_date, p.end_date, p.coverage_limit,
               EXISTS (
                   SELECT 1 FROM policies prev
                   WHERE prev.customer_id = p.customer_id
                     AND prev.id <> p.id
                     AND prev.end_date = p.start_date
               ) AS is_renewal,
               (
                   SELECT count(*) FROM claims other
                   WHERE other.customer_id = c.customer_id
                     AND other.id <> c.id
                     AND other.incident_date BETWEEN c.incident_date - %(lookback)s::int
                                                 AND c.incident_date
               ) AS previous_claims_last_year
        FROM claims c
        JOIN policies p ON p.id = c.policy_id
        WHERE c.id = %(claim_id)s
        """,
        {"claim_id": claim_id, "lookback": FREQUENT_CLAIMS_LOOKBACK_DAYS},
    ).fetchone()
    if row is None:
        raise ValueError(f"Claim {claim_id} does not exist.")

    facts = ClaimFacts(
        incident_date=row["incident_date"],
        reported_date=row["reported_date"],
        estimated_amount=row["estimated_amount"],
        policy_start=row["start_date"],
        policy_end=row["end_date"],
        coverage_limit=row["coverage_limit"],
        is_renewal=row["is_renewal"],
        previous_claims_last_year=row["previous_claims_last_year"],
    )
    return facts, row["policy_number"]


def check_fraud_signals(claim_id: int, *, conn: psycopg.Connection | None = None) -> dict:
    """Apply the deterministic fraud rules to a claim and return the signals that fired.

    An empty `signals` list means no rule fired, not that the claim is legitimate.
    """
    with use_connection(conn) as c:
        facts, policy_number = load_facts(claim_id, c)

    return {
        "claim_id": claim_id,
        "policy_number": policy_number,
        "rules_checked": [rule.__name__.upper() for rule in RULES],
        "signals": [asdict(signal) for signal in evaluate(facts)],
    }

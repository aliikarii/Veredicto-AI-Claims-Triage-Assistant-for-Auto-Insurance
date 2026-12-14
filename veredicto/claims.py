"""Claim queue and the analyst's decision. The only code that changes a claim's status."""

import psycopg

from veredicto.db import use_connection

OPEN_STATUSES = ("pending", "in_review")
DECISIONS = {"approve": "approved", "reject": "rejected", "review": "in_review"}


def list_open_claims(*, conn: psycopg.Connection | None = None) -> list[dict]:
    """Claims waiting for an analyst, oldest report first."""
    with use_connection(conn) as c:
        return c.execute(
            """
            SELECT c.id, c.reported_date, c.estimated_amount, c.status, c.description,
                   cu.full_name AS customer_name
            FROM claims c
            JOIN customers cu ON cu.id = c.customer_id
            WHERE c.status = ANY(%s)
            ORDER BY c.reported_date, c.id
            """,
            (list(OPEN_STATUSES),),
        ).fetchall()


def get_open_claim(claim_id: int, *, conn: psycopg.Connection | None = None) -> dict:
    """One claim that is still open, with the policy number it was filed under."""
    with use_connection(conn) as c:
        claim = c.execute(
            """
            SELECT c.id, c.customer_id, c.incident_date, c.reported_date, c.description,
                   c.estimated_amount, c.status, p.policy_number
            FROM claims c
            JOIN policies p ON p.id = c.policy_id
            WHERE c.id = %s
            """,
            (claim_id,),
        ).fetchone()
    if claim is None:
        raise ValueError(f"Claim {claim_id} does not exist.")
    if claim["status"] not in OPEN_STATUSES:
        raise ValueError(f"Claim {claim_id} is already {claim['status']}.")
    return claim


def record_decision(
    claim_id: int,
    decision: str,
    analyst: str,
    ai_recommendation: str,
    ai_reasoning: str,
    *,
    approved_draft_id: int | None = None,
    conn: psycopg.Connection | None = None,
) -> str:
    """Store the analyst's decision next to the AI recommendation. Returns the new status.

    approved_draft_id marks that draft as approved by a human for sending to the customer.
    """
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {list(DECISIONS)}.")
    if not analyst.strip():
        raise ValueError("analyst must not be empty.")
    status = DECISIONS[decision]

    with use_connection(conn) as c:
        updated = c.execute(
            """
            UPDATE claims
            SET status = %s, ai_recommendation = %s, ai_reasoning = %s,
                reviewed_by = %s, reviewed_at = now()
            WHERE id = %s AND status = ANY(%s)
            RETURNING id
            """,
            (status, ai_recommendation, ai_reasoning, analyst, claim_id, list(OPEN_STATUSES)),
        ).fetchone()
        if updated is None:
            raise ValueError(f"Claim {claim_id} does not exist or is already closed.")

        if approved_draft_id is not None:
            draft = c.execute(
                "UPDATE claim_drafts SET approved_by_human = TRUE "
                "WHERE id = %s AND claim_id = %s RETURNING id",
                (approved_draft_id, claim_id),
            ).fetchone()
            if draft is None:
                raise ValueError(f"Draft {approved_draft_id} does not belong to claim {claim_id}.")

    return status

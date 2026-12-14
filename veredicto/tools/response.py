"""Tool: draft_response. Writes only a draft (approved_by_human = false), never a decision."""

import re

import psycopg

from veredicto.db import to_jsonable, use_connection

RECOMMENDATIONS = ("fast_track", "needs_review", "possible_fraud")
DRAFTABLE_STATUSES = ("pending", "in_review")
MAX_REASONING_CHARS = 1_000
FORBIDDEN_WORDS = re.compile(r"\b(fraud\w*|suspicious|suspect\w*)\b", re.IGNORECASE)

NEXT_STEPS = {
    "fast_track": (
        "Your claim has all the information we need, so we have prioritized it. "
        "An analyst will confirm the outcome shortly."
    ),
    "needs_review": (
        "An analyst will review your claim and may contact you if we need more information."
    ),
    "possible_fraud": (
        "An analyst will review your claim and may contact you if we need more information."
    ),
}


def render_draft(customer_name: str, claim_id: int, recommendation: str, reasoning: str) -> str:
    """Build the customer-facing draft. Raises ValueError if the inputs break the rules.

    The customer never learns about fraud signals: possible_fraud uses the same wording as
    needs_review, and the reasoning may not mention fraud or suspicion.
    """
    if recommendation not in RECOMMENDATIONS:
        raise ValueError(f"recommendation must be one of {RECOMMENDATIONS}.")
    reasoning = reasoning.strip()
    if not reasoning:
        raise ValueError("reasoning must not be empty.")
    if len(reasoning) > MAX_REASONING_CHARS:
        raise ValueError(f"reasoning must be at most {MAX_REASONING_CHARS} characters.")
    if FORBIDDEN_WORDS.search(reasoning):
        raise ValueError(
            "reasoning is sent to the customer and must not mention fraud or suspicion. "
            "Rewrite it in neutral terms."
        )

    return (
        f"Dear {customer_name},\n\n"
        f"Thank you for reporting claim #{claim_id}. {reasoning}\n\n"
        f"{NEXT_STEPS[recommendation]} This message is not a final decision on your claim.\n\n"
        "Kind regards,\n"
        "Claims Team"
    )


def draft_response(
    claim_id: int,
    recommendation: str,
    reasoning: str,
    *,
    conn: psycopg.Connection | None = None,
) -> dict:
    """Save a draft reply to the customer for an analyst to review.

    `reasoning` is a short, plain-language explanation addressed to the customer. The draft
    is stored with approved_by_human = false; the claim status is never changed here.
    """
    with use_connection(conn) as c:
        claim = c.execute(
            """
            SELECT c.id, c.status, cu.full_name
            FROM claims c
            JOIN customers cu ON cu.id = c.customer_id
            WHERE c.id = %s
            """,
            (claim_id,),
        ).fetchone()
        if claim is None:
            raise ValueError(f"Claim {claim_id} does not exist.")
        if claim["status"] not in DRAFTABLE_STATUSES:
            raise ValueError(f"Claim {claim_id} is already {claim['status']}; no draft needed.")

        text = render_draft(claim["full_name"], claim_id, recommendation, reasoning)
        draft = c.execute(
            """
            INSERT INTO claim_drafts (claim_id, draft_text, approved_by_human)
            VALUES (%s, %s, FALSE)
            RETURNING id, claim_id, draft_text, created_at, approved_by_human
            """,
            (claim_id, text),
        ).fetchone()

    return to_jsonable(draft)

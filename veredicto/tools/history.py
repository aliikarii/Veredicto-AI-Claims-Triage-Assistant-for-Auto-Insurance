"""Tool: get_claim_history. Read-only."""

import psycopg

from veredicto.db import to_jsonable, use_connection

MAX_CLAIMS = 20


def get_claim_history(customer_id: int, *, conn: psycopg.Connection | None = None) -> dict:
    """Return the customer's claims, most recent incident first (at most 20).

    Includes claims of every status, the pending one being triaged among them.
    """
    with use_connection(conn) as c:
        customer = c.execute("SELECT id FROM customers WHERE id = %s", (customer_id,)).fetchone()
        if customer is None:
            raise ValueError(f"Customer {customer_id} does not exist.")

        claims = c.execute(
            """
            SELECT id, policy_id, incident_date, reported_date, estimated_amount, status,
                   description
            FROM claims
            WHERE customer_id = %s
            ORDER BY incident_date DESC, id DESC
            LIMIT %s
            """,
            (customer_id, MAX_CLAIMS),
        ).fetchall()

    return to_jsonable({"customer_id": customer_id, "claim_count": len(claims), "claims": claims})

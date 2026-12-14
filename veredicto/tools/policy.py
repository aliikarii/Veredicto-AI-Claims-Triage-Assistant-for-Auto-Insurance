"""Tool: get_policy. Read-only."""

import psycopg

from veredicto.db import to_jsonable, use_connection


def get_policy(customer_id: int, *, conn: psycopg.Connection | None = None) -> dict:
    """Return the customer's current policy: dates, status, coverages, deductible and vehicle.

    The current policy is the one with the latest start date; its `status` says whether it
    is still active. `policy` is None when the customer has no policy at all.
    """
    with use_connection(conn) as c:
        customer = c.execute(
            "SELECT id, full_name FROM customers WHERE id = %s", (customer_id,)
        ).fetchone()
        if customer is None:
            raise ValueError(f"Customer {customer_id} does not exist.")

        policy = c.execute(
            """
            SELECT p.id, p.policy_number, p.start_date, p.end_date, p.status,
                   p.coverage_collision, p.coverage_theft, p.coverage_third_party,
                   p.deductible, p.coverage_limit,
                   v.make AS vehicle_make, v.model AS vehicle_model,
                   v.year AS vehicle_year, v.plate AS vehicle_plate
            FROM policies p
            LEFT JOIN vehicles v ON v.policy_id = p.id
            WHERE p.customer_id = %s
            ORDER BY p.start_date DESC
            LIMIT 1
            """,
            (customer_id,),
        ).fetchone()

    return to_jsonable(
        {"customer_id": customer["id"], "customer_name": customer["full_name"], "policy": policy}
    )

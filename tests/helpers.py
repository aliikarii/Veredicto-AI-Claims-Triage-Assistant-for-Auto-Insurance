"""Insert minimal test rows inside the caller's transaction."""

from datetime import date

TODAY = date.today()
MISSING_ID = 999_999_999


def insert_customer(conn, name: str = "Test Customer") -> int:
    return conn.execute(
        "INSERT INTO customers (full_name, email) VALUES (%s, %s) RETURNING id",
        (name, f"{name.lower().replace(' ', '.')}.{TODAY}@test.example.com"),
    ).fetchone()["id"]


def insert_policy(
    conn,
    customer_id: int,
    number: str,
    start: date,
    end: date,
    status: str = "active",
    theft: bool = True,
) -> int:
    policy_id = conn.execute(
        """
        INSERT INTO policies (customer_id, policy_number, start_date, end_date, status,
                              coverage_collision, coverage_theft, coverage_third_party,
                              deductible, coverage_limit)
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, TRUE, 500, 10000)
        RETURNING id
        """,
        (customer_id, number, start, end, status, theft),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO vehicles (policy_id, make, model, year, plate) "
        "VALUES (%s, 'Toyota', 'Corolla', 2020, 'TEST-001')",
        (policy_id,),
    )
    return policy_id


def insert_claim(
    conn,
    customer_id: int,
    policy_id: int,
    incident: date,
    reported: date,
    amount: float = 2000,
    status: str = "pending",
) -> int:
    return conn.execute(
        """
        INSERT INTO claims (customer_id, policy_id, incident_date, reported_date,
                            description, estimated_amount, status)
        VALUES (%s, %s, %s, %s, 'Rear-ended at a stop light.', %s, %s)
        RETURNING id
        """,
        (customer_id, policy_id, incident, reported, amount, status),
    ).fetchone()["id"]

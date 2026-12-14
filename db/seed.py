"""Fill the database with 100% invented data.

Usage:  python db/seed.py

Wipes every table and regenerates the same data on each run (fixed random seed),
with dates relative to today so the policies and claims always look current.
"""

import random
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from faker import Faker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from veredicto.db import get_connection  # noqa: E402

SEED = 42
TODAY = date.today()
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

N_CUSTOMERS = 200
N_HISTORICAL_CLAIMS = 400
N_FREQUENT_CLAIMERS = 12

COVERAGE_LIMITS = [10_000, 15_000, 20_000, 30_000, 50_000]
DEDUCTIBLES = [250, 500, 750, 1_000]
ANALYSTS = ["analyst-01", "analyst-02", "analyst-03", "analyst-04"]

VEHICLES = {
    "Toyota": ["Corolla", "Camry", "RAV4", "Yaris"],
    "Honda": ["Civic", "Accord", "CR-V", "Fit"],
    "Ford": ["Focus", "Escape", "F-150", "Fiesta"],
    "Nissan": ["Sentra", "Versa", "Rogue", "Altima"],
    "Hyundai": ["Elantra", "Tucson", "Accent", "Kona"],
    "Kia": ["Rio", "Sportage", "Soul", "Forte"],
    "Chevrolet": ["Spark", "Malibu", "Equinox", "Onix"],
    "Volkswagen": ["Jetta", "Golf", "Tiguan", "Polo"],
}

DESCRIPTIONS = {
    "collision": [
        "I was driving on {street} around {time} when another car ran a red light and hit the "
        "{side} side of my {vehicle}. {damage} {injury}",
        "My {vehicle} was rear-ended while I was stopped at a light on {street} at {time}. "
        "{damage} {injury}",
        "Lost control of my {vehicle} on a wet curve near {city} and hit the guardrail. "
        "{damage} {injury}",
        "While parking at a mall in {city} I hit a concrete column with my {vehicle}. "
        "{damage} {injury}",
    ],
    "theft": [
        "My {vehicle} was stolen overnight from the street in front of my house on {street}. "
        "I filed a police report the next morning. The car has not been recovered.",
        "Someone broke the {side} window of my {vehicle} at a parking lot in {city} around "
        "{time} and took the stereo and a laptop bag.",
        "I left my {vehicle} at a shopping center parking lot in {city} and when I came back "
        "it was gone. Police report filed.",
    ],
    "third_party": [
        "I backed out of a parking spot on {street} and hit a parked car, damaging its rear "
        "bumper. I left my contact details with the owner. {injury}",
        "While changing lanes on {street} at {time} I scraped the side of another vehicle. "
        "The other driver has a damage estimate. {injury}",
        "I braked too late at a stop sign in {city} and hit the car in front of me. Its trunk "
        "and bumper are damaged. {injury}",
    ],
    "other": [
        "A tree branch fell on my {vehicle} during a storm while it was parked on {street}. "
        "{damage}",
        "Hail damaged the roof and windshield of my {vehicle} while it was parked in {city}.",
        "Heavy rain flooded {street} and water got into the engine of my {vehicle}. "
        "It won't start.",
    ],
}

AMBIGUOUS_DESCRIPTIONS = [
    "Found the car damaged this morning. Not sure what happened.",
    "There was an incident with my car last week near {city}. Please call me.",
    "My {vehicle} has damage on the {side} side. I think someone hit it but I'm not sure "
    "when or where.",
]

DAMAGES = [
    "The front bumper and the headlight are broken.",
    "The door is dented and the mirror is gone.",
    "The rear bumper and the trunk lid are damaged.",
    "The hood is dented and the windshield is cracked.",
    "The fender and the wheel are damaged.",
]

INJURIES = [
    "Nobody was hurt.",
    "Nobody was hurt.",
    "Nobody was injured.",
    "My passenger had a minor neck injury and was checked at a clinic.",
    "I went to the hospital with back pain but was released the same day.",
    "",
]

TIMES = ["6 am", "7:30 am", "noon", "6 pm", "11 pm"]
SIDES = ["left", "right"]

AMOUNT_RANGES = {
    "collision": (800, 9_000),
    "theft": (400, 18_000),
    "third_party": (500, 6_000),
    "other": (300, 5_000),
}


@dataclass
class Policy:
    id: int
    customer_id: int
    start_date: date
    end_date: date
    status: str
    coverage_collision: bool
    coverage_theft: bool
    coverage_third_party: bool
    coverage_limit: int
    vehicle: str = ""

    def covers(self, incident_type: str) -> bool:
        return {
            "collision": self.coverage_collision,
            "theft": self.coverage_theft,
            "third_party": self.coverage_third_party,
        }.get(incident_type, False)


def random_date(rng: random.Random, start: date, end: date) -> date:
    """Uniform random date in [start, end]."""
    return start + timedelta(days=rng.randint(0, max((end - start).days, 0)))


def money(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))


def describe(rng: random.Random, fake: Faker, incident_type: str, vehicle: str) -> str:
    template = rng.choice(DESCRIPTIONS[incident_type])
    return fill(rng, fake, template, vehicle)


def fill(rng: random.Random, fake: Faker, template: str, vehicle: str) -> str:
    text = template.format(
        street=fake.street_name(),
        city=fake.city(),
        time=rng.choice(TIMES),
        side=rng.choice(SIDES),
        vehicle=vehicle,
        damage=rng.choice(DAMAGES),
        injury=rng.choice(INJURIES),
    )
    return " ".join(text.split())


def apply_schema(conn) -> None:
    conn.execute(SCHEMA_PATH.read_text())


def reset_tables(conn) -> None:
    conn.execute(
        "TRUNCATE llm_usage, claim_drafts, claims, vehicles, policies, customers "
        "RESTART IDENTITY CASCADE"
    )


def insert_customers(conn, fake: Faker, rng: random.Random) -> list[int]:
    ids = []
    for i in range(N_CUSTOMERS):
        name = fake.name()
        handle = name.lower().replace(" ", ".").replace("'", "")
        email = f"{handle}.{i}@example.com"
        created = datetime.combine(
            random_date(rng, TODAY - timedelta(days=6 * 365), TODAY - timedelta(days=400)),
            time(9, 0),
            tzinfo=UTC,
        )
        row = conn.execute(
            "INSERT INTO customers (full_name, email, created_at) VALUES (%s, %s, %s) RETURNING id",
            (name, email, created),
        ).fetchone()
        ids.append(row["id"])
    return ids


def current_policy_dates(rng: random.Random) -> tuple[date, date, str]:
    """Pick dates and status for a customer's most recent policy."""
    roll = rng.random()
    if roll < 0.08:
        start = TODAY - timedelta(days=rng.randint(10, 45))
        return start, start + timedelta(days=365), "active"
    if roll < 0.75:
        start = TODAY - timedelta(days=rng.randint(46, 360))
        return start, start + timedelta(days=365), "active"
    if roll < 0.90:
        start = TODAY - timedelta(days=rng.randint(400, 900))
        return start, start + timedelta(days=365), "expired"
    start = TODAY - timedelta(days=rng.randint(120, 600))
    cancelled_on = start + timedelta(days=rng.randint(30, 300))
    return start, min(cancelled_on, TODAY - timedelta(days=60)), "cancelled"


def insert_policy(
    conn, rng: random.Random, customer_id: int, start: date, end: date, status: str
) -> Policy:
    number = f"VRD-{start.year}-{rng.randint(0, 999_999):06d}"
    policy = Policy(
        id=0,
        customer_id=customer_id,
        start_date=start,
        end_date=end,
        status=status,
        coverage_collision=rng.random() < 0.85,
        coverage_theft=rng.random() < 0.70,
        coverage_third_party=rng.random() < 0.95,
        coverage_limit=rng.choice(COVERAGE_LIMITS),
    )
    row = conn.execute(
        """
        INSERT INTO policies (customer_id, policy_number, start_date, end_date, status,
                              coverage_collision, coverage_theft, coverage_third_party,
                              deductible, coverage_limit)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (policy_number) DO NOTHING
        RETURNING id
        """,
        (
            customer_id,
            number,
            start,
            end,
            status,
            policy.coverage_collision,
            policy.coverage_theft,
            policy.coverage_third_party,
            rng.choice(DEDUCTIBLES),
            policy.coverage_limit,
        ),
    ).fetchone()
    if row is None:
        return insert_policy(conn, rng, customer_id, start, end, status)
    policy.id = row["id"]
    return policy


def insert_policies(conn, rng: random.Random, customer_ids: list[int]) -> list[Policy]:
    """One current policy per customer; about 30% also have the previous year's term."""
    policies = []
    for customer_id in customer_ids:
        start, end, status = current_policy_dates(rng)
        if rng.random() < 0.30:
            previous_start = start - timedelta(days=365)
            policies.append(insert_policy(conn, rng, customer_id, previous_start, start, "expired"))
        policies.append(insert_policy(conn, rng, customer_id, start, end, status))
    return policies


def insert_vehicles(conn, fake: Faker, rng: random.Random, policies: list[Policy]) -> None:
    """One vehicle per policy; a renewal keeps the same vehicle."""
    by_customer: dict[int, tuple[str, str, int, str]] = {}
    for policy in policies:
        if policy.customer_id not in by_customer:
            make = rng.choice(list(VEHICLES))
            by_customer[policy.customer_id] = (
                make,
                rng.choice(VEHICLES[make]),
                rng.randint(2010, TODAY.year),
                fake.license_plate(),
            )
        make, model, year, plate = by_customer[policy.customer_id]
        policy.vehicle = f"{year} {make} {model}"
        conn.execute(
            "INSERT INTO vehicles (policy_id, make, model, year, plate) "
            "VALUES (%s, %s, %s, %s, %s)",
            (policy.id, make, model, year, plate),
        )


def amount_for(rng: random.Random, incident_type: str, policy: Policy) -> Decimal:
    """A normal amount: never above 60% of the coverage limit."""
    low, high = AMOUNT_RANGES[incident_type]
    return money(min(rng.uniform(low, high), policy.coverage_limit * 0.6))


def historical_claim(rng: random.Random, fake: Faker, policy: Policy, incident: date) -> dict:
    """A closed claim, already decided by a human analyst before Veredicto existed."""
    incident_type = rng.choices(
        ["collision", "theft", "third_party", "other"], weights=[50, 15, 25, 10]
    )[0]
    roll = rng.random()
    delay = (
        rng.randint(0, 7)
        if roll < 0.85
        else rng.randint(8, 30)
        if roll < 0.95
        else rng.randint(31, 90)
    )
    reported = min(incident + timedelta(days=delay), TODAY)

    amount = amount_for(rng, incident_type, policy)
    if rng.random() < 0.05:
        amount = money(policy.coverage_limit * rng.uniform(0.82, 1.0))

    suspicious = (
        delay > 30
        or not (policy.start_date <= incident <= policy.end_date)
        or not policy.covers(incident_type)
    )
    rejected = rng.random() < (0.7 if suspicious else 0.1)
    reviewed_on = min(reported + timedelta(days=rng.randint(2, 20)), TODAY)
    return {
        "customer_id": policy.customer_id,
        "policy_id": policy.id,
        "incident_date": incident,
        "reported_date": reported,
        "description": describe(rng, fake, incident_type, policy.vehicle),
        "estimated_amount": amount,
        "status": "rejected" if rejected else "approved",
        "reviewed_by": rng.choice(ANALYSTS),
        "reviewed_at": datetime.combine(reviewed_on, time(15, 0), tzinfo=UTC),
    }


def build_historical_claims(
    rng: random.Random, fake: Faker, policies: list[Policy]
) -> tuple[list[dict], set[int]]:
    """Random closed claims, plus a group of customers with 3+ claims in the last year."""
    claims = []
    past_policies = [p for p in policies if p.start_date < TODAY - timedelta(days=30)]

    long_active = [
        p for p in policies if p.status == "active" and p.start_date <= TODAY - timedelta(days=150)
    ]
    frequent = rng.sample(long_active, N_FREQUENT_CLAIMERS)
    for policy in frequent:
        window_start = max(policy.start_date, TODAY - timedelta(days=330))
        for _ in range(rng.randint(3, 4)):
            incident = random_date(rng, window_start, TODAY - timedelta(days=20))
            claims.append(historical_claim(rng, fake, policy, incident))

    while len(claims) < N_HISTORICAL_CLAIMS:
        policy = rng.choice(past_policies)
        if rng.random() < 0.05 and policy.end_date < TODAY - timedelta(days=30):
            incident = random_date(
                rng, policy.end_date + timedelta(days=1), TODAY - timedelta(days=20)
            )
        else:
            incident = random_date(
                rng, policy.start_date, min(policy.end_date, TODAY) - timedelta(days=20)
            )
        claims.append(historical_claim(rng, fake, policy, incident))

    return claims, {p.customer_id for p in frequent}


def pending_claim(
    policy: Policy, incident: date, reported: date, description: str, amount: Decimal
) -> dict:
    return {
        "customer_id": policy.customer_id,
        "policy_id": policy.id,
        "incident_date": incident,
        "reported_date": reported,
        "description": description,
        "estimated_amount": amount,
        "status": "pending",
        "reviewed_by": None,
        "reviewed_at": None,
    }


def claims_last_year(claims: list[dict], customer_id: int) -> int:
    since = TODAY - timedelta(days=365)
    return sum(1 for c in claims if c["customer_id"] == customer_id and c["incident_date"] >= since)


def build_pending_claims(
    rng: random.Random,
    fake: Faker,
    policies: list[Policy],
    history: list[dict],
    frequent_ids: set[int],
) -> list[dict]:
    """Pending claims for the analyst queue, one scenario per group of claims."""
    active = [p for p in policies if p.status == "active"]
    calm = [
        p
        for p in active
        if p.start_date <= TODAY - timedelta(days=90)
        and claims_last_year(history, p.customer_id) < 2
    ]
    policy_counts = Counter(p.customer_id for p in policies)
    brand_new = [
        p
        for p in active
        if p.start_date >= TODAY - timedelta(days=45) and policy_counts[p.customer_id] == 1
    ]
    lapsed = [
        p
        for p in policies
        if p.status in ("expired", "cancelled")
        and p.end_date <= TODAY - timedelta(days=30)
        and p.end_date == max(q.end_date for q in policies if q.customer_id == p.customer_id)
    ]
    frequent = [p for p in active if p.customer_id in frequent_ids]

    def recent_incident(policy: Policy, min_days: int = 2, max_days: int = 20) -> date:
        return random_date(
            rng,
            max(policy.start_date + timedelta(days=31), TODAY - timedelta(days=max_days)),
            TODAY - timedelta(days=min_days),
        )

    def covered_type(policy: Policy) -> str:
        return rng.choice([t for t in ("collision", "third_party") if policy.covers(t)])

    pending = []
    used: set[int] = set()

    def pick(pool: list[Policy], condition=lambda p: True) -> Policy:
        choice = rng.choice([p for p in pool if p.customer_id not in used and condition(p)])
        used.add(choice.customer_id)
        return choice

    for _ in range(16):
        policy = pick(calm, lambda p: p.coverage_collision or p.coverage_third_party)
        incident = recent_incident(policy)
        kind = covered_type(policy)
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=rng.randint(0, 2)),
                describe(rng, fake, kind, policy.vehicle),
                amount_for(rng, kind, policy),
            )
        )

    for _ in range(4):
        policy = pick(brand_new, lambda p: p.coverage_collision)
        incident = random_date(
            rng,
            policy.start_date + timedelta(days=3),
            min(policy.start_date + timedelta(days=25), TODAY),
        )
        pending.append(
            pending_claim(
                policy,
                incident,
                min(incident + timedelta(days=1), TODAY),
                describe(rng, fake, "collision", policy.vehicle),
                amount_for(rng, "collision", policy),
            )
        )

    for _ in range(4):
        policy = pick(
            calm, lambda p: p.coverage_collision and p.start_date <= TODAY - timedelta(days=160)
        )
        incident = TODAY - timedelta(days=rng.randint(45, 120))
        pending.append(
            pending_claim(
                policy,
                incident,
                TODAY - timedelta(days=rng.randint(0, 5)),
                describe(rng, fake, "collision", policy.vehicle),
                amount_for(rng, "collision", policy),
            )
        )

    for _ in range(4):
        policy = pick(calm, lambda p: p.coverage_theft)
        incident = recent_incident(policy)
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=1),
                fill(rng, fake, DESCRIPTIONS["theft"][0], policy.vehicle),
                money(policy.coverage_limit * rng.uniform(0.85, 1.0)),
            )
        )

    for _ in range(3):
        policy = pick(frequent, lambda p: p.coverage_collision)
        incident = recent_incident(policy, max_days=10)
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=1),
                describe(rng, fake, "collision", policy.vehicle),
                amount_for(rng, "collision", policy),
            )
        )

    for _ in range(4):
        policy = pick(lapsed)
        incident = random_date(rng, TODAY - timedelta(days=20), TODAY - timedelta(days=3))
        kind = rng.choice(["collision", "third_party"])
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=1),
                describe(rng, fake, kind, policy.vehicle),
                amount_for(rng, kind, policy),
            )
        )

    for _ in range(3):
        policy = pick(calm, lambda p: not p.coverage_theft)
        incident = recent_incident(policy)
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=1),
                fill(rng, fake, DESCRIPTIONS["theft"][1], policy.vehicle),
                money(rng.uniform(400, 2_000)),
            )
        )

    for template in AMBIGUOUS_DESCRIPTIONS:
        policy = pick(calm)
        incident = recent_incident(policy)
        pending.append(
            pending_claim(
                policy,
                incident,
                incident + timedelta(days=rng.randint(0, 3)),
                fill(rng, fake, template, policy.vehicle),
                money(rng.uniform(500, 4_000)),
            )
        )

    rng.shuffle(pending)
    return pending


def insert_claims(conn, claims: list[dict]) -> None:
    claims = sorted(claims, key=lambda c: (c["status"] == "pending", c["reported_date"]))
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO claims (customer_id, policy_id, incident_date, reported_date,
                                description, estimated_amount, status, reviewed_by,
                                reviewed_at)
            VALUES (%(customer_id)s, %(policy_id)s, %(incident_date)s, %(reported_date)s,
                    %(description)s, %(estimated_amount)s, %(status)s, %(reviewed_by)s,
                    %(reviewed_at)s)
            """,
            claims,
        )


def main() -> None:
    rng = random.Random(SEED)
    Faker.seed(SEED)
    fake = Faker("en_US")

    with get_connection() as conn:
        apply_schema(conn)
        reset_tables(conn)
        customer_ids = insert_customers(conn, fake, rng)
        policies = insert_policies(conn, rng, customer_ids)
        insert_vehicles(conn, fake, rng, policies)
        history, frequent_ids = build_historical_claims(rng, fake, policies)
        pending = build_pending_claims(rng, fake, policies, history, frequent_ids)
        insert_claims(conn, history + pending)

    statuses = Counter(p.status for p in policies)
    claim_statuses = Counter(c["status"] for c in history + pending)
    print(f"Customers: {len(customer_ids)}")
    print(f"Policies:  {len(policies)} {dict(statuses)}")
    print(f"Vehicles:  {len(policies)}")
    print(f"Claims:    {len(history) + len(pending)} {dict(claim_statuses)}")


if __name__ == "__main__":
    main()

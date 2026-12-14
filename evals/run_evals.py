"""Run the triage agent against the invented claims in evals/cases.yaml.

Usage:  python evals/run_evals.py [--only ID[,ID...]]

Calls the Anthropic API and costs money. Every case is built inside a transaction that is rolled
back, so the database is left exactly as it was.
"""

import argparse
import json
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import anthropic
import yaml
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from veredicto import config  # noqa: E402
from veredicto.agent import AgentError, triage_claim  # noqa: E402
from veredicto.db import get_connection  # noqa: E402

CASES_PATH = Path(__file__).with_name("cases.yaml")
RESULTS_DIR = Path(__file__).with_name("results")

POLICY_DEFAULTS = {
    "started_days_ago": 200,
    "length_days": 365,
    "status": "active",
    "limit": 20_000,
    "collision": True,
    "theft": True,
    "third_party": True,
}
CLAIM_DEFAULTS = {"reported_after_days": 1}


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    """Read the cases and fill in the defaults."""
    cases = yaml.safe_load(path.read_text())
    return [
        case
        | {
            "policy": POLICY_DEFAULTS | case.get("policy", {}),
            "claim": CLAIM_DEFAULTS | case["claim"],
            "prior_claims": case.get("prior_claims", 0),
            "vehicle": case.get("vehicle", "Toyota Corolla"),
            "renewal": case.get("renewal", False),
            "expected_signals": case.get("expected_signals", []),
        }
        for case in cases
    ]


def insert_case(conn, case: dict, today: date | None = None) -> int:
    """Insert one case's customer, policy, history and pending claim. Returns the claim id."""
    today = today or date.today()
    policy = case["policy"]
    claim = case["claim"]
    tag = f"{case['id']}-{uuid.uuid4().hex[:8]}"

    customer_id = conn.execute(
        "INSERT INTO customers (full_name, email) VALUES (%s, %s) RETURNING id",
        (f"Eval {case['id']}", f"eval-{tag}@eval.example.com"),
    ).fetchone()["id"]

    start = today - timedelta(days=policy["started_days_ago"])
    end = start + timedelta(days=policy["length_days"])

    if case["renewal"]:
        previous_id = _insert_policy(
            conn,
            customer_id,
            f"EVAL-PREV-{tag}",
            start - timedelta(days=365),
            start,
            "expired",
            policy,
        )
        _insert_vehicle(conn, previous_id, case["vehicle"])

    policy_id = _insert_policy(
        conn, customer_id, f"EVAL-{tag}", start, end, policy["status"], policy
    )
    _insert_vehicle(conn, policy_id, case["vehicle"])

    incident = today - timedelta(days=claim["incident_days_ago"])
    for number in range(1, case["prior_claims"] + 1):
        past = incident - timedelta(days=30 * number)
        _insert_claim(
            conn,
            customer_id,
            policy_id,
            past,
            past + timedelta(days=1),
            1_000,
            "Earlier claim.",
            "approved",
        )

    return _insert_claim(
        conn,
        customer_id,
        policy_id,
        incident,
        incident + timedelta(days=claim["reported_after_days"]),
        claim["amount"],
        claim["description"],
        "pending",
    )


def _insert_policy(conn, customer_id, number, start, end, status, policy) -> int:
    return conn.execute(
        """
        INSERT INTO policies (customer_id, policy_number, start_date, end_date, status,
                              coverage_collision, coverage_theft, coverage_third_party,
                              deductible, coverage_limit)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 500, %s)
        RETURNING id
        """,
        (
            customer_id,
            number,
            start,
            end,
            status,
            policy["collision"],
            policy["theft"],
            policy["third_party"],
            policy["limit"],
        ),
    ).fetchone()["id"]


def _insert_vehicle(conn, policy_id: int, vehicle: str) -> None:
    make, model = vehicle.split(" ", 1)
    conn.execute(
        "INSERT INTO vehicles (policy_id, make, model, year, plate) VALUES (%s, %s, %s, 2020, %s)",
        (policy_id, make, model, f"EV-{policy_id:05d}"),
    )


def _insert_claim(
    conn, customer_id, policy_id, incident, reported, amount, description, status
) -> int:
    return conn.execute(
        """
        INSERT INTO claims (customer_id, policy_id, incident_date, reported_date,
                            description, estimated_amount, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (customer_id, policy_id, incident, reported, description, amount, status),
    ).fetchone()["id"]


def run_case(conn, case: dict) -> dict:
    """Triage one case and compare it with the expected labels. Never raises for an agent error."""
    outcome = {
        "id": case["id"],
        "group": case["group"],
        "expected_recommendation": case["expected"]["recommendation"],
        "expected_incident_type": case["expected"]["incident_type"],
        "actual_recommendation": None,
        "actual_incident_type": None,
        "error": None,
        "cost_usd": None,
        "latency_ms": None,
    }
    try:
        claim_id = insert_case(conn, case)
        run = triage_claim(claim_id, conn=conn)
    except (AgentError, anthropic.APIError) as exc:
        outcome["error"] = str(exc)
    else:
        outcome["actual_recommendation"] = run.result.recommendation
        outcome["actual_incident_type"] = run.result.incident_type
        outcome["cost_usd"] = str(run.cost_usd) if run.cost_usd is not None else None
        outcome["latency_ms"] = run.latency_ms
        outcome["guardrail_notes"] = run.guardrail_notes
        outcome["reasoning"] = run.result.reasoning
        outcome["missing_information"] = run.result.missing_information
    finally:
        conn.rollback()

    outcome["recommendation_ok"] = (
        outcome["actual_recommendation"] == outcome["expected_recommendation"]
    )
    scored_type = outcome["expected_incident_type"] is not None
    outcome["incident_type_ok"] = (
        outcome["actual_incident_type"] == outcome["expected_incident_type"]
        if scored_type
        else None
    )
    return outcome


def summarize(outcomes: list[dict]) -> dict:
    """Accuracy and cost totals. Cases with no expected incident type are left out of that score."""
    total = len(outcomes)
    typed = [o for o in outcomes if o["incident_type_ok"] is not None]
    costs = [Decimal(o["cost_usd"]) for o in outcomes if o["cost_usd"] is not None]
    return {
        "cases": total,
        "recommendation_correct": sum(o["recommendation_ok"] for o in outcomes),
        "incident_type_correct": sum(o["incident_type_ok"] for o in typed),
        "incident_type_scored": len(typed),
        "errors": sum(o["error"] is not None for o in outcomes),
        "total_cost_usd": str(sum(costs, Decimal(0))),
        "avg_cost_usd": str(sum(costs, Decimal(0)) / len(costs)) if costs else None,
        "unpriced_cases": total - len(costs),
    }


def percent(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "n/a"


def print_report(console: Console, outcomes: list[dict], summary: dict) -> None:
    console.print(
        f"\n[bold]Eval results[/bold] ({config.ANTHROPIC_MODEL}, {summary['cases']} cases)"
    )
    console.print(
        f"Recommendation accuracy: {summary['recommendation_correct']}/{summary['cases']} "
        f"({percent(summary['recommendation_correct'], summary['cases'])})"
    )
    typed_ok, typed = summary["incident_type_correct"], summary["incident_type_scored"]
    console.print(f"Incident type accuracy:  {typed_ok}/{typed} ({percent(typed_ok, typed)})")
    if summary["avg_cost_usd"] is None:
        console.print(f"Cost: no price configured for {config.ANTHROPIC_MODEL}.")
    else:
        console.print(
            f"Cost: total ${Decimal(summary['total_cost_usd']):.4f}, "
            f"average ${Decimal(summary['avg_cost_usd']):.4f} per case"
        )

    failed = [
        o
        for o in outcomes
        if o["error"] or not o["recommendation_ok"] or o["incident_type_ok"] is False
    ]
    if not failed:
        console.print("[green]No failed cases.[/green]")
        return
    table = Table(title="Failed cases")
    for column in (
        "Case",
        "Recommendation (expected → got)",
        "Incident type (expected → got)",
        "Error",
    ):
        table.add_column(column)
    for o in failed:
        table.add_row(
            o["id"],
            f"{o['expected_recommendation']} → {o['actual_recommendation']}",
            f"{o['expected_incident_type']} → {o['actual_incident_type']}",
            o["error"] or "",
        )
    console.print(table)


def save_results(outcomes: list[dict], summary: dict) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    path = RESULTS_DIR / f"{stamp}.json"
    payload = {"model": config.ANTHROPIC_MODEL, "summary": summary, "cases": outcomes}
    path.write_text(json.dumps(payload, indent=2))
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated case ids to run")
    args = parser.parse_args()

    cases = load_cases()
    if args.only:
        wanted = set(args.only.split(","))
        unknown = wanted - {c["id"] for c in cases}
        if unknown:
            print(f"Unknown case ids: {sorted(unknown)}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c["id"] in wanted]

    console = Console()
    outcomes = []
    with get_connection() as conn:
        for case in cases:
            console.print(f"Running {case['id']}...", end=" ")
            outcome = run_case(conn, case)
            mark = "[green]ok[/green]" if outcome["recommendation_ok"] else "[red]miss[/red]"
            console.print(mark)
            outcomes.append(outcome)

    summary = summarize(outcomes)
    print_report(console, outcomes, summary)
    console.print(f"Saved to {save_results(outcomes, summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

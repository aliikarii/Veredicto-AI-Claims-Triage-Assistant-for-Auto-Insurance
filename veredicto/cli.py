"""Terminal interface for the claims analyst.

veredicto queue             list the claims waiting for an analyst
veredicto triage [ID]       run the agent on a claim and record the analyst's decision
veredicto stats             show cost and latency per model
"""

import argparse
import getpass
import os
import sys

import anthropic
import psycopg
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table

from veredicto.agent import AgentError, TriageRun, triage_claim
from veredicto.claims import list_open_claims, record_decision
from veredicto.usage_log import usage_stats

console = Console()

NO_CREDENTIALS = (
    "No valid Anthropic credentials. Set ANTHROPIC_API_KEY in .env or run `ant auth login`."
)
RECOMMENDATION_STYLES = {
    "fast_track": "bold green",
    "needs_review": "bold yellow",
    "possible_fraud": "bold red",
}


def show_queue() -> list[dict]:
    claims = list_open_claims()
    table = Table(title=f"Open claims ({len(claims)})")
    table.add_column("ID", justify="right")
    table.add_column("Reported")
    table.add_column("Customer")
    table.add_column("Amount", justify="right")
    table.add_column("Status")
    table.add_column("Description", overflow="ellipsis", max_width=60, no_wrap=True)
    for claim in claims:
        table.add_row(
            str(claim["id"]),
            str(claim["reported_date"]),
            claim["customer_name"],
            f"{claim['estimated_amount']:,.2f}",
            claim["status"],
            claim["description"],
        )
    console.print(table)
    return claims


def show_run(run: TriageRun) -> None:
    result = run.result
    style = RECOMMENDATION_STYLES[result.recommendation]

    facts = Table.grid(padding=(0, 2))
    facts.add_row("Recommendation", f"[{style}]{result.recommendation}[/]")
    facts.add_row("Incident type", result.incident_type)
    facts.add_row("Covered", "yes" if result.covered else "[bold]no[/]")
    facts.add_row("Injuries", result.injuries)
    facts.add_row("Damages", result.damages)
    console.print(Panel(facts, title=f"Claim {run.claim_id}", border_style=style))

    signals = run.fraud_check["signals"]
    if signals:
        for signal in signals:
            console.print(f"[red]⚑ {signal['code']}[/]  {signal['explanation']}")
    else:
        console.print("[green]No fraud rule fired.[/]")

    if result.missing_information:
        console.print("\n[bold]Missing information[/]")
        for item in result.missing_information:
            console.print(f"  • {item}")

    console.print(f"\n[bold]Reasoning[/]\n{result.reasoning}")
    for note in run.guardrail_notes:
        console.print(f"[magenta]Guardrail:[/] {note}")

    console.print(Panel(result.draft_response, title=f"Draft reply #{run.draft_id} (not sent)"))
    cost = f"${run.cost_usd:.4f}" if run.cost_usd is not None else "cost unknown"
    console.print(
        f"[dim]{run.model} · {run.input_tokens:,} input tokens ({run.cache_read_tokens:,} "
        f"cached) · {run.output_tokens:,} output · {run.tool_calls} tool calls · "
        f"{run.latency_ms / 1000:.1f} s · {cost}[/]"
    )


def ask_decision(run: TriageRun, analyst: str) -> None:
    decision = Prompt.ask(
        "\nYour decision", choices=["approve", "reject", "review", "skip"], default="review"
    )
    if decision == "skip":
        console.print("Nothing was recorded. The claim stays open.")
        return
    if decision == "approve" and run.fraud_check["signals"]:
        if not Confirm.ask("Fraud rules fired on this claim. Approve anyway?", default=False):
            console.print("Nothing was recorded. The claim stays open.")
            return

    approve_draft = Confirm.ask("Approve the draft reply for sending?", default=False)
    status = record_decision(
        run.claim_id,
        decision,
        analyst,
        run.result.recommendation,
        run.result.reasoning,
        approved_draft_id=run.draft_id if approve_draft else None,
    )
    console.print(f"[bold]Claim {run.claim_id} is now {status}[/], reviewed by {analyst}.")


def show_stats() -> int:
    try:
        rows = usage_stats()
    except psycopg.errors.UndefinedTable:
        console.print("[red]The llm_usage table is missing. Apply db/schema.sql first.[/]")
        return 1
    if not rows:
        console.print("No runs logged yet. Run `veredicto triage` first.")
        return 0

    table = Table(title="Usage by model")
    for name in ("Model", "Runs", "Failed", "Cost / claim", "Cost / run", "Total cost"):
        table.add_column(name, justify="left" if name == "Model" else "right")
    for name in ("Avg latency", "p95 latency", "Avg in / out tokens", "Tool calls", "Cache hits"):
        table.add_column(name, justify="right")
    for row in rows:
        table.add_row(
            row["model"],
            str(row["runs"]),
            str(row["failed_runs"]),
            money(row["cost_per_claim"]),
            money(row["avg_cost_per_run"]),
            money(row["total_cost"]),
            f"{row['avg_latency_ms'] / 1000:.1f} s",
            f"{row['p95_latency_ms'] / 1000:.1f} s",
            f"{row['avg_input_tokens']:,.0f} / {row['avg_output_tokens']:,.0f}",
            f"{row['avg_tool_calls']:.1f}",
            f"{(row['cache_hit_ratio'] or 0):.0%}",
        )
    console.print(table)
    if any(row["unpriced_runs"] for row in rows):
        console.print("[yellow]Some runs have no price in config.PRICES_PER_MILLION.[/]")
    return 0


def money(value) -> str:
    return f"${value:.4f}" if value is not None else "n/a"


def triage(claim_id: int | None, analyst: str) -> int:
    if claim_id is None:
        if not show_queue():
            return 0
        claim_id = IntPrompt.ask("Claim ID to triage")

    try:
        with console.status(f"Analyzing claim {claim_id}..."):
            run = triage_claim(claim_id)
    except (ValueError, AgentError) as exc:
        console.print(f"[red]{exc}[/]")
        return 1
    except anthropic.AuthenticationError:
        console.print(f"[red]{NO_CREDENTIALS}[/]")
        return 1
    except TypeError as exc:
        # The SDK raises a bare TypeError when it finds no credentials at all.
        if "authentication method" not in str(exc):
            raise
        console.print(f"[red]{NO_CREDENTIALS}[/]")
        return 1
    except anthropic.APIError as exc:
        console.print(f"[red]Anthropic API error: {exc}[/]")
        return 1

    show_run(run)
    ask_decision(run, analyst)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="veredicto", description="AI claims triage assistant.")
    parser.add_argument(
        "--analyst",
        default=os.getenv("VEREDICTO_ANALYST") or getpass.getuser(),
        help="Name recorded as reviewed_by (default: $VEREDICTO_ANALYST or your user).",
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("queue", help="List the claims waiting for an analyst.")
    commands.add_parser("stats", help="Show cost and latency per model.")
    triage_parser = commands.add_parser("triage", help="Triage one claim.")
    triage_parser.add_argument("claim_id", type=int, nargs="?")

    args = parser.parse_args(argv)
    if args.command == "queue":
        show_queue()
        return 0
    if args.command == "stats":
        return show_stats()
    return triage(getattr(args, "claim_id", None), args.analyst)


if __name__ == "__main__":
    sys.exit(main())

"""Streamlit view for the claims analyst. Same functions as the CLI, no extra logic.

Run it with:  streamlit run ui/app.py
"""

import getpass
import os

import anthropic
import pandas as pd
import streamlit as st

from veredicto.agent import AgentError, TriageRun, triage_claim
from veredicto.claims import list_open_claims, record_decision
from veredicto.usage_log import usage_stats

BADGE_COLORS = {"fast_track": "green", "needs_review": "orange", "possible_fraud": "red"}
NO_CREDENTIALS = (
    "No valid Anthropic credentials. Set ANTHROPIC_API_KEY in .env or run `ant auth login`."
)
DECISIONS = {"approve": "Approve", "reject": "Reject", "review": "Send to review"}

st.set_page_config(page_title="Veredicto", page_icon="🛡️", layout="wide")


def analyze(claim_id: int) -> TriageRun | None:
    """Run the agent; show the error and return None if it cannot finish."""
    try:
        with st.spinner(f"Analyzing claim {claim_id}..."):
            return triage_claim(claim_id)
    except (ValueError, AgentError) as exc:
        st.error(str(exc))
    except anthropic.AuthenticationError:
        st.error(NO_CREDENTIALS)
    except TypeError as exc:
        if "authentication method" not in str(exc):
            raise
        st.error(NO_CREDENTIALS)
    except anthropic.APIError as exc:
        st.error(f"Anthropic API error: {exc}")
    return None


def show_run(run: TriageRun) -> None:
    result = run.result
    st.badge(result.recommendation, color=BADGE_COLORS[result.recommendation])

    columns = st.columns(4)
    columns[0].metric("Incident type", result.incident_type)
    columns[1].metric("Covered", "yes" if result.covered else "no")
    columns[2].metric("Injuries", result.injuries)
    columns[3].metric("Damages", result.damages)

    signals = run.fraud_check["signals"]
    if signals:
        for signal in signals:
            st.error(f"**{signal['code']}**: {signal['explanation']}", icon="🚩")
    else:
        st.success("No fraud rule fired. That does not mean the claim is legitimate.")

    st.markdown(f"**Reasoning**\n\n{result.reasoning}")
    if result.missing_information:
        st.markdown(
            "**Missing information**\n\n" + "\n".join(f"- {i}" for i in result.missing_information)
        )
    for note in run.guardrail_notes:
        st.warning(f"Guardrail: {note}")

    st.markdown(f"**Draft reply #{run.draft_id}** (not sent)")
    st.text(result.draft_response)
    cost = f"${run.cost_usd:.4f}" if run.cost_usd is not None else "cost unknown"
    st.caption(
        f"{run.model} · {run.input_tokens:,} input tokens · {run.output_tokens:,} output · "
        f"{run.tool_calls} tool calls · {run.latency_ms / 1000:.1f} s · {cost}"
    )


def decide(run: TriageRun, analyst: str) -> None:
    """The analyst's decision. Nothing is recorded until one of the buttons is pressed."""
    st.subheader("Your decision")
    signals = run.fraud_check["signals"]
    confirmed = True
    if signals:
        confirmed = st.checkbox("I reviewed the fraud signals and I can approve despite them")
    approve_draft = st.checkbox("Approve the draft reply for sending")

    buttons = st.columns(len(DECISIONS))
    for column, (decision, label) in zip(buttons, DECISIONS.items(), strict=True):
        blocked = decision == "approve" and not confirmed
        if column.button(label, key=f"{decision}-{run.claim_id}", disabled=blocked):
            status = record_decision(
                run.claim_id,
                decision,
                analyst,
                run.result.recommendation,
                run.result.reasoning,
                approved_draft_id=run.draft_id if approve_draft else None,
            )
            del st.session_state.runs[run.claim_id]
            st.session_state.flash = f"Claim {run.claim_id} is now {status}, reviewed by {analyst}."
            st.rerun()


def show_sidebar() -> str:
    with st.sidebar:
        st.title("🛡️ Veredicto")
        st.caption("The agent recommends. The analyst decides.")
        analyst = st.text_input("Analyst", os.getenv("VEREDICTO_ANALYST") or getpass.getuser())
        rows = usage_stats()
        if rows:
            runs = sum(row["runs"] for row in rows)
            total = sum(row["total_cost"] or 0 for row in rows)
            avg_latency = sum(row["avg_latency_ms"] * row["runs"] for row in rows) / runs
            st.metric("Runs logged", runs)
            st.metric("Average cost per run", f"${total / runs:.4f}")
            st.metric("Average latency", f"{avg_latency / 1000:.1f} s")
    return analyst


def main() -> None:
    st.session_state.setdefault("runs", {})
    analyst = show_sidebar()
    if flash := st.session_state.pop("flash", None):
        st.success(flash)

    claims = list_open_claims()
    left, right = st.columns([2, 3], gap="large")

    with left:
        st.subheader(f"Open claims ({len(claims)})")
        table = pd.DataFrame(
            {
                "ID": [c["id"] for c in claims],
                "Customer": [c["customer_name"] for c in claims],
                "Amount": [float(c["estimated_amount"]) for c in claims],
                "Reported": [str(c["reported_date"]) for c in claims],
                "Status": [c["status"] for c in claims],
            }
        )
        selection = st.dataframe(
            table, hide_index=True, on_select="rerun", selection_mode="single-row", height=500
        )

    with right:
        rows = selection.selection.rows
        if not rows:
            st.info("Select a claim on the left.")
            return
        claim = claims[rows[0]]
        st.subheader(f"Claim {claim['id']} · {claim['customer_name']}")
        st.caption(f"Reported {claim['reported_date']} · amount {claim['estimated_amount']:,.2f}")
        st.write(claim["description"])

        if st.button("Analyze", type="primary", key=f"analyze-{claim['id']}"):
            if run := analyze(claim["id"]):
                st.session_state.runs[claim["id"]] = run

        if run := st.session_state.runs.get(claim["id"]):
            show_run(run)
            decide(run, analyst)


main()

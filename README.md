# Veredicto: AI Claims Triage Assistant for Auto Insurance

An AI agent that helps a claims analyst triage auto insurance claims. It reads the customer's description, checks the policy, runs deterministic fraud rules, recommends `fast_track`, `needs_review` or `possible_fraud`, and drafts a reply. **It never approves or rejects a claim**: a human analyst confirms every decision.

## The problem

An analyst opening a claim has to read free text, look up the policy and the customer's history, check for red flags and write to the customer, for every claim in the queue. Most of that is routine and some of it is easy to miss under time pressure. Veredicto prepares that work in about 8 seconds and roughly two cents per claim, and the analyst keeps the decision.

## Demo

<!-- TODO: add a GIF or video of the Streamlit view (`streamlit run ui/app.py`) here. -->

## Architecture

```mermaid
flowchart LR
    A[Analyst] -->|terminal or browser| CLI[CLI / Streamlit]
    CLI --> AG[Agent loop<br/>Claude tool calling]
    AG --> T1[get_policy]
    AG --> T2[get_claim_history]
    AG --> T3[check_fraud_signals<br/>deterministic rules]
    AG --> T4[draft_response]
    T1 & T2 & T3 & T4 --> DB[(PostgreSQL)]
    AG --> G[Guardrails in code]
    G --> CLI
    CLI -->|approve / reject / review| DB
    MCP[MCP server] --> T1 & T2 & T3 & T4
    AG --> U[(llm_usage:<br/>tokens, cost, latency)]
```

The four tools live in `veredicto/tools/` and are shared by the agent and the MCP server. No tool changes a claim's status; only the CLI does, after the analyst confirms.

## Run it

You need Python 3.11+, Docker, and an Anthropic API key (or `ant auth login`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ui]"
cp .env.example .env            # then set ANTHROPIC_API_KEY
docker compose up -d            # PostgreSQL 16, schema applied on first start
python db/seed.py               # 200 customers, 400 historical claims, pending claims; all invented
```

```bash
veredicto queue                 # claims waiting for an analyst
veredicto triage 401            # run the agent on one claim, then approve, reject or send to review
veredicto stats                 # average cost and latency per model
streamlit run ui/app.py         # the same flow in the browser
pytest                          # unit tests, no API calls
```

### Use the tools from Claude Code or Claude Desktop

`mcp_server.py` exposes the same four tools over MCP (stdio).

```bash
claude mcp add veredicto -- /absolute/path/to/.venv/bin/python /absolute/path/to/mcp_server.py
```

For Claude Desktop, add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "veredicto": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["/absolute/path/to/mcp_server.py"]
    }
  }
}
```

## Evals

`python evals/run_evals.py` runs the agent against 20 invented claims in `evals/cases.yaml`: clear cases, one signal, several signals, uncovered incidents, expired and cancelled policies, vague descriptions and a prompt injection written inside a description. Each case is built in a transaction that is rolled back, so the database is untouched.

Last run (2026-12-13, `claude-sonnet-5-5`):

| Metric | Result |
|---|---|
| Recommendation correct | 20/20 (100%) |
| Incident type correct | 18/18 (100%); the 2 vague cases are not scored |
| Cost | $0.363 total, about $0.018 per claim |

How to read it: it is one run of a non-deterministic model, the labels were written by the author, and 20 cases catch gross errors, not fine differences. The first full run scored 85%; the three misses came from test data that gave every policy the same car, and the agent was right to flag the mismatch. That is why `tests/test_evals.py` now checks the data of every case.

In CI the evals run only by hand (Actions → CI → Run workflow) and need the `ANTHROPIC_API_KEY` repository secret.

## Design decisions

- **Rules in code, understanding in the model.** Fraud signals are deterministic and unit-tested; the model reads text and writes the draft. See [ADR-001](docs/adr-001-deterministic-vs-llm.md).
- **Guardrails enforce the business rules.** Whatever the model answers, the signals are replaced by the rule engine's and `fast_track` is blocked when a signal fired or the incident is not covered.
- **Human in the loop.** There is no tool that approves or rejects. Drafts are stored with `approved_by_human = false`.
- **Hand-written agent loop** over the Anthropic SDK, with no agent framework, so every step is visible.
- **Every run is measured.** Tokens, cost and latency go to `llm_usage`; prices live in `veredicto/config.py`.
- **Customer text is data.** The prompt treats the description as untrusted, and an eval checks it.

## Limitations and next steps

- All data is invented; there is no real customer data handling, authentication or audit trail beyond `reviewed_by`.
- The 20 eval cases are few and labeled by one person; the next step is more cases and repeated runs to measure variance.
- Fraud thresholds (30 days, 80%, 3 claims) are fixed constants, not tuned on real data.
- `get_policy` only returns the customer's current policy.
- Drafts are saved but never sent to the customer.
- The web view is a thin Streamlit layer for one analyst on localhost; it has no login and is not meant to be deployed with a shared API key.

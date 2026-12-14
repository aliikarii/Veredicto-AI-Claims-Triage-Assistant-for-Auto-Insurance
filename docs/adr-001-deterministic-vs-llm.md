# ADR-001: What the code decides, what the LLM decides, and what a human decides

Status: accepted

## Context

Veredicto helps an analyst triage auto insurance claims. The work mixes three kinds of problems: facts that can be checked exactly (dates, amounts, coverage flags), free text that needs interpreting, and a final decision with legal and financial consequences. A model that does all three is hard to audit and can be argued out of a rule.

## Decision

| Who | Decides | Why |
|---|---|---|
| Plain code | Fraud signals (`NEW_POLICY`, `LATE_REPORT`, `HIGH_AMOUNT`, `FREQUENT_CLAIMS`, `POLICY_INACTIVE`) and whether the policy was active | A date or a ratio has one right answer. Rules are unit-tested and the same input always gives the same output. |
| The LLM | Reading the customer's free text (incident type, damages, injuries), judging what is missing, picking a recommendation, writing the customer draft | Free text has no exact answer. This is the part code cannot do. |
| Code, again | Guardrails on the model's answer | The model's `fraud_signals` are replaced by the rule engine's, and `fast_track` is downgraded to `needs_review` if any signal fired or the incident is not covered. The prompt asks for this; the code enforces it. |
| A human analyst | Approve, reject or send to review | The agent has no tool that changes a claim's status. Only the CLI does, after the analyst confirms. Drafts are saved with `approved_by_human = false`. |

The fraud rules are tools the model calls, so its answer cites what the rules returned instead of inventing signals.

## Consequences

- Fraud logic can change (for example, a new threshold) without touching a prompt, and has its own tests.
- The model can be wrong about the incident type or too cautious, but it cannot hide a signal or fast-track a risky claim.
- Customer text is treated as data: the prompt says so, and an eval case checks that an instruction written inside a description is ignored.
- Every run's tokens, cost and latency are logged, so the cost of the LLM part is measurable.

## A rule decided along the way

`NEW_POLICY` ignores renewals (a previous policy of the same customer ending on the new policy's start date). A literal rule flagged about 71 of 400 historical claims, mostly renewals, which is noise rather than fraud risk.

## Alternatives considered

- **LLM decides everything, including fraud:** simpler to build, but not reproducible or testable, and a customer could phrase a claim to talk the model out of a flag.
- **Rules only, no LLM:** cannot read the description, so it cannot classify the incident, check coverage against it or draft a reply.

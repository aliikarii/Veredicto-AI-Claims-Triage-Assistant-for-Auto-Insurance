"""The agent's final answer, validated with Pydantic."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Recommendation = Literal["fast_track", "needs_review", "possible_fraud"]
IncidentType = Literal["collision", "theft", "third_party", "other"]
FraudCode = Literal[
    "NEW_POLICY", "LATE_REPORT", "HIGH_AMOUNT", "FREQUENT_CLAIMS", "POLICY_INACTIVE"
]


class TriageResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recommendation: Recommendation
    incident_type: IncidentType
    damages: str = Field(description="Damages described by the customer, or 'not stated'.")
    injuries: Literal["yes", "no", "unknown"]
    covered: bool = Field(description="True only if the policy covers this incident type.")
    fraud_signals: list[FraudCode] = Field(
        description="Codes returned by check_fraud_signals, exactly as returned."
    )
    missing_information: list[str] = Field(
        description="Facts the analyst still needs. Empty list if nothing is missing."
    )
    reasoning: str = Field(description="Short plain-language explanation for the analyst.")
    draft_response: str = Field(description="The draft_text returned by draft_response.")

import pytest

from veredicto.tools.response import render_draft


def test_draft_greets_customer_and_says_it_is_not_final():
    text = render_draft("Jane Roe", 42, "fast_track", "We received your photos and report.")
    assert text.startswith("Dear Jane Roe,")
    assert "claim #42" in text
    assert "We received your photos and report." in text
    assert "not a final decision" in text


def test_possible_fraud_reads_the_same_as_needs_review():
    reasoning = "We need to check a few details."
    fraud = render_draft("Jane Roe", 1, "possible_fraud", reasoning)
    review = render_draft("Jane Roe", 1, "needs_review", reasoning)
    assert fraud == review


@pytest.mark.parametrize(
    "reasoning",
    [
        "This claim looks like fraud.",
        "Possible FRAUDULENT activity.",
        "The dates are suspicious.",
        "We suspect a staged accident.",
    ],
)
def test_rejects_reasoning_that_mentions_fraud(reasoning):
    with pytest.raises(ValueError, match="must not mention fraud"):
        render_draft("Jane Roe", 1, "possible_fraud", reasoning)


def test_rejects_unknown_recommendation():
    with pytest.raises(ValueError, match="recommendation"):
        render_draft("Jane Roe", 1, "approved", "All good.")


@pytest.mark.parametrize("reasoning", ["", "   ", "x" * 1001])
def test_rejects_empty_or_too_long_reasoning(reasoning):
    with pytest.raises(ValueError, match="reasoning"):
        render_draft("Jane Roe", 1, "needs_review", reasoning)
